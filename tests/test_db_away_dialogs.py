"""Fix group 4, third B (code review of v0.152.1): the shared guard for windows that read the database.

C8b  a database away for a moment gives the ordinary quiet message "Baza trenutno nije dostupna", one box, never
     "Neočekivana greška"; a fault of the program is never hidden behind it;
B1   a fault of the lab board's own code is a standing line, not "the database is away";
EXT1 Spoljašnji materijal lets a busy database be seen instead of silently dropping the Hitno mark;
SU1, H1, TE1  searches wait for a pause in typing; per-window timers rest while the server is away;
IW3  the imaging windows read the user names once per window, not at every key press;
UI1  the 15 second look of indexing touches neither the share nor the database while the server is away.

A "dropped share" is simulated with a connection whose every statement fails with "disk I/O error"."""
import os
import sqlite3
import threading
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import errorhook  # noqa: E402
from sinoptik import external as X  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("away") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path, qapp):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    try:
        db.conn.close()
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture
def boxes(monkeypatch, tmp_path):
    """Every message box the code under test opens; "hook" is the box of the error hook (Neočekivana greška)."""
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setenv("SINOPTIK_LOG_DIR", str(tmp_path / "log"))
    seen = []
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(
            lambda *a, _n=name, **k: seen.append((_n, a[2] if len(a) > 2 else "")) or QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.No))
    errorhook._reset_for_tests()
    errorhook._S.show_box = lambda text: seen.append(("hook", text))
    yield seen
    errorhook._reset_for_tests()


class _Dead:
    """A connection to a share that dropped: every statement fails as a dead SMB server makes it fail."""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, *a, **k):
        raise sqlite3.OperationalError("disk I/O error")

    executemany = executescript = execute

    def cursor(self, *a, **k):
        raise sqlite3.OperationalError("disk I/O error")

    def __enter__(self):
        raise sqlite3.OperationalError("disk I/O error")

    def __exit__(self, *a):
        return False

    def __getattr__(self, name):
        return getattr(self._conn, name)


def _away_only(seen):
    """Exactly one quiet box that says the database is away, and no box of the error hook."""
    assert [k for k, _ in seen if k in ("hook", "critical")] == []
    quiet = [t for k, t in seen if k == "information"]
    assert len(quiet) == 1 and "nije dostupna" in quiet[0], seen


# ---------------------------------------------------------------- the shared guard itself
def test_guard_shows_the_quiet_message_once_and_never_hides_a_fault(qapp, boxes):
    from PySide6.QtWidgets import QDialog
    from sinoptik.ui import dbguard

    class D(QDialog):
        @dbguard.guard("Registar", default=False)
        def read(self):
            raise sqlite3.OperationalError("database is locked")

        @dbguard.guard("Registar")
        def broken(self):
            raise KeyError("status")

    d = D()
    assert d.read() is False
    _away_only(boxes)
    with pytest.raises(KeyError):                      # a fault of the program is not "the database is away"
        d.broken()
    d.deleteLater()


def test_a_dialog_that_cannot_read_while_opening_closes_with_the_quiet_message(qapp, boxes):
    from PySide6.QtWidgets import QDialog
    from sinoptik.ui import dbguard

    class D(QDialog):
        @dbguard.opening("Registar")
        def __init__(self, fail=None, parent=None):
            super().__init__(parent)
            if fail is not None:
                raise fail

    d = D(sqlite3.OperationalError("disk I/O error"))
    assert d.db_away and d.exec() == 0
    _away_only(boxes)
    ok = D()
    assert ok.db_away is False
    with pytest.raises(ValueError):
        D(ValueError("a fault of the program"))


def test_one_read_per_pause_in_typing(qapp):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLineEdit, QWidget
    from sinoptik.ui import dbguard
    owner, reads = QWidget(), []
    edit = QLineEdit(owner)
    dbguard.on_typing(owner, edit, lambda: reads.append(edit.text()))
    for ch in "granular":
        edit.insert(ch)
    assert reads == []                                 # no read at each key
    QTest.qWait(dbguard.DEBOUNCE_MS + 250)
    assert reads == ["granular"]
    edit.insert("n")
    owner._typed.flush()                               # Enter reads at once
    assert reads == ["granular", "granularn"]
    edit.insert("o")
    dbguard.settle(owner)                              # a read made by other means takes the pending one
    QTest.qWait(dbguard.DEBOUNCE_MS + 150)
    assert reads == ["granular", "granularn"]


def test_background_work_comes_back_on_the_window_thread(qapp, boxes, monkeypatch):
    from sinoptik.ui import dbguard
    main = threading.get_ident()
    got, failed, handled = [], [], []
    monkeypatch.setattr(errorhook, "handle", lambda *a, **k: handled.append(a[1]))
    dbguard.run(lambda: threading.get_ident(), lambda r: got.append((r, threading.get_ident())))
    dbguard.run(lambda: (_ for _ in ()).throw(sqlite3.OperationalError("disk I/O error")), got.append,
                failed.append)
    dbguard.run(lambda: 1 / 0, got.append, failed.append)
    assert dbguard.wait()
    assert len(got) == 1 and got[0][0] != main and got[0][1] == main
    assert failed.count(dbguard.AWAY) == 1 and None in failed
    assert len(handled) == 1 and isinstance(handled[0], ZeroDivisionError)   # through the hook, no box from a thread
    assert [k for k, _ in boxes] == []


def test_timers_rest_while_the_server_is_away(monkeypatch):
    from sinoptik.ui import dbguard
    from sinoptik.ui import live as live_ui
    calls = []
    tick = dbguard.unless_away(lambda: calls.append(1))
    tick()
    monkeypatch.setattr(live_ui, "away", lambda: True)
    tick()
    tick()
    assert calls == [1]


def test_user_names_are_read_once_per_window_and_kept_when_the_database_is_away():
    from sinoptik.ui import dbguard

    class U:
        def __init__(self, n):
            self.username, self.display = n, n.upper()

    class Users:
        reads, fail = 0, False

        def all(self):
            Users.reads += 1
            if Users.fail:
                raise sqlite3.OperationalError("disk I/O error")
            return [U("pat"), U("rez")]

    class W:
        db = type("Db", (), {"users": Users()})()

    w = W()
    for _ in range(50):                                # fifty key presses
        assert dbguard.user_names(w) == {"pat": "PAT", "rez": "REZ"}
    assert Users.reads == 1
    Users.fail = True
    assert dbguard.user_names(w, seconds=0) == {"pat": "PAT", "rez": "REZ"}


# ---------------------------------------------------------------- C8b: real dialogs of the registers
def _dialogs():
    from sinoptik.ui import (ab_usage, chemicals, et_agreement, lot_checks, nonconformance, positivity,
                             raniji_nalazi, reagent_rotation, research, rfzo, supplies, temp_log)
    return [
        ("Neusaglašenosti", lambda db, u: nonconformance.ListDialog(db, u["admin"])),
        ("Hemikalije", lambda db, u: chemicals.ChemDialog(db, u["admin"])),
        ("Zalihe – podešavanja", lambda db, u: supplies.SettingsDialog(db.conn)),
        ("Temperature", lambda db, u: temp_log.SheetDialog(db, u["admin"])),
        ("Lotovi", lambda db, u: lot_checks.LotChecksDialog(db, u["admin"])),
        ("Rotacija reagenasa", lambda db, u: reagent_rotation.RotationDialog(db, u["admin"])),
        ("Potrošnja antitela", lambda db, u: ab_usage.UsageDialog(db, u["admin"])),
        ("RFZO", lambda db, u: rfzo.SheetDialog(db, u["admin"])),
        ("Stope pozitivnosti", lambda db, u: positivity.PositivityDialog(db, u["admin"])),
        ("Istraživanje", lambda db, u: research.GrantDialog(db, u["admin"])),
        ("Raniji nalazi", lambda db, u: raniji_nalazi.PriorAdminDialog(db)),
        ("Saglasnost ET", lambda db, u: et_agreement.AgreementAdminDialog(db)),
    ]


@pytest.mark.parametrize("i", range(12))
def test_register_dialogs_say_the_database_is_away_instead_of_an_unexpected_error(lab, boxes, i):
    name, make = _dialogs()[i]
    db, u = lab
    real = db.conn
    db.conn = _Dead(real)
    try:
        d = make(db, u)
    finally:
        db.conn = real
    # the dialog either closes at once with the quiet message (dbguard.opening) or opens and says itself that the
    # database is away; never the error hook's "Neočekivana greška", never one box per read
    assert [k for k, _ in boxes if k in ("hook", "critical")] == [], (name, boxes)
    assert len(boxes) <= 1 and all("nije dostupna" in t for _k, t in boxes), (name, boxes)
    if getattr(d, "db_away", False):
        assert d.exec() == 0 and len(boxes) == 1
    else:
        d.close()


def test_lab_printers_say_the_database_is_away(lab, boxes):
    from sinoptik.ui import lab_orders
    db, u = lab
    real = db.conn
    db.conn = _Dead(real)
    try:
        d = lab_orders.LabPrintersDialog(db, None)
    finally:
        db.conn = real
    assert d.db_away and d.exec() == 0
    _away_only(boxes)


# ---------------------------------------------------------------- B1: the lab board
def test_a_fault_of_the_board_is_a_standing_line_not_a_network_message(lab, boxes, monkeypatch):
    from sinoptik.ui import live as live_ui
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    live_ui._shared.pop("refresh", None)
    w = LabWindow(db, u["imu"], standalone=False)
    try:
        reconnects = []
        monkeypatch.setattr(db, "reconnect", lambda: reconnects.append(1))
        monkeypatch.setattr(db.lab, "board", lambda *a, **k: {}["working"])     # a fault of the program
        w.reload(force=True)
        line = w._state_line
        assert not line.isHidden() and "greške u programu" in line.text() and "KeyError" in line.text()
        assert reconnects == []                                            # not taken for a network problem
        monkeypatch.undo()
        w.reload(force=True)
        assert line.isHidden()
        assert [k for k, _ in boxes if k in ("hook", "critical")] == []
    finally:
        w.close()


def test_the_board_does_not_read_while_the_server_is_away(lab, boxes, monkeypatch):
    from sinoptik.ui import live as live_ui
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    w = LabWindow(db, u["imu"], standalone=False)
    try:
        read = []
        monkeypatch.setattr(db.lab, "stamp", lambda: read.append(1))
        monkeypatch.setattr(live_ui, "away", lambda: True)
        w.reload(force=True)
        assert read == [] and not w._state_line.isHidden() and "nije dostupna" in w._state_line.text()
    finally:
        w.close()


# ---------------------------------------------------------------- EXT1: Spoljašnji materijal
def test_a_busy_database_is_not_hidden_behind_the_old_database_fallback(lab):
    db, u = lab
    real = db.conn

    class Busy(_Dead):
        def execute(self, sql, *a, **k):
            if "lab_orders" in sql or "order_id IN" in sql:
                raise sqlite3.OperationalError("database is locked")
            return real.execute(sql, *a, **k)

    class Old(_Dead):
        def execute(self, sql, *a, **k):
            if "lab_orders" in sql or "order_id IN" in sql:
                raise sqlite3.OperationalError("no such table: lab_orders")
            return real.execute(sql, *a, **k)

    assert X.of_day(real) == [] and X.for_orders(real, [1, 2]) == {}
    with pytest.raises(sqlite3.OperationalError):
        X.of_day(Busy(real))                              # was: silently without the Hitno mark
    with pytest.raises(sqlite3.OperationalError):
        X.for_orders(Busy(real), [1, 2])                  # was: silently without the receipt on the cards
    assert X.of_day(Old(real)) == [] and X.for_orders(Old(real), [1]) == {}   # an old copy still opens


def test_only_the_administrator_adds_a_sender_to_the_list(lab):
    from sinoptik.auth import AuthError
    db, u = lab
    with pytest.raises(AuthError):
        X.add_sender(db.conn, "Dom zdravlja Novi", u["imu"])
    sid = X.add_sender(db.conn, "Dom zdravlja Novi", u["admin"])
    assert sid and X.find_sender(db.conn, "Dom zdravlja Novi")["id"] == sid
    if u["imu"].can("external"):                          # the reception adds a typed name only
        assert X.add_sender(db.conn, "Ambulanta Kucura", u["imu"], source=X.TYPED_SOURCE)


# ---------------------------------------------------------------- UI1: the 15 second look of indexing
def test_the_index_look_rests_while_the_server_is_away(monkeypatch, qapp):
    from sinoptik.ui import indexing
    from sinoptik.ui import live as live_ui
    monkeypatch.setattr(live_ui, "away", lambda: True)

    class Sync:
        _stopped, _away, notes = False, False, 0

        def _tick(self):
            raise AssertionError("the share and the database are not touched while the server is away")

        def update_notes(self):
            self.notes += 1

    s = Sync()
    indexing.IndexSharing.tick(s)
    assert s._away and s.notes == 1
    monkeypatch.setattr(live_ui, "away", lambda: False)
    s._tick = lambda: (_ for _ in ()).throw(sqlite3.OperationalError("disk I/O error"))
    indexing.IndexSharing.tick(s)                            # a database error of one look: logged, no box
    assert not s._away and s.notes == 2


# ---------------------------------------------------------------- TE1: the teaching collection
def test_a_thumbnail_job_of_an_entry_no_longer_shown_stops(qapp, tmp_path):
    from sinoptik import teaching as T
    from sinoptik.ui import teaching as UI
    seen = UI._Seen()
    sig = UI._Signals()
    got = []
    sig.missing.connect(lambda tok, kind, i: got.append((tok, kind, i)))
    its = [{"kind": T.PHOTO, "ref": str(tmp_path / f"gone{i}.jpg"), "path": "", "caption": "", "turned": 0}
           for i in range(3)]
    seen.token = 1
    UI._ThumbJob(1, its, sig, seen).run()
    assert {k: v for k, v in seen.available.items()} == {(1, T.PHOTO, 0): False, (1, T.PHOTO, 1): False,
                                                         (1, T.PHOTO, 2): False}
    seen.token = 2                                       # another entry was opened
    seen.available.clear()
    UI._ThumbJob(1, its, sig, seen).run()
    assert seen.available == {}
    qapp.processEvents()
    assert len(got) == 3
