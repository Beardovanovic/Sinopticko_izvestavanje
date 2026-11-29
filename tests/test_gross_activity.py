"""v0.61: the case open at the grossing table is recorded on a Grossing PC (for photos taken meanwhile)."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import workplace as W  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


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


def _rows(db):
    return [tuple(r) for r in db.conn.execute(
        "SELECT host, case_number, user, ended_at IS NULL FROM gross_activity ORDER BY id")]


def _cases(db, protocols):
    return [db.save(None, {"case_number": n, "patient_id": "HID-1", "assigned_to": "pat"}, protocols["stomach"],
                    {}, "tekst", "draft") for n in ("100/26", "101/26")]


def test_grossing_pc_records_the_open_case(protocols, tmp_path, window):
    db = CaseDB(tmp_path / "g.db", protocols)
    pat = db.users.create("pat", "Pat", "pathologist", "lozinka-1234", must_change=False)
    a, b = _cases(db, protocols)
    W.set_current(W.GROSSING)
    w = window(db, pat)
    w.open_case(a)
    w.open_case(a)                                   # the same case again: nothing new
    assert _rows(db) == [(db.host, "100/26", "pat", 1)]
    w.open_case(b)
    assert _rows(db) == [(db.host, "100/26", "pat", 0), (db.host, "101/26", "pat", 1)]
    w.new_case(ask=False)                            # a blank case: nothing is open at the table any more
    assert [r[3] for r in _rows(db)] == [0, 0]
    w.open_case(a)
    w.dirty = False
    w.close()
    assert [r[3] for r in _rows(db)] == [0, 0, 0]


def test_other_pcs_record_nothing(protocols, tmp_path, window):
    db = CaseDB(tmp_path / "p.db", protocols)
    pat = db.users.create("pat", "Pat", "pathologist", "lozinka-1234", must_change=False)
    a, _b = _cases(db, protocols)
    for role in (None, W.PATHOLOGIST):
        W.set_current(role)
        w = window(db, pat)
        w.open_case(a)
    assert _rows(db) == []


def test_input_keeps_the_case_active(protocols, tmp_path, window, monkeypatch):
    from datetime import datetime, timedelta
    from sinoptik import photo_store
    from sinoptik.ui import gross_activity as G
    db = CaseDB(tmp_path / "i.db", protocols)
    pat = db.users.create("pat", "Pat", "pathologist", "lozinka-1234", must_change=False)
    a, _b = _cases(db, protocols)
    W.set_current(W.GROSSING)
    w = window(db, pat)
    w.open_case(a)
    start = db.conn.execute("SELECT seen_at FROM gross_activity").fetchone()[0]
    monkeypatch.setattr(G, "system_idle_seconds", lambda: None)
    w.last_activity = datetime.fromtimestamp(start) + timedelta(seconds=photo_store.SEEN_EVERY + 5)
    w.gross_activity.tick()
    assert db.conn.execute("SELECT seen_at FROM gross_activity").fetchone()[0] == pytest.approx(
        start + photo_store.SEEN_EVERY + 5, abs=1)
