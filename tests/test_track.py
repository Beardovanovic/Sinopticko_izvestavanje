"""„Praćenje uzoraka”: the Administrator's ordered stations (starter list once), the station of each PC, scans of
cassette, slide and case-code labels (unknown or unreadable: a warning, nothing stored), typed items, append-only
scans, the timeline with the events BRPIS already records (labels printed, grossing, finished orders, the archive)
without copying them, „Nije viđeno”, rights; in the windows: the board's action and counter, scanning with
confirmation lines, the timeline, the stations tab, and the timeline in the archive's lookup for doctors."""
import os
from datetime import datetime, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import archive as A  # noqa: E402
from sinoptik import live  # noqa: E402
from sinoptik import track as T  # noqa: E402
from sinoptik.db import SCHEMA_VERSION  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("track") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    try:
        db.conn.close()
    except Exception:  # noqa: BLE001
        pass


def _st(db, name):
    return next(s["id"] for s in T.stations(db.conn, active_only=False) if s["name"] == name)


def _old_scan(db, item, station, hours_ago, user="imu"):
    """A scan as if made `hours_ago` hours ago (the table is append-only: inserted with that time)."""
    s = T.station(db.conn, _st(db, station))
    at = (datetime.now() - timedelta(hours=hours_ago)).isoformat(timespec="seconds")
    db.conn.execute("INSERT INTO track_scans (case_number, kind, mark, slide, station_id, station, at, username,"
                    " user_name, host) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (item.case, item.kind, item.mark, item.slide, s["id"], s["name"], at, user, user, "pc"))
    db.conn.commit()


# ---------------------------------------------------------------- the core (no Qt)
def test_tables_starter_stations_and_live(lab):
    db, u = lab
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert [s["name"] for s in T.stations(db.conn)] == list(T.STARTER)
    assert T.final_station(db.conn)["name"] == "Predato patologu" and T.unseen_hours(db.conn) == 48
    T.create(db.conn)                                   # the starter list goes in once
    assert len(T.stations(db.conn, active_only=False)) == len(T.STARTER)
    triggers = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"live_track_stations_insert", "live_track_scans_insert"} <= triggers
    before = live.counters(db.conn)[live.LAB]
    T.add_station(db.conn, u["admin"], "Kontrola")
    assert live.counters(db.conn)[live.LAB] > before


def test_stations_order_names_and_rights(lab):
    db, u = lab
    sid = T.add_station(db.conn, u["admin"], "Kontrola kvaliteta")
    assert T.final_station(db.conn)["id"] == sid                  # the last of the list counts as handed over
    T.move_station(db.conn, u["admin"], sid, -1)
    assert [s["name"] for s in T.stations(db.conn)][-2:] == ["Kontrola kvaliteta", "Predato patologu"]
    with pytest.raises(T.TrackError, match="već postoji"):
        T.add_station(db.conn, u["admin"], "prijem")
    T.rename_station(db.conn, u["admin"], sid, "QC")
    T.set_station_active(db.conn, u["admin"], sid, False)
    assert "QC" not in [s["name"] for s in T.stations(db.conn)]
    for who in ("imu", "pat"):
        with pytest.raises(T.TrackError, match="administrator"):
            T.add_station(db.conn, u[who], "X")
        with pytest.raises(T.TrackError, match="administrator"):
            T.set_unseen_hours(db.conn, u[who], 24)
    T.set_unseen_hours(db.conn, u["admin"], 24)
    assert T.unseen_hours(db.conn) == 24
    with pytest.raises(T.TrackError, match="od 1"):
        T.set_unseen_hours(db.conn, u["admin"], 0)
    texts = [r[0] for r in db.conn.execute("SELECT text FROM track_log ORDER BY id")]
    assert texts[0] == "Novo mesto rada: Kontrola kvaliteta" and "Izbačeno iz upotrebe: QC" in texts
    # the station of a PC
    assert T.pc_station(db.conn, "PC-1") is None
    T.set_pc_station(db.conn, u["imu"], _st(db, "Sečenje"), host="PC-1")
    assert T.pc_station(db.conn, "PC-1")["name"] == "Sečenje" and T.pc_station(db.conn, "PC-2") is None
    with pytest.raises(T.TrackError, match="tehničar"):
        T.set_pc_station(db.conn, u["pat"], _st(db, "Prijem"), host="PC-1")
    with pytest.raises(T.TrackError, match="u upotrebi"):
        T.set_pc_station(db.conn, u["imu"], sid, host="PC-1")


def test_scans_unknown_labels_and_typed_items(lab):
    db, u = lab
    S.new_case(db, u["pat"], "1234/26")
    S.new_case(db, u["pat"], "110-112/26")
    cut = _st(db, "Sečenje")
    assert T.parse("1234/26-000002") == T.Item("1234/26", A.BLOCK, "000002")
    assert T.parse("1234/26-000002-3") == T.Item("1234/26", A.SLIDE, "000002", 3)
    assert T.parse("1234/26") == T.Item("1234/26", T.CASE)
    with pytest.raises(T.TrackError, match="nije pročitana"):
        T.parse("###")
    row = T.record(db.conn, u["imu"], cut, T.parse("1234/26-000002"), host="PC-1")
    assert row["station"] == "Sečenje" and row["user_name"] == "Mara Marković" and row["host"] == "PC-1"
    T.record(db.conn, u["his"], cut, T.parse("111/26-000001"))           # one number of a range
    with pytest.raises(T.TrackError, match="nije poznat"):
        T.record(db.conn, u["imu"], cut, T.parse("999/26-000001"))
    with pytest.raises(T.TrackError, match="mesto rada"):
        T.record(db.conn, u["imu"], None, T.parse("1234/26-000002"))
    with pytest.raises(T.TrackError, match="tehničar"):
        T.record(db.conn, u["pat"], cut, T.parse("1234/26-000002"))
    assert db.conn.execute("SELECT COUNT(*) FROM track_scans").fetchone()[0] == 2     # refused: nothing stored
    it = T.typed("1234/26", A.SLIDE, "2", 1)
    assert it == T.Item("1234/26", A.SLIDE, "000002", 1) and T.typed("1234/26", T.CASE) == T.Item("1234/26", T.CASE)
    assert T.record(db.conn, u["imu"], cut, it, manual=True)["manual"] == 1
    with pytest.raises(T.TrackError, match="oznaku"):
        T.typed("1234/26", A.BLOCK, "")
    with pytest.raises(Exception, match="append-only"):
        db.conn.execute("DELETE FROM track_scans")


def test_timeline_with_the_events_brpis_already_records(lab):
    db, u = lab
    case = S.new_case(db, u["pat"], "1234/26")
    db.conn.execute("INSERT INTO audit (case_id, at, action, user) VALUES (?, '2026-12-01T07:30:00', 'save', 'imu')",
                    (case["case_id"],))                  # the technician saved the grossing (CaseDB.save's row)
    db.conn.execute("INSERT INTO label_prints (number, kind, code, slide, stain, by_user, host, at) VALUES"
                    " ('1234/26', 'kasetica', '000001', 0, '', 'imu', 'pc', '2026-12-01T08:00:00'),"
                    " ('1234/26', 'plocica', '000001', 1, 'HE', 'his', 'pc', '2026-12-01T12:00:00')")
    db.conn.execute("INSERT INTO gross_activity (host, case_number, user, started_at, seen_at) VALUES"
                    " ('MAKRO', '1234/26', 'imu', ?, ?)", (datetime(2026, 12, 1, 7).timestamp(),) * 2)
    db.conn.commit()
    oid = S.order(db, u["pat"], case=case, block="1", antibodies=[S.add_antibodies(db, u["admin"], ("ER",))["ER"]])
    db.conn.execute("UPDATE lab_orders SET status='done', done_at='2026-12-02T10:00:00', done_name='Mara' WHERE id=?",
                    (oid,))
    db.conn.commit()
    _old_scan(db, T.Item("1234/26", A.BLOCK, "000001"), "Kalupljenje", 30)
    place = A.add_place(db.conn, u["admin"], "Arhiva 1")
    A.file_item(db.conn, u["imu"], place, A.Entry("1234/26", A.BLOCK, "000001"))
    rows = {r["material"]: r for r in T.timeline(db.conn, "1234/26")}
    assert list(rows) == ["Slučaj (ceo)", "Kalup 1", "Pločica 1 (kalup 1)"]
    whole = [e["text"] for e in rows["Slučaj (ceo)"]["events"]]
    assert whole[0].startswith("Slučaj otvoren na računaru za makroskopiju (MAKRO)")
    assert "Završeno i predato: Imunohistohemija, kalup 1" in whole and "Makroskopija sačuvana" in whole
    blk = rows["Kalup 1"]
    assert [e["kind"] for e in blk["events"]] == [T.EV_LABEL, T.EV_SCAN, T.EV_ARCHIVE]
    assert blk["last_place"] == "Arhiva: Arhiva 1"
    assert rows["Pločica 1 (kalup 1)"]["events"][0]["text"] == "Nalepnica pločice odštampana (HE)"
    assert db.conn.execute("SELECT COUNT(*) FROM track_scans").fetchone()[0] == 1     # nothing copied
    with pytest.raises(T.TrackError):
        T.timeline(db.conn, "nije broj")


def test_not_seen_list(lab):
    db, u = lab
    S.new_case(db, u["pat"], "1234/26")
    b1, b2, b3, b4 = (T.Item("1234/26", A.BLOCK, f"00000{n}") for n in (1, 2, 3, 4))
    _old_scan(db, b1, "Sečenje", 60)                    # lost: listed
    _old_scan(db, b2, "Predato patologu", 60)           # handed over: not listed
    _old_scan(db, b3, "Bojenje", 60)
    _old_scan(db, b3, "Bojenje", 2)                     # seen again lately: not listed
    _old_scan(db, b4, "Sečenje", 60)
    A.file_item(db.conn, u["imu"], A.add_place(db.conn, u["admin"], "Arhiva 1"),
                A.Entry("1234/26", A.BLOCK, "000004"))  # filed in the archive since: not listed
    rows = T.unseen(db.conn)
    assert [(r["item"], r["station"], r["hours"]) for r in rows] == [(b1, "Sečenje", 60)]
    assert T.unseen(db.conn, hours=100) == []


# ---------------------------------------------------------------- the windows
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ui(qapp, monkeypatch):
    from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox
    said = []
    reply = {"text": ("", False)}
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: said.append(("information", a[2])))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said.append(("warning", a[2])) or QMessageBox.Ok)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: reply["text"])
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.Rejected)
    return said, reply


def test_board_action_and_counter(lab, ui):
    from sinoptik.ui import track as TU
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    S.new_case(db, u["pat"], "1234/26")
    w = LabWindow(db, u["imu"], standalone=False)
    try:
        assert w.a_track.isVisible() and w.a_track.text() == T.BUTTON and w.track_timer.isActive()
        _old_scan(db, T.Item("1234/26", A.BLOCK, "000001"), "Sečenje", 60)
        TU.update_board(w)
        assert w.a_track.text() == "Praćenje uzoraka (1)…"
    finally:
        w.close()


def test_window_scanning_timeline_and_stations(lab, ui):
    from sinoptik.ui import track as TU
    said, reply = ui
    db, u = lab
    S.new_case(db, u["pat"], "1234/26")
    d = TU.TrackDialog(db, u["imu"])
    assert d.tabs.isTabVisible(d.tabs.indexOf(d.scan_tab)) and not d.tabs.isTabVisible(d.tabs.indexOf(d.stations_tab))
    d.scan.setText("1234/26-000001")
    d._scanned()
    assert "mesto rada" in d.status.text() and d.done.count() == 0          # no station yet: nothing stored
    d.station.setCurrentIndex(d.station.findText("Kalupljenje"))
    d._station_picked(0)
    assert T.pc_station(db.conn)["name"] == "Kalupljenje"
    d.scan.setText("1234/26-000001")
    d._scanned()
    assert d.done.count() == 1 and "1234/26 · Kalup 1 → Kalupljenje" in d.done.item(0).text()
    d.scan.setText("ne znam")
    d._scanned()
    assert d.status.text().startswith("⚠") and d.done.count() == 1 and not said    # a warning line, no pop-up
    d.m_case.setText("1234/26")
    d.m_kind.setCurrentIndex(d.m_kind.findData(T.CASE))
    d._typed()
    assert d.done.count() == 2 and "Slučaj (ceo)" in d.done.item(0).text()
    d.show_case("1234/26-000001")
    assert d.tabs.currentWidget() is d.case_tab and d.timeline.topLevelItemCount() == 2
    assert d.timeline.topLevelItem(1).text(1) == "Kalupljenje" and "2 stavki" in d.c_info.text()
    d.close()
    again = TU.TrackDialog(db, u["imu"])                 # the PC remembers its station
    assert again.station.currentText() == "Kalupljenje"
    again.close()
    a = TU.TrackDialog(db, u["admin"])
    assert a.tabs.isTabVisible(a.tabs.indexOf(a.stations_tab)) and a.s_list.count() == len(T.STARTER)
    reply["text"] = ("Kontrola", True)
    a._add()
    assert a.s_list.count() == len(T.STARTER) + 1
    a.s_list.setCurrentRow(a.s_list.count() - 1)
    a._move(-1)
    assert T.final_station(db.conn)["name"] == "Predato patologu"
    a.s_hours.setValue(12)
    a._save_hours()
    assert T.unseen_hours(db.conn) == 12
    a.close()


def test_doctors_see_the_timeline_in_the_archive_lookup(lab, ui):
    from sinoptik.ui import archive as AU
    db, u = lab
    S.new_case(db, u["pat"], "1234/26")
    _old_scan(db, T.Item("1234/26", A.BLOCK, "000001"), "Bojenje", 3)
    d = AU.ArchiveDialog(db, u["pat"])
    assert d.lookup("1234/26")
    assert d.l_timeline.topLevelItemCount() == 1 and d.l_timeline.topLevelItem(0).text(1) == "Bojenje"
    d.close()


# ---------------------------------------------------------------- v0.156.0 (TR1): „Provereno” and a bounded list
def _old_unseen(conn, now, hours):
    """The list as v0.155.0 computed it (GROUP BY over every scan, look-ups per row): the reference."""
    limit = (now - timedelta(hours=hours)).isoformat(timespec="seconds")
    final = T.final_station(conn)
    out = []
    for r in conn.execute("SELECT s.* FROM track_scans s JOIN (SELECT case_number, kind, mark, slide, MAX(id) AS last"
                          " FROM track_scans GROUP BY case_number, kind, mark, slide) m ON m.last = s.id"
                          " WHERE s.at < ? ORDER BY s.at, s.id", (limit,)):
        if final is not None and r["station_id"] == final["id"]:
            continue
        it = T.Item(r["case_number"], r["kind"], r["mark"] or "", r["slide"] or 0)
        if it.kind != T.CASE:
            row = A.find_item(conn, A.Entry(it.case, it.kind, it.mark, it.slide))
            if row is not None and ((row["filed_at"] or "") >= r["at"] or A._open_loan_item(conn, row["id"])):
                continue
        out.append((it, r["station"], r["at"]))
    return out


def _statements(conn, fn):
    n = [0]
    conn.set_trace_callback(lambda _s: n.__setitem__(0, n[0] + 1))
    try:
        fn()
    finally:
        conn.set_trace_callback(None)
    return n[0]


def _bulk_scans(db, cases, start=1, seed=7):
    import random
    rnd = random.Random(seed + start)
    st = T.stations(db.conn)
    now = datetime.now()
    rows = []
    for case in range(start, start + cases):
        at = now - timedelta(hours=rnd.randint(1, 24 * 60))
        for b in range(1, 4):
            last = len(st) if rnd.random() > 0.33 else rnd.randint(1, len(st) - 1)
            for i, s in enumerate(st[:last]):
                rows.append((f"{case}/26", A.SLIDE, f"{b:06d}", 1, s["id"], s["name"],
                             (at + timedelta(minutes=30 * i)).isoformat(timespec="seconds"), "imu", "imu", "pc"))
    with db.conn:
        db.conn.executemany("INSERT INTO track_scans (case_number, kind, mark, slide, station_id, station, at,"
                            " username, user_name, host) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    return now


def test_checked_takes_an_item_off_the_list_until_it_is_scanned_again(lab):
    db, u = lab
    S.new_case(db, u["pat"], "1234/26")
    b1, b2 = T.Item("1234/26", A.BLOCK, "000001"), T.Item("1234/26", A.SLIDE, "000002", 1)
    _old_scan(db, b1, "Sečenje", 60)
    _old_scan(db, b2, "Bojenje", 70)
    assert [r["item"] for r in T.unseen(db.conn)] == [b2, b1] and T.unseen_count(db.conn) == 2
    with pytest.raises(T.TrackError, match="napomenu"):
        T.mark_checked(db.conn, u["imu"], b1, "   ")
    with pytest.raises(T.TrackError, match="tehničar"):
        T.mark_checked(db.conn, u["pat"], b1, "nađen")
    with pytest.raises(T.TrackError, match="nije skenirano"):
        T.mark_checked(db.conn, u["imu"], T.Item("1234/26", A.BLOCK, "000009"), "nađen")
    before = live.counters(db.conn)[live.LAB]
    row = T.mark_checked(db.conn, u["imu"], b1, "  nađen   u fioci ", host="PC-1")
    assert row["note"] == "nađen u fioci" and row["user_name"] == "Mara Marković" and row["host"] == "PC-1"
    assert row["at"] and live.counters(db.conn)[live.LAB] > before        # the other boards see it
    assert [r["item"] for r in T.unseen(db.conn)] == [b2] and T.unseen_count(db.conn) == 1
    with pytest.raises(Exception, match="append-only"):
        db.conn.execute("DELETE FROM track_checked")
    ev = [e for r in T.timeline(db.conn, "1234/26") for e in r["events"] if e["kind"] == T.EV_CHECK]
    assert len(ev) == 1 and ev[0]["text"] == "Provereno (nije viđeno): nađen u fioci" and ev[0]["who"]
    _old_scan(db, b1, "Bojenje", 50)                     # scanned again and then lost again: back on the list
    assert [r["item"] for r in T.unseen(db.conn)] == [b2, b1]
    T.mark_checked(db.conn, u["admin"], b2, "uništeno")  # the Administrator may check too
    assert [r["item"] for r in T.unseen(db.conn)] == [b1]


def test_latest_scans_filled_once_from_the_history_and_kept_by_the_trigger(lab):
    db, u = lab
    _bulk_scans(db, 40)
    want = db.conn.execute("SELECT case_number, kind, mark, slide, MAX(id) FROM track_scans"
                           " GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4").fetchall()
    have = db.conn.execute("SELECT case_number, kind, mark, slide, scan_id FROM track_latest ORDER BY 1, 2, 3, 4")
    assert [tuple(r) for r in have] == [tuple(r) for r in want]
    # a database from before v0.156.0: no track_latest yet – filled once at the next start
    db.conn.executescript("DROP TABLE track_latest; DROP TRIGGER track_scans_latest;"
                          f" DELETE FROM settings WHERE key = '{T.LATEST_KEY}';")
    T.create(db.conn)
    have = db.conn.execute("SELECT case_number, kind, mark, slide, scan_id FROM track_latest ORDER BY 1, 2, 3, 4")
    assert [tuple(r) for r in have] == [tuple(r) for r in want]
    db.conn.execute("DELETE FROM track_latest")          # filled only once (a flag), never again at each start
    db.conn.commit()
    T.create(db.conn)
    assert db.conn.execute("SELECT COUNT(*) FROM track_latest").fetchone()[0] == 0


def test_not_seen_list_is_the_same_as_before_and_does_not_grow_with_history(lab):
    db, u = lab
    place = A.add_place(db.conn, u["admin"], "Arhiva 1")
    now = _bulk_scans(db, 200)
    for case in (3, 5, 8):                               # some filed in the archive since, one lent
        S.new_case(db, u["pat"], f"{case}/26")
        A.file_item(db.conn, u["imu"], place, A.Entry(f"{case}/26", A.SLIDE, "000001", 1))
    for hours in (1, 48, 24 * 20):
        new = [(r["item"], r["station"], r["at"]) for r in T.unseen(db.conn, now=now, hours=hours)]
        assert new == _old_unseen(db.conn, now, hours) and T.unseen_count(db.conn, now, hours) == len(new)
    T.add_station(db.conn, u["admin"], "Kontrola")      # another last station: the list follows it
    assert [(r["item"], r["station"], r["at"]) for r in T.unseen(db.conn, now=now)] == _old_unseen(db.conn, now, 48)
    one_month = _statements(db.conn, lambda: T.unseen(db.conn, now=now))
    _bulk_scans(db, 2000, start=1000)                    # ten times the history
    assert _statements(db.conn, lambda: T.unseen(db.conn, now=now)) == one_month <= 4      # v0.155.0: 7,131 a year
    assert _statements(db.conn, lambda: T.unseen_count(db.conn, now=now)) <= 4
    plan = " ".join(r[3] for r in db.conn.execute("EXPLAIN QUERY PLAN SELECT COUNT(*) " + T._OPEN_SQL.format(cmp="<"),
                                                  T._open_args(db.conn, now, 48)))
    assert "idx_track_latest_station_at" in plan and "SCAN track_scans" not in plan


def test_next_due_and_state(lab):
    db, u = lab
    S.new_case(db, u["pat"], "1234/26")
    assert T.next_due(db.conn) is None
    _old_scan(db, T.Item("1234/26", A.BLOCK, "000001"), "Sečenje", 10)
    due = T.next_due(db.conn)
    assert due is not None and abs((due - datetime.now()).total_seconds() - 38 * 3600) < 120
    s1 = T.unseen_state(db.conn)
    assert T.unseen_state(db.conn) == s1
    T.set_unseen_hours(db.conn, u["admin"], 12)
    assert T.unseen_state(db.conn) != s1


def test_board_counter_reads_only_a_fingerprint_until_something_changes(lab, ui, monkeypatch):
    from sinoptik.ui import track as TU
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    S.new_case(db, u["pat"], "1234/26")
    w = LabWindow(db, u["imu"], standalone=False)
    counted = []
    real = T.unseen_count
    monkeypatch.setattr(T, "unseen_count", lambda *a, **k: counted.append(1) or real(*a, **k))
    try:
        _old_scan(db, T.Item("1234/26", A.BLOCK, "000001"), "Sečenje", 60)
        TU.update_board(w)
        assert w.a_track.text() == "Praćenje uzoraka (1)…" and len(counted) == 1
        for _ in range(5):                               # the minute ticks: nothing changed, nothing counted
            TU.update_board(w)
        assert len(counted) == 1
        _old_scan(db, T.Item("1234/26", A.BLOCK, "000002"), "Sečenje", 47)     # not yet on the list
        TU.update_board(w)
        assert len(counted) == 2 and w.a_track.text() == "Praćenje uzoraka (1)…"
        w.track_cache["due"] = datetime.now() - timedelta(seconds=1)          # its hour has come
        TU.update_board(w)
        assert len(counted) == 3
        T.mark_checked(db.conn, u["imu"], T.Item("1234/26", A.BLOCK, "000001"), "nađen")
        TU.update_board(w)
        assert len(counted) == 4
    finally:
        w.close()


def test_window_checked_button(lab, ui):
    from sinoptik.ui import track as TU
    said, reply = ui
    db, u = lab
    S.new_case(db, u["pat"], "1234/26")
    b1 = T.Item("1234/26", A.BLOCK, "000001")
    _old_scan(db, b1, "Sečenje", 60)
    d = TU.TrackDialog(db, u["imu"])
    assert d.u_table.rowCount() == 1 and not d.u_check.isEnabled() and not d.u_check.isHidden()
    d.u_table.selectRow(0)
    assert d.u_check.isEnabled()
    reply["text"] = ("", True)                           # no note: refused, still listed
    d._check_unseen()
    assert said and "napomenu" in said[-1][1] and d.u_table.rowCount() == 1
    reply["text"] = ("nađen na stolu za sečenje", True)
    d.u_table.selectRow(0)
    d._check_unseen()
    assert d.u_table.rowCount() == 0 and "Skenirano, a nije viđeno" in d.u_info.text()
    r = db.conn.execute("SELECT * FROM track_checked").fetchone()
    assert r["note"] == "nađen na stolu za sečenje" and r["username"] == u["imu"].username
    d.close()
