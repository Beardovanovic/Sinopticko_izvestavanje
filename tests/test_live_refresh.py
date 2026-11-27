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


def test_typing_is_never_overwritten(two_pcs, protocols, window):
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
    w.live_notice.load_btn.click()                    # „Učitaj sačuvanu verziju”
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
