"""v0.52: live refresh every 15 s (Administrator setting). Every open program reads one small table of change
counters, kept by triggers in the shared database, and redraws only what changed; what the user is typing is
never overwritten – when a colleague saved the open case meanwhile, a notice says who and when.

Two CaseDB objects on one file stand for two PCs; a real multi-PC network test is not possible here."""
import os
import statistics
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import gross, live, storage  # noqa: E402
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


def _proto(protocols):
    return next(p for k, p in protocols.items() if k.startswith("colorectal_res") and gross.applies(p))


def _users(db):
    def mk(name, role):
        return db.users.create(name, name.title(), role, "lozinka-1234", title="dr", must_change=False)
    return mk("admin", "admin"), mk("pat", "pathologist")


def _meta(number="701/26"):
    return {"case_number": number, "patient_id": "P-7", "pathologist": "", "assigned_to": "pat"}


@pytest.fixture
def two_pcs(protocols, tmp_path):
    path = tmp_path / "shared.db"
    a = CaseDB(path, protocols)
    admin, pat = _users(a)
    b = CaseDB(path, protocols)                     # the other PC
    return a, b, admin, b.users.get("pat")


# ---------------------------------------------------------------- the counters (no Qt)
def test_triggers_count_every_write_of_every_pc(two_pcs, protocols):
    a, b, admin, pat = two_pcs
    watch = live.Watch(a)
    assert watch.check() == set()                   # the first check only remembers
    p = _proto(protocols)
    cid = b.save(None, _meta(), p, {"gross_description": "Prvi opis."}, "t", user=pat)
    assert watch.check() == {live.CASES}
    assert watch.check() == set()
    assert b.acquire_lock(cid, pat) is None
    assert watch.check() == {live.LOCKS}
    assert b.heartbeat(cid, pat)                    # keeping a lock alive is no change
    assert watch.check() == set()
    b.release_lock(cid, pat)
    assert watch.check() == {live.LOCKS}
    b.lab.conn.execute("INSERT INTO lab_log (order_id, at, action) VALUES (1, '2026-11-27T10:00', 'test')")
    b.lab.conn.commit()
    assert live.LAB in watch.check()
    live.bump(b.conn, live.PHOTOS)
    live.bump(b.conn, live.SLIDES)
    assert watch.check() == {live.PHOTOS, live.SLIDES}
    with pytest.raises(ValueError):
        live.bump(b.conn, "nesto")
    from sinoptik import workplace as W
    W.seen(b.conn, "0.52.0", 15, pat, host="PC-B")  # the minute row of a running PC is no change ...
    assert watch.check() == set()
    W.set_role(b.conn, "PC-B", W.LAB, admin)        # ... a new role is
    assert watch.check() == {live.WORKPLACE}
    st = live.case_stamp(a.conn, cid)
    assert st["rev"] == 1 and st["updated_by"] == "pat" and st["n_addenda"] == 0


def _measure(db, n=400):
    times = []
    for _ in range(n):
        t0 = time.perf_counter()
        live.counters(db.conn)
        times.append((time.perf_counter() - t0) * 1000)
    assert not db.conn.in_transaction               # nothing is held between checks
    return statistics.median(times), max(times)


def test_one_check_is_light(protocols, tmp_path, capsys):
    db = CaseDB(tmp_path / "plain.db", protocols)
    med, worst = _measure(db)
    lines = [f"plain database, local disk: median {med:.3f} ms, worst {worst:.3f} ms"]
    if storage.cipher_available():
        enc = CaseDB(tmp_path / "enc.db", protocols, key=os.urandom(32))
        med2, worst2 = _measure(enc)
        lines.append(f"encrypted database, local disk: median {med2:.3f} ms, worst {worst2:.3f} ms")
        assert med2 < 5
    assert med < 5
    with capsys.disabled():
        print("\n  live check: " + "; ".join(lines))


# ---------------------------------------------------------------- the reporting window
@pytest.fixture
def window(qapp, protocols, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.Ok))
    made = []

    def make(db, user):
        w = MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        w.show()
        made.append(w)
        return w
    yield make
    for w in made:
        w.dirty = False
        w.close()
        for f in w.findChildren(_ActivityFilter):
            qapp.removeEventFilter(f)


def test_a_case_held_by_a_colleague_follows_his_saves(two_pcs, protocols, window):
    a, b, admin, pat = two_pcs
    p = _proto(protocols)
    cid = b.save(None, _meta(), p, {"gross_description": "Prvi opis."}, "t", user=pat)
    w = window(a, admin)
    assert b.acquire_lock(cid, pat) is None          # the colleague edits it on his PC
    w.open_case(cid)
    assert w.lock_holder is not None and w.answers["gross_description"] == "Prvi opis."
    w.live.tick()                                     # (the lock was taken before the window opened the case)
    b.save(cid, _meta(), p, {"gross_description": "Ispravljen opis."}, "t", user=pat, expected_rev=1)
    assert w.live.tick() == {live.CASES}
    assert w.answers["gross_description"] == "Ispravljen opis." and not w.live_notice.isVisible()
    assert "osvežen" in w.statusBar().currentMessage()
    b.release_lock(cid, pat)
    assert w.live.tick() == {live.LOCKS}
    assert w.lock_holder is None and w.has_lock       # the colleague finished: now it can be edited here


def test_typing_is_never_overwritten(two_pcs, protocols, window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    a, b, admin, pat = two_pcs
    p = _proto(protocols)
    cid = b.save(None, _meta(), p, {"gross_description": "Prvi opis."}, "t", user=pat)
    w = window(a, admin)
    w.open_case(cid)
    assert w.has_lock
    w.live.tick()
    w.answers["gross_description"] = "Moj tekst u kucanju."
    w.dirty = True
    # someone else wrote the case meanwhile (here: straight into the database, as another PC would)
    b.conn.execute("UPDATE cases SET rev = rev + 1, updated_by = 'pat', updated_at = '2026-11-27T10:42:00'"
                   " WHERE id = ?", (cid,))
    b.conn.commit()
    w.live.tick()
    assert w.live_notice.isVisible() and "Pat" in w.live_notice.label.text() and "10:42" in w.live_notice.label.text()
    assert w.answers["gross_description"] == "Moj tekst u kucanju." and w.dirty
    w.live_notice.keep_btn.click()                    # „Nastavi rad”
    assert not w.live_notice.isVisible()
    live.bump(b.conn, live.PHOTOS)
    b.conn.execute("INSERT INTO addenda (case_id, n, text, created_at, signed_by, signature) VALUES (?, 1, 'x',"
                   " '2026-11-27', 'pat', 's')", (cid,))
    b.conn.commit()
    w.live.tick()                                     # a newer change asks again
    assert w.live_notice.isVisible()
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.No)
    w.live_notice.load_btn.click()                    # „Učitaj sačuvanu verziju”, answered No (code review L5)
    assert asked and w.dirty and w.answers["gross_description"] == "Moj tekst u kucanju."
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    w.live_notice.load_btn.click()                    # answered Yes
    assert not w.dirty and not w.live_notice.isVisible()
    assert w.answers["gross_description"] == "Prvi opis." and w.case_row["rev"] == 2


def test_case_list_shows_a_colleagues_new_case(two_pcs, protocols, window):
    a, b, admin, pat = two_pcs
    w = window(a, admin)
    assert w.case_list.count() == 0
    b.save(None, _meta("702/26"), _proto(protocols), {}, "t", user=pat)
    w.live.tick()
    assert w.case_list.count() == 1 and "702/26" in w.case_list.item(0).text()


def test_interval_follows_the_administrator(two_pcs, window):
    a, b, admin, pat = two_pcs
    w = window(a, admin)
    assert w.live.timer.interval() == 15_000
    live.set_interval(b, 30, admin)
    assert w.live.apply_interval() == 30 and w.live.timer.interval() == 30_000
    rows = {r["host"]: r for r in __import__("sinoptik.workplace", fromlist=["pcs"]).pcs(a.conn)}
    assert rows[storage.hostname()]["username"] == "admin" and rows[storage.hostname()]["online"]


# ---------------------------------------------------------------- v0.59.1: the fast pair and the Administrator
def test_one_statement_brings_counters_and_both_intervals(two_pcs):
    a, b, admin, pat = two_pcs
    counts, settings = live.poll(a.conn)
    assert set(counts) == set(live.AREAS) and settings == {}
    live.set_interval(b, 40, admin)
    live.set_fast(b, 3, admin)
    counts, settings = live.poll(a.conn)
    assert live.general_from(settings) == 40 and live.fast_from(settings) == 3
    assert not a.conn.in_transaction                                    # nothing is held, nothing written
    assert a.conn.execute("PRAGMA busy_timeout").fetchone()[0] == storage.BUSY_MS   # a save still waits 15 s
    from sinoptik.auth import AuthError
    with pytest.raises(AuthError):
        live.set_fast(b, 2, pat)
    assert live.set_fast(b, 0, admin) == live.FAST_MIN == 1
    assert live.set_fast(b, 99, admin) == live.FAST_MAX == 15
    assert live.set_interval(b, 1, admin) == live.MIN_SECONDS == 2
    assert live.set_interval(b, 999, admin) == live.MAX_SECONDS == 120
    b.set_setting(live.FAST_KEY, "x")
    assert live.fast_seconds(a) == live.FAST_DEFAULT == 2


@pytest.mark.parametrize("role, fast", [("grossing", True), ("makroskop", True), ("pathologist", False),
                                        ("lab", False), (None, False)])
def test_grossing_and_makroskop_check_every_two_seconds(two_pcs, qapp, role, fast):
    from sinoptik import workplace as W
    from sinoptik.ui import live as live_ui
    a, b, admin, pat = two_pcs
    W.set_current(role)
    r = live_ui.LiveRefresh(a)
    assert r.timer.interval() == (2_000 if fast else 15_000)
    live.set_fast(b, 4, admin)                       # the Administrator, on his PC: applies at the next tick here
    live.set_interval(b, 25, admin)
    r.tick()
    assert r.timer.interval() == (4_000 if fast else 25_000)


def test_the_pair_sees_each_others_save_at_the_next_tick(two_pcs, protocols, window):
    """Makroskop (technician's gross text) and Makroskopija (the pathologist's case) – each window learns the
    other's save at its next check, within the fast interval."""
    from sinoptik import workplace as W
    a, b, admin, pat = two_pcs
    W.set_current(W.GROSSING)
    p = _proto(protocols)
    cid = b.save(None, _meta(), p, {"gross_description": "Prvi opis."}, "t", user=pat)
    assert b.acquire_lock(cid, pat) is None          # the technician writes it on the Makroskop PC
    w = window(a, admin)
    assert w.live.timer.interval() == 2_000
    w.open_case(cid)
    w.live.tick()
    b.save(cid, _meta(), p, {"gross_description": "Tehničar je dopisao."}, "t", user=pat, expected_rev=1)
    assert w.live.tick() == {live.CASES}
    assert w.answers["gross_description"] == "Tehničar je dopisao."


def test_a_slow_or_locked_share_falls_back_quietly(two_pcs, qapp, tmp_path, monkeypatch):
    from sinoptik import workplace as W
    from sinoptik.ui import live as live_ui
    monkeypatch.setenv("SINOPTIK_LOG_DIR", str(tmp_path / "log"))
    a, b, admin, pat = two_pcs
    W.set_current(W.MAKROSKOP)
    r = live_ui.LiveRefresh(a)
    assert r.timer.interval() == 2_000
    # a colleague's write holds the file: the check gives up after a short wait instead of 15 s
    b.conn.execute("BEGIN EXCLUSIVE")
    t0 = time.perf_counter()
    assert r.tick() == set()
    waited = time.perf_counter() - t0
    b.conn.rollback()
    assert waited < 3, waited
    assert r.timer.interval() == 15_000 and r.backoffs == 1 and r.failures == 1
    assert a.conn.execute("PRAGMA busy_timeout").fetchone()[0] == storage.BUSY_MS
    text = live_ui.log_path().read_text(encoding="utf-8")
    assert "sporo" in text and "15 s umesto 2 s" in text
    r.tick()                                          # works again, but stays on the general interval for a while
    assert r.timer.interval() == 15_000 and r.backoffs == 1
    r.backoff_until = 0                               # ... the while is over
    r.tick()
    assert r.timer.interval() == 2_000
    real = r.watch.check                              # a check that takes too long for 2 s
    monkeypatch.setattr(r.watch, "check", lambda: (time.sleep(1.1), real())[1])
    r.tick()
    assert r.timer.interval() == 15_000 and r.backoffs == 2
    st = r.stats()
    assert st["n"] >= 4 and st["worst_ms"] >= 1000 and st["backoffs"] == 2 and st["interval_s"] == 15


def test_the_pathologist_pc_never_backs_off(two_pcs, qapp, monkeypatch, tmp_path):
    from sinoptik.ui import live as live_ui
    monkeypatch.setenv("SINOPTIK_LOG_DIR", str(tmp_path / "log"))
    a, b, admin, pat = two_pcs
    r = live_ui.LiveRefresh(a)
    b.conn.execute("BEGIN EXCLUSIVE")
    r.tick()
    b.conn.rollback()
    assert r.backoffs == 0 and r.timer.interval() == 15_000 and not live_ui.log_path().exists()


def test_slow_work_keeps_the_general_pace_on_the_fast_pair(two_pcs, qapp):
    """The update check (v0.54) follows paced(), not every 2 s check."""
    from sinoptik import workplace as W
    from sinoptik.ui import live as live_ui
    a, b, admin, pat = two_pcs
    W.set_current(W.GROSSING)
    r = live_ui.LiveRefresh(a)
    paced = []
    r.paced.connect(lambda: paced.append(1))
    for _ in range(5):
        r.tick()
    assert paced == []
    r._paced_at -= 15
    r.tick()
    assert paced == [1]


def test_each_pc_reports_its_check_times_to_the_administrator(two_pcs, qapp, monkeypatch):
    from sinoptik import workplace as W
    from sinoptik.ui import live as live_ui
    from sinoptik.ui.workplace import COLUMNS, WorkplacesDialog
    monkeypatch.setattr(storage, "hostname", lambda: "PAT-MAKRO")
    a, b, admin, pat = two_pcs
    W.set_role(b.conn, "PAT-MAKRO", W.MAKROSKOP, admin)
    W.set_current(W.MAKROSKOP, "PAT-MAKRO")
    r = live_ui._shared["refresh"] = live_ui.LiveRefresh(a)
    for _ in range(3):
        r.tick()
    r._write_seen(force=True)                         # the minute row carries the check times
    st = live.all_stats(b.conn)["PAT-MAKRO"]
    assert st["n"] >= 3 and st["interval_s"] == 2 and st["fast"] is True
    assert "prosek" in live.stats_text(st) and "na 2 s" in live.stats_text(st)
    d = WorkplacesDialog(b, admin)
    col = COLUMNS.index("Provera osvežavanja")
    row = next(i for i in range(d.table.rowCount()) if d.table.item(i, 0).data(0x0100) == "PAT-MAKRO")
    assert "prosek" in d.table.item(row, col).text()
    assert d.fast.value() == 2 and "Ovaj računar" in d.measured.text()
    d.fast.setValue(1)
    d.interval.setValue(10)
    d.save()
    assert live.fast_seconds(a) == 1 and live.interval_seconds(a) == 10


def test_a_clean_case_reloads_without_moving_the_cursor(two_pcs, protocols, window, qapp, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from sinoptik.ui import live as live_ui
    a, b, admin, pat = two_pcs
    p = _proto(protocols)
    cid = b.save(None, _meta(), p, {"gross_description": "Prvi opis tkiva."}, "t", user=pat)
    w = window(a, admin)                              # the case is open for writing here, nothing typed yet

    def colleague_writes(text):                       # (straight into the database, as another PC would)
        b.conn.execute("UPDATE cases SET answers = ?, rev = rev + 1, updated_by = 'pat' WHERE id = ?",
                       (__import__("json").dumps({"gross_description": text}), cid))
        b.conn.commit()
    w.open_case(cid)
    w.live.tick()
    edit = w.form.widgets["gross_description"].edit
    edit.setFocus()
    tc = edit.textCursor()
    tc.setPosition(5)
    edit.setTextCursor(tc)
    # the offscreen test platform gives no window the keyboard: the field the user clicked into stands for it
    monkeypatch.setattr(live_ui.QApplication, "focusWidget", staticmethod(lambda: edit))
    monkeypatch.setattr(w, "isActiveWindow", lambda: True)
    colleague_writes("Prvi opis tkiva, dopunjen.")
    w.live.tick()
    new = w.form.widgets["gross_description"].edit
    assert new.toPlainText() == "Prvi opis tkiva, dopunjen."      # v0.122.7: the same form, the new case loaded
    assert w.focusWidget() is new and new.textCursor().position() == 5
    assert not w.dirty and not w.live_notice.isVisible()
    monkeypatch.setattr(live_ui.QApplication, "focusWidget", staticmethod(lambda: w.f_case))
    w.f_case.setCursorPosition(2)
    colleague_writes("Treći.")
    w.live.tick()
    assert w.answers["gross_description"] == "Treći." and w.focusWidget() is w.f_case
    assert w.f_case.cursorPosition() == 2


def test_a_running_dictation_is_never_reloaded(two_pcs, protocols, window):
    a, b, admin, pat = two_pcs
    p = _proto(protocols)
    cid = b.save(None, _meta(), p, {"gross_description": "Prvi opis."}, "t", user=pat)
    assert b.acquire_lock(cid, pat) is None
    w = window(a, admin)
    w.open_case(cid)
    w.live.tick()
    bar = w.form.widgets["gross_description"].dictation
    edit = w.form.widgets["gross_description"].edit
    bar.state = "recording"                           # the pathologist dictates, nothing written yet
    try:
        b.save(cid, _meta(), p, {"gross_description": "Drugi opis."}, "t", user=pat, expected_rev=1)
        w.live.tick()
        assert w.form.widgets["gross_description"].edit is edit and w.live_notice.isVisible()
        assert w.answers["gross_description"] == "Prvi opis."
    finally:
        bar.state = "idle"


def test_coming_to_the_front_checks_at_once(two_pcs, protocols, window):
    from PySide6.QtCore import Qt
    a, b, admin, pat = two_pcs
    w = window(a, admin)
    seen = []
    w.live.changed.connect(lambda areas: seen.append(set(areas)))
    b.save(None, _meta("704/26"), _proto(protocols), {}, "t", user=pat)
    w.live._app_state(Qt.ApplicationActive)           # Sinoptik comes to the front: a check is due in 50 ms ...
    assert w.live._poke_pending
    w.live._poked()                                   # ... (run here, without spinning the event loop)
    assert seen and live.CASES in seen[0] and not w.live._poke_pending
    w.live.stop()                                     # a stopped check never runs, not even a due one
    w.live._app_state(Qt.ApplicationActive)
    seen.clear()
    b.save(None, _meta("705/26"), _proto(protocols), {}, "t", user=pat)
    w.live._poked()
    assert seen == [] and not w.live.timer.isActive() and not w.live._poke_pending
