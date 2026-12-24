"""v0.63 (Bojan 29 Nov 2026): „add option so lab tech on Makroskop or pathologist on Grossing has to add photos to
the case number” – photos given to a case by hand, and the Administrator's „Obavezno dodeljivanje fotografija”."""
import os
import time
from datetime import datetime
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import photo_assign as PA  # noqa: E402
from sinoptik import photo_store as S  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.photos import CaseKey  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
NOW = time.time()


def K(n, y=2026):
    return (CaseKey(n, y),)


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
    from numcases import add_cases
    d = CaseDB(tmp_path / "d.db", protocols)
    # SB2 (v0.154.0): a photo goes only to a case that exists
    add_cases(d.conn, "7/26", "77/26", "100/26", "101/26", "201/26", "300/26", "500/26", "501/26", "640/26",
              "812/26", "1234/26", "10926/26")
    return d


@pytest.fixture(autouse=True)
def _no_role():
    yield
    W.set_current(None)


def _row(rel, taken, status=PA.NONE, suggest="", filed="", conflict="", burst=1, reason=""):
    return (rel, taken, status, "", filed, suggest, reason, conflict, burst)


# ---------------------------------------------------------------- the department database
def test_pending_is_written_only_when_it_changes_and_bumps_live(db):
    from sinoptik import live
    rows = [_row("k/a.jpg", NOW - 600), _row("k/b.jpg", NOW - 500, PA.SUGGESTED, "201/2026")]
    before = live.counters(db.conn)["photos"]
    assert S.publish_pending(db.conn, rows)
    mid = live.counters(db.conn)["photos"]
    assert mid > before
    assert not S.publish_pending(db.conn, rows)                 # the same list: nothing written, no refresh
    assert live.counters(db.conn)["photos"] == mid
    assert [r["rel"] for r in S.pending(db.conn, now=NOW)] == ["k/b.jpg", "k/a.jpg"]     # newest first
    assert S.publish_pending(db.conn, rows[:1])
    assert [r["rel"] for r in S.pending(db.conn, now=NOW)] == ["k/a.jpg"]
    S.decide(db.conn, ["k/a.jpg"], S.REJECTED, None, "teh")      # a decision hides it on every computer
    assert S.pending(db.conn, now=NOW) == []


def test_duty_counts_from_when_it_was_turned_on_and_own_photos_come_first(db):
    S.publish_pending(db.conn, [_row("old.jpg", NOW - 7200), _row("x.jpg", NOW - 1000),
                                _row("mine.jpg", NOW - 2000), _row("ancient.jpg", NOW - 60 * 86400)])
    assert S.duty(db.conn, "pat", NOW) == []                      # off by default
    S.set_required(db.conn, True, now=NOW - 3600)
    a = S.start(db.conn, "GROSS-1", "300/26", "pat", now=NOW - 2100)
    S.seen(db.conn, a, NOW - 1900)
    S.end(db.conn, a, NOW - 1800)
    rows = S.duty(db.conn, "pat", NOW)
    assert [(r["rel"], r["own"]) for r in rows] == [("mine.jpg", True), ("x.jpg", False)]
    assert [r["rel"] for r in S.duty(db.conn, "teh", NOW)] == ["x.jpg", "mine.jpg"]
    S.set_required(db.conn, False)
    assert S.required_since(db.conn) is None and S.duty(db.conn, "pat", NOW) == []


def test_tied_to_a_case(db):
    a = S.start(db.conn, "GROSS-1", "500/26", "pat", now=NOW - 1000)
    S.end(db.conn, a, NOW - 400)
    rows = [dict(zip(S.PENDING_COLUMNS, r)) for r in (
        _row("during.jpg", NOW - 700), _row("offered.jpg", NOW - 100, PA.SUGGESTED, "500/2026"),
        _row("conflict.jpg", NOW - 90, PA.CONFLICT, filed="7/2026", conflict="kod=500/2026"),
        _row("other.jpg", NOW - 50, PA.SUGGESTED, "501/2026"))]
    S.tied_to(db.conn, rows, "500/26", NOW)
    assert {r["rel"]: r["tied"] for r in rows} == {"during.jpg": True, "offered.jpg": True, "conflict.jpg": True,
                                                   "other.jpg": False}


def test_index_publishes_photos_without_a_case_and_the_camera_clock(qapp, tmp_path, db):
    from tests.test_photo_assign import _exif_photo
    from sinoptik import photos as P
    root = tmp_path / "Makroskopija"
    t0 = datetime.fromtimestamp(NOW - 7200).replace(hour=8, minute=0, second=0, microsecond=0).timestamp()
    _exif_photo(root / "200-26" / "a.jpg", datetime.fromtimestamp(t0))
    _exif_photo(root / "kamera" / "IMG_1.jpg", datetime.fromtimestamp(t0 + 900))      # between 200 and 202
    _exif_photo(root / "202-26" / "b.jpg", datetime.fromtimestamp(t0 + 1800))
    _exif_photo(root / "kamera" / "IMG_9.jpg", datetime.fromtimestamp(t0 + 3 * 3600))  # nothing at all
    P.use_shared_db(db)
    try:
        P.FolderIndex._by_root.clear()
        P.FolderIndex.for_root(root).build()
        got = {r["rel"]: (r["status"], r["suggest"]) for r in S.pending(db.conn)}
        assert got == {"kamera/IMG_1.jpg": (PA.SUGGESTED, "201/2026"), "kamera/IMG_9.jpg": (PA.NONE, "")}
        assert S.clock(db.conn)["anchors"] == 0                  # no activity at a Grossing PC yet
        assert db.setting(S.CLOCK_KEY)
    finally:
        P.use_shared_db(None)
        P.FolderIndex._by_root.clear()


# ---------------------------------------------------------------- the list: by hand
def test_number_typed_or_scanned():
    from sinoptik import labels as L
    from sinoptik.ui.photo_suggestions import number_from
    assert number_from("1234/26") == ("1234/26", "")
    assert number_from(" 1234 / 26 ") == ("1234/26", "")
    assert number_from(L.Label(L.SLIDE, "10926/26", "000002", 1).payload())[0] == "10926/26"
    assert number_from("1234&26")[0] == "1234/26"                # a scanner on a Serbian keyboard layout
    assert number_from("hello")[0] is None and number_from("hello")[1]


def test_give_photos_to_a_case_by_hand_or_to_none(qapp, db, monkeypatch):
    from sinoptik.ui.photo_suggestions import SuggestionsWidget, describe
    S.publish_pending(db.conn, [_row("k/1.jpg", NOW - 300, burst=4), _row("k/2.jpg", NOW - 290, burst=4),
                                _row("k/3.jpg", NOW - 10, burst=5)])
    w = SuggestionsWidget(None, db)
    assert w.list.count() == 3 and describe(w.rows[0]).startswith("Bez slučaja")
    assert not w.b_ok.isEnabled()
    w.list.item(1).setSelected(True)                             # k/2.jpg: with its burst (k/1.jpg)
    assert not w.b_ok.isEnabled() and w.b_change.isEnabled()     # nothing offered: nothing to confirm
    monkeypatch.setattr(w, "ask_number", lambda: "812/26")
    w.change()
    assert S.decisions(db.conn) == {"k/1.jpg": ("changed", K(812)), "k/2.jpg": ("changed", K(812))}
    assert [r["rel"] for r in w.rows] == ["k/3.jpg"]
    w.list.item(0).setSelected(True)
    w.reject()
    assert S.decisions(db.conn)["k/3.jpg"] == ("rejected", ()) and w.list.count() == 0


def test_add_photos_to_the_open_case_tied_ones_first(qapp, db):
    from sinoptik.ui.photo_suggestions import SuggestionsWidget
    S.publish_pending(db.conn, [_row("a.jpg", NOW - 50, burst=1), _row("b.jpg", NOW - 900, PA.SUGGESTED,
                                                                         "640/2026", burst=2)])
    w = SuggestionsWidget(None, db, target="640/26")
    assert [r["rel"] for r in w.rows] == ["b.jpg", "a.jpg"] and w.b_here.isVisible() is not None
    assert "640/26" in w.b_here.text()
    w.list.item(1).setSelected(True)
    w.add_here()
    assert S.decisions(db.conn) == {"a.jpg": ("changed", K(640))}


# ---------------------------------------------------------------- who may and where
def test_photo_assign_on_the_three_workplaces_and_photos_on_the_makroskop(db):
    from sinoptik.auth import ui_visible
    teh = db.users.create("teh", "Teh", "technician", "lozinka-1234", must_change=False, lab="histo")
    pat = db.users.create("pat", "Pat", "pathologist", "lozinka-1234", must_change=False)
    seen = {}
    for role in (W.MAKROSKOP, W.GROSSING, W.PATHOLOGIST, W.LAB):
        W.set_current(role)
        seen[role] = (ui_visible(teh, "photo_assign"), ui_visible(pat, "photo_assign"), ui_visible(teh, "photos"))
    assert seen[W.MAKROSKOP] == (True, True, True)
    assert seen[W.GROSSING] == (True, True, True)
    assert seen[W.PATHOLOGIST][1] is True
    assert seen[W.LAB] == (False, False, False)


# ---------------------------------------------------------------- the duty in the windows
@pytest.fixture
def windows(qapp, protocols, tmp_path):
    from PySide6.QtCore import QSettings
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
        w._locked = True                          # closing at the end of a test never asks
        w.close()
        for f in w.findChildren(_ActivityFilter):
            qapp.removeEventFilter(f)


def _two_cases(db, protocols):
    return [db.save(None, {"case_number": n, "patient_id": "HID-1", "assigned_to": "pat"}, protocols["stomach"],
                    {}, "tekst", "draft", same_number_ok=[r["id"] for r in db.numbered_cases(n)])   # F5: beside the
            for n in ("100/26", "101/26")]                                                          # fixture's rows


@pytest.fixture
def dialogs(monkeypatch):
    """The duty dialog: records it was shown; 'resolve' decides every photo before it closes with Nastavi."""
    from sinoptik.ui import photo_suggestions as PS
    shown, how = [], {"resolve": False}

    def exec_(self):
        shown.append(self.widget.duty)
        if how["resolve"]:
            S.decide(self.widget.db.conn, [r["rel"] for r in self.widget.rows], S.REJECTED, None, "pat")
            return 1
        return 0
    monkeypatch.setattr(PS.SuggestionsDialog, "exec", exec_)
    return shown, how


def test_grossing_pc_keeps_the_case_open_until_the_photos_have_a_case(protocols, db, windows, dialogs):
    shown, how = dialogs
    pat = db.users.create("pat", "Pat", "pathologist", "lozinka-1234", must_change=False)
    a, b = _two_cases(db, protocols)
    W.set_current(W.GROSSING)
    w = windows(db, pat)
    w.open_case(a)
    S.set_required(db.conn, True, now=NOW - 3600)
    S.publish_pending(db.conn, [_row("k/1.jpg", NOW - 60)])
    w.duty_counter.refresh()
    assert w.duty_counter.count == 1 and w.duty_counter.text().endswith(": 1")
    w.open_case(b)                                       # Odustani: the case stays open
    assert shown == [True] and w.case_id == a
    w.new_case()
    assert shown == [True, True] and w.case_id == a
    how["resolve"] = True
    w.open_case(b)
    assert w.case_id == b and S.duty(db.conn, "pat") == []
    w.duty_counter.refresh()
    assert w.duty_counter.count == 0


def test_closing_the_window_waits_for_the_photos_but_a_restart_never(protocols, db, windows, dialogs):
    from types import SimpleNamespace
    shown, how = dialogs
    pat = db.users.create("pat", "Pat", "pathologist", "lozinka-1234", must_change=False)
    a, _b = _two_cases(db, protocols)
    W.set_current(W.GROSSING)
    w = windows(db, pat)
    w.open_case(a)
    S.set_required(db.conn, True, now=NOW - 3600)
    S.publish_pending(db.conn, [_row("k/1.jpg", NOW - 60)])
    w.show()
    assert not w.close() and shown == [True]
    w._update_watcher = SimpleNamespace(restarting=True)     # a forced restart for a new version
    assert w.close() and shown == [True]
    w._update_watcher = None


def test_no_duty_on_other_workplaces_or_when_off(protocols, db, windows, dialogs):
    shown, _how = dialogs
    pat = db.users.create("pat", "Pat", "pathologist", "lozinka-1234", must_change=False)
    a, b = _two_cases(db, protocols)
    S.publish_pending(db.conn, [_row("k/1.jpg", NOW - 60)])
    W.set_current(W.GROSSING)
    w = windows(db, pat)
    w.open_case(a)
    w.open_case(b)                                       # the option is off
    assert w.case_id == b
    S.set_required(db.conn, True, now=NOW - 3600)
    W.set_current(W.PATHOLOGIST)
    w2 = windows(db, pat)
    w2.open_case(a)
    w2.open_case(b)
    assert w2.case_id == b and shown == []
    w2.duty_counter.refresh()
    assert w2.duty_counter.count == 0


def test_admin_turns_the_duty_on(protocols, db, windows):
    adm = db.users.create("adm", "Adm", "admin", "lozinka-1234", must_change=False)
    w = windows(db, adm)
    assert not w.a_photo_duty.isChecked()
    w.a_photo_duty.setChecked(True)
    assert S.required_since(db.conn) is not None
    w.a_photo_duty.setChecked(False)
    assert S.required_since(db.conn) is None


def test_makroskop_board_hands_over_only_after_the_photos(qapp, protocols, db, dialogs):
    from PySide6.QtWidgets import QApplication
    from sinoptik.ui.lab_window import LabWindow
    shown, how = dialogs
    teh = db.users.create("teh", "Teh", "technician", "lozinka-1234", must_change=False, lab="histo")
    W.set_current(W.MAKROSKOP)
    S.set_required(db.conn, True, now=NOW - 3600)
    S.publish_pending(db.conn, [_row("k/1.jpg", NOW - 60)])
    board = LabWindow(db, teh, standalone=True)
    try:
        board.duty_counter.refresh()
        assert board.duty_counter.count == 1
        assert not board._photos_resolved("predate tablu sledećem korisniku") and shown == [True]
        how["resolve"] = True
        assert board._photos_resolved("zatvorite tablu")
    finally:
        how["resolve"] = True
        board.close()
        f = getattr(board, "_activity", None)
        if f is not None:
            QApplication.instance().removeEventFilter(f)


# ---------------------------------------------------------------- Predlozi in the indexing window (v0.63)
def test_predlozi_tab_in_the_indexing_window(qapp, db):
    import sqlite3
    from sinoptik import slides as SL
    from sinoptik.ui.indexing import SUGGEST, IndexingDialog
    S.publish_pending(db.conn, [_row("k/1.jpg", NOW - 300, PA.SUGGESTED, "77/2026"), _row("k/2.jpg", NOW - 200)])
    W.set_current(W.GROSSING)
    pat = db.users.create("pat", "Pat", "pathologist", "lozinka-1234", must_change=False)
    dlg = IndexingDialog(None, None, SL.SlideIndex(sqlite3.connect(":memory:")), lambda: None, db=db,
                         tab=SUGGEST, user=pat)
    try:
        assert dlg.tabs.count() == 3 and dlg.suggestions is not None
        assert dlg.tabs.tabText(SUGGEST) == "Predlozi (2)" and dlg.suggestions.may_decide
        dlg.suggestions.list.item(0).setSelected(True)
        dlg.suggestions.confirm()
        dlg.tabs.setCurrentIndex(0)
        dlg.tabs.setCurrentIndex(SUGGEST)
        assert dlg.tabs.tabText(SUGGEST) == "Predlozi (1)"
    finally:
        dlg.reject()
    no_db = IndexingDialog(None, None, SL.SlideIndex(sqlite3.connect(":memory:")), lambda: None, tab=SUGGEST)
    try:
        assert no_db.tabs.count() == 2 and no_db.tabs.currentIndex() == 0
    finally:
        no_db.reject()


def test_users_without_the_grossing_right_only_look(qapp, db):
    from sinoptik.ui.photo_suggestions import SuggestionsWidget
    S.publish_pending(db.conn, [_row("k/1.jpg", NOW - 300, PA.SUGGESTED, "77/2026")])
    W.set_current(W.LAB)
    teh = db.users.create("teh", "Teh", "technician", "lozinka-1234", must_change=False, lab="histo")
    w = SuggestionsWidget(None, db, teh)
    assert not w.may_decide and w.b_ok.isHidden() and w.b_no.isHidden() and w.list.count() == 1
    w.list.item(0).setSelected(True)
    w.confirm()
    assert S.decisions(db.conn) == {}


def test_indexer_without_a_window_writes_to_the_department_database(db):
    from sinoptik import indexshare, photos as P
    try:
        indexshare.Indexer(db, log=lambda *a: None)
        assert P._SHARED_DB == (db.path, db.key)
    finally:
        P.use_shared_db(None)


def test_a_counter_closed_before_its_first_tick_raises_nothing(qapp, db, monkeypatch):
    """v0.156.0 (integration of group 4): the first tick is tied to the counter, so a window closed and deleted
    before the event loop runs again leaves no „already deleted” error behind (seen on Linux CI in a later test)."""
    import sys

    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QWidget
    from sinoptik.ui.photo_duty import DutyCounter
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda t, v, tb: errors.append(f"{t.__name__}: {v}"))
    win = QWidget()
    DutyCounter(db, lambda: None, lambda: None, win)
    win.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    qapp.processEvents()
    assert errors == []
