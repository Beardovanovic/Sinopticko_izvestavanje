"""Optimisation PR A (review of 6 Dec 2026, findings 1, 2 and 7): indexes and stamps.

Covers: the case list, the built-in lists and their counts read the covering index idx_cases_list (for the
administrator and for a pathologist, whose four owner columns would otherwise make SQLite read the whole table);
their rows are the same as those of the queries before the change; the search box waits for a typing pause while a
text set by the program still refreshes at once; the minute heartbeat reads the list again only when a lock ran out;
the lab board's finished column of one day reads idx_lab_orders_closed; a search by a whole PH number keeps its ids
until the register changes; the stamps of the imaging and NM windows read their updated_at indexes."""
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import db as D  # noqa: E402
from sinoptik import worklists as W  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PROTO = "breast_invasive_res"
COLS = ("c.id, c.case_number, c.patient_id, c.protocol_id, c.status, c.updated_at, c.finalized_by,"
        " c.et_stage, c.et_case, e.case_number AS et_number")


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "c.db", protocols)
    mk = lambda n, role: db.users.create(n, n, role, "lozinka-1234", title="dr", must_change=False)
    return db, {"admin": mk("admin", "admin"), "pat": mk("pat", "pathologist"), "pat2": mk("pat2", "pathologist"),
                "rez": mk("rez", "resident")}


def _cases(db, protocols, u, n=40):
    """n cases of three owners; many share one updated_at, so that the order of equal times matters."""
    owners = [u["pat"], u["pat2"], u["rez"]]
    for i in range(n):
        who = owners[i % 3]
        meta = {"case_number": f"{100 + i}/26", "patient_id": f"P-{i % 7}", "pathologist": "",
                "assigned_to": "pat" if i % 5 == 0 else None}
        db.save(None, meta, protocols[PROTO], {}, "Tekst.", "final" if i % 4 == 0 and who.role != "resident"
                else "draft", user=who)
    same = datetime(2026, 12, 6, 10, 0).isoformat(timespec="seconds")
    db.conn.execute("UPDATE cases SET updated_at=? WHERE id % 3 = 0", (same,))
    db.conn.commit()


def _plans(db, call):
    """The query plans of every SELECT on cases that call() makes (statements as SQLite ran them)."""
    seen = []
    db.conn.set_trace_callback(seen.append)
    try:
        call()
    finally:
        db.conn.set_trace_callback(None)
    return [(s, [r[3] for r in db.conn.execute("EXPLAIN QUERY PLAN " + s)])
            for s in seen if s.lstrip().upper().startswith("SELECT") and "FROM cases c" in s]


# ---------------------------------------------------------------- finding 1: the case list
@pytest.mark.parametrize("who", ["admin", "pat", "rez"])
def test_case_list_and_counts_read_the_covering_index(env, protocols, who):
    db, u = env
    _cases(db, protocols, u)
    user = u[who]
    plans = _plans(db, lambda: (db.quick_search("", user=user), W.counts(db, user)))
    assert len(plans) == 2
    for sql, plan in plans:
        assert any("idx_cases_list" in p for p in plan), (sql, plan)
        assert not any(re.match(r"SCAN c\b", p) and "idx_cases_list" not in p for p in plan), plan
        assert not any("MULTI-INDEX OR" in p for p in plan), plan


def test_list_index_is_made_at_every_start_without_a_schema_bump(env, protocols, tmp_path):
    db, _ = env
    db.conn.execute("DROP INDEX idx_cases_list")
    db.conn.execute("DROP INDEX idx_lab_orders_closed")
    db.conn.execute("DELETE FROM settings WHERE key LIKE 'start_ok:%'")   # SU2: an older program left no mark
    db.conn.commit()
    path = db.path
    db.conn.close()
    again = CaseDB(path, protocols)
    names = {r[0] for r in again.conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"idx_cases_list", "idx_lab_orders_closed"} <= names
    assert again.conn.execute("PRAGMA user_version").fetchone()[0] == D.SCHEMA_VERSION


@pytest.mark.parametrize("who", ["admin", "pat", "pat2", "rez"])
def test_case_list_rows_are_those_of_the_old_query(env, protocols, who):
    db, u = env
    _cases(db, protocols, u)
    user = u[who]
    own = "" if who == "admin" else \
        " WHERE (c.created_by=? OR c.prepared_by=? OR c.finalized_by=? OR c.assigned_to=?)"
    args = [] if who == "admin" else [who] * 4
    for limit in (500, 7, 13):              # a cut inside a run of equal times takes the same rows
        old = [{**dict(r), "et_hit": False} for r in db.conn.execute(
            f"SELECT {COLS} FROM cases c NOT INDEXED LEFT JOIN cases e ON e.id = c.et_case{own}"
            " ORDER BY c.updated_at DESC, c.id DESC LIMIT ?", (*args, limit))]
        assert db.quick_search("", limit=limit, user=user) == old
        assert W.rows(db, user, {"base": ""}, limit=limit) == old
    assert db.quick_search("", user=user)                  # every account has cases in this set


def test_counts_are_those_counted_one_by_one(env, protocols):
    db, u = env
    _cases(db, protocols, u)
    for who in ("admin", "pat", "pat2", "rez"):
        user = u[who]
        got = W.counts(db, user)
        for key, n in got.items():
            assert n == len(W.case_ids(db, user, key)), (who, key)


def test_search_text_still_finds_by_number_and_patient(env, protocols):
    db, u = env
    _cases(db, protocols, u)
    rows = db.quick_search("113/26", user=u["pat2"])
    assert [r["case_number"] for r in rows] == ["113/26"]
    assert {r["patient_id"] for r in db.quick_search("P-3", user=u["admin"])} == {"P-3"}
    assert db.quick_search("113/26", user=u["pat"]) == []    # not that pathologist's case


# ---------------------------------------------------------------- finding 1: the window
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def window(qapp, protocols, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox
    import sinoptik.ui.main_window as MW
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    made = []

    def make(db, user):
        w = MW.MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        made.append(w)
        return w
    yield make
    for w in made:
        w.dirty = False
        w.close()
        for f in w.findChildren(MW._ActivityFilter):
            QApplication.instance().removeEventFilter(f)


def _listed(w):
    return [w.case_list.item(i).text() for i in range(w.case_list.count())]


def test_typing_waits_for_a_pause_and_set_text_refreshes_at_once(window, env, protocols, monkeypatch):
    from sinoptik.ui import main_window as MW
    db, u = env
    _cases(db, protocols, u, n=12)
    w = window(db, u["admin"])
    calls = []
    real = w.refresh_case_list
    monkeypatch.setattr(w, "refresh_case_list", lambda *a: (calls.append(w.search.text()), real())[1])
    w._search_timer.timeout.disconnect()
    w._search_timer.timeout.connect(w.refresh_case_list)
    for text in ("1", "10", "105"):                            # as typed, one key after another
        w._search_edited(text)
        w.search.blockSignals(True)
        w.search.setText(text)
        w.search.blockSignals(False)
        w._search_changed(text)
    assert calls == [] and w._search_timer.isActive()
    assert MW.SEARCH_PAUSE_MS == w._search_timer.interval() == 300
    w._search_timer.stop()
    w._search_timer.timeout.emit()                             # the pause came
    assert calls == ["105"] and len(_listed(w)) == 1
    calls.clear()
    w.search.setText("")                                       # the program (a saved list, a scan) sets the text
    assert calls == [""] and not w._search_timer.isActive() and len(_listed(w)) == 12


def _wait_until(ok, timeout_ms: int = 10_000) -> bool:
    """Runs the event loop until ok() is true or the time is up (PySide6's QTest has no qWaitFor)."""
    from PySide6.QtCore import QDeadlineTimer
    from PySide6.QtTest import QTest
    deadline = QDeadlineTimer(timeout_ms)
    while not ok():
        if deadline.hasExpired():
            return False
        QTest.qWait(20)
    return True


def test_real_typing_goes_through_the_timer(window, env, protocols):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    db, u = env
    _cases(db, protocols, u, n=12)
    w = window(db, u["admin"])
    w.show()
    w.search.setFocus()
    QTest.keyClicks(w.search, "105")
    assert w._search_timer.isActive() and len(_listed(w)) == 12   # not yet: the list waits for the pause
    # the pause, then the list: waited for up to 10 s, not a fixed 0.7 s – on a busy Windows runner the event loop can
    # be held longer than that (the v0.151.0 main build saw 12 == 1 after 0.7 s while the PR run passed)
    assert _wait_until(lambda: len(_listed(w)) == 1), _listed(w)
    QTest.keyClick(w.search, Qt.Key_Backspace)
    want = len(db.quick_search("10", user=u["admin"]))
    assert want == 11                                                               # 100-109/26 and 110/26
    assert _wait_until(lambda: len(_listed(w)) == want), _listed(w)


def test_heartbeat_reads_the_list_only_when_a_lock_ran_out(window, env, protocols, monkeypatch):
    db, u = env
    _cases(db, protocols, u, n=6)
    w = window(db, u["admin"])
    cid = db.quick_search("", user=u["admin"])[0]["id"]
    assert db.acquire_lock(cid, u["pat"]) is None
    w.refresh_case_list()
    calls = []
    real = w.refresh_case_list
    monkeypatch.setattr(w, "refresh_case_list", lambda *a: (calls.append(1), real())[1])
    w._heartbeat()
    assert calls == []                                         # nothing changed: no read of the list
    old = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=D.LOCK_STALE_SECONDS + 60)).isoformat(timespec="seconds")
    db.conn.execute("UPDATE case_locks SET heartbeat=? WHERE case_id=?", (old, cid))   # that PC went away
    db.conn.commit()
    w._heartbeat()
    assert calls == [1]                                        # the lock mark leaves the list
    w._heartbeat()
    assert calls == [1]


# ---------------------------------------------------------------- finding 2: the lab board's finished column
@pytest.fixture()
def lab_env(protocols, tmp_path):
    import lab_support as S
    path = S.template(tmp_path / "base.db", protocols)
    return S.fresh(path, tmp_path, protocols)


def test_finished_column_of_a_day_reads_its_index(lab_env):
    db, _ = lab_env
    seen = []
    db.conn.set_trace_callback(seen.append)
    db.lab.board("both")
    db.conn.set_trace_callback(None)
    done = [s for s in seen if "substr(COALESCE(done_at, closed_at), 1, 10) =" in s and "SELECT *" in s]
    assert done, seen
    plan = [r[3] for r in db.conn.execute("EXPLAIN QUERY PLAN " + done[0])]
    assert any("idx_lab_orders_closed" in p for p in plan), plan


def test_search_by_a_whole_number_keeps_its_ids_until_the_register_changes(lab_env):
    import lab_support as S
    db, u = lab_env
    case = S.new_case(db, u["pat"], number="1234/26")
    oid = S.order(db, u["pat"], service=("histo", S.BLOCK_VIEW), case=case, block="1")
    db.conn.execute("UPDATE lab_orders SET status='done', done_at=? WHERE id=?",
                    (datetime.now().isoformat(timespec="seconds"), oid))
    db.conn.commit()
    db.lab._log(oid, "test", None)
    db.conn.commit()
    first = db.lab.board("all", done_number="1234/26")
    assert [o["id"] for o in first["done"]] == [oid] and first["total"]["done"] == 1
    seen = []
    db.conn.set_trace_callback(seen.append)
    again = db.lab.board("all", done_number="1234/26")
    db.conn.set_trace_callback(None)
    assert [o["id"] for o in again["done"]] == [oid]
    assert not any("LIKE" in s and "case_number" in s and "status IN ('done', 'impossible')" in s for s in seen)
    # another card of the case is finished: the register's stamp moves and the look is made again
    other = S.order(db, u["pat"], service=("histo", S.BLOCK_VIEW), case=case, block="2")
    db.conn.execute("UPDATE lab_orders SET status='done', done_at=? WHERE id=?",
                    (datetime.now().isoformat(timespec="seconds"), other))
    db.conn.commit()
    db.lab._log(other, "test", None)
    db.conn.commit()
    assert sorted(o["id"] for o in db.lab.board("all", done_number="1234/26")["done"]) == sorted([oid, other])
    assert db.lab.board("all", done_number="1235/26")["done"] == []      # another number is another look


# ---------------------------------------------------------------- finding 7: the stamps
@pytest.mark.parametrize("module, table, index", [
    ("imaging", "imaging_reports", "imaging_reports_updated"),
    ("imaging_orders", "imaging_orders", "imaging_orders_updated"),
    ("thyroid", "nm_reports", "nm_reports_updated"),
    ("thyroid_orders", "nm_orders", "nm_orders_updated"),
])
def test_stamps_read_their_updated_at_index(env, module, table, index):
    import importlib
    db, _ = env
    m = importlib.import_module(f"sinoptik.{module}")
    store = {"imaging": "ImagingStore", "imaging_orders": "OrderStore", "thyroid": "NmStore",
             "thyroid_orders": "NmOrderStore"}[module]
    getattr(m, store)(db.conn)
    plan = [r[3] for r in db.conn.execute(f"EXPLAIN QUERY PLAN SELECT MAX(updated_at) FROM {table}")]
    assert any(index in p for p in plan), plan
    assert getattr(m, store)(db.conn).stamp() is not None


def test_nm_orders_of_an_older_version_get_the_stamp_index(env):
    from sinoptik import thyroid_orders as TO
    db, _ = env
    TO.NmOrderStore(db.conn)
    db.conn.execute("DROP INDEX nm_orders_updated")
    db.conn.commit()
    TO.NmOrderStore(db.conn)                                   # the tables are there already
    assert db.conn.execute("SELECT 1 FROM sqlite_master WHERE name='nm_orders_updated'").fetchone()
