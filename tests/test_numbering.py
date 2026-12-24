"""Fix group 7 (ten-PC stress test of v0.157.0, faults F4, F5, F6): a number two PCs need at the same moment is
given once. The number is read under the write lock (numbering.write_lock) and the database refuses a duplicate
(numbering.UNIQUE_RULES); duplicates already in the data never stop the program.

The "two PCs" here are two connections to one database file. PC 1 holds the write lock with its own new number
written but not committed (the moment the stress test caught); PC 2 starts its own write in a thread. With the fix
PC 2 waits for the lock, then reads PC 1's number and takes the next one (or is refused). Before the fix PC 2 read
the highest number before PC 1 committed and both got the same number."""
import os
import sqlite3
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import board, numbering, rfzo  # noqa: E402
from sinoptik import labels as LB  # noqa: E402
from sinoptik.db import CaseDB, ConflictError, NumberTaken  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PW = "lozinka-1234"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture
def two(tmp_path, protocols):
    """Two PCs on one database: (pc1, pc2, users)."""
    pc1 = CaseDB(tmp_path / "zajednicka.db", protocols)
    u = {"admin": pc1.users.create("admin", "Ana Admin", "admin", PW, must_change=False),
         "pat": pc1.users.create("pat", "Petar Patolog", "pathologist", PW, title="dr", must_change=False),
         "pat2": pc1.users.create("pat2", "Mira Patolog", "pathologist", PW, title="dr", must_change=False),
         "his": pc1.users.create("his", "Hana Histolab", "technician", PW, must_change=False, lab="histo")}
    pc2 = CaseDB(tmp_path / "zajednicka.db", protocols)
    yield pc1, pc2, u
    for d in (pc1, pc2):
        try:
            d.conn.close()
        except Exception:  # noqa: BLE001
            pass


def _new(db, protocols, number, user, status="draft", **kw):
    return db.save(None, {"case_number": number, "patient_id": "HID-1", "pathologist": user.display,
                          "assigned_to": user.username}, protocols["stomach"], {}, "tekst", status, user=user, **kw)


class _Result:
    def __init__(self):
        self.result = self.error = None


HOLD_S = 0.5


def _held_lock_then(pc1, write_own, other_call):
    """PC 1 (a connection of its own, in a thread) takes the write lock, writes its own number and keeps it
    uncommitted for HOLD_S; PC 2's call runs meanwhile and must wait for the lock; then PC 1 commits.
    Returns PC 2's result or error."""
    path = pc1 if isinstance(pc1, (str, Path)) else pc1.path
    held, done = threading.Event(), threading.Event()
    problem = []

    def pc1_work():
        conn = sqlite3.connect(path, timeout=20)
        try:
            conn.execute("BEGIN IMMEDIATE")
            write_own(conn)
            held.set()
            time.sleep(HOLD_S)
            conn.commit()
        except BaseException as e:  # noqa: BLE001
            problem.append(e)
            held.set()
        finally:
            conn.close()
            done.set()
    t = threading.Thread(target=pc1_work, daemon=True)
    t.start()
    assert held.wait(20)
    assert not problem, problem
    out = _Result()
    t0 = time.monotonic()
    try:
        out.result = other_call()
    except BaseException as e:  # noqa: BLE001
        out.error = e
    waited = time.monotonic() - t0
    assert done.wait(20) and not problem, problem
    assert waited >= HOLD_S * 0.6, f"PC 2 did not wait for the write lock ({waited:.2f} s): {out.error!r}"
    return out


# ---------------------------------------------------------------- the lock itself
def test_write_lock_commits_rolls_back_and_joins_an_open_transaction(tmp_path):
    conn = sqlite3.connect(tmp_path / "x.db")
    conn.execute("CREATE TABLE t (n INTEGER)")
    conn.commit()
    with numbering.write_lock(conn):
        assert conn.in_transaction                         # BEGIN IMMEDIATE: the lock from the first statement
        conn.execute("INSERT INTO t VALUES (1)")
    assert not conn.in_transaction and conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 1
    with pytest.raises(ValueError):
        with numbering.write_lock(conn):
            conn.execute("INSERT INTO t VALUES (2)")
            raise ValueError("odbijeno")
    assert not conn.in_transaction and conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 1
    conn.execute("INSERT INTO t VALUES (3)")              # a transaction already open: the block runs in it
    with numbering.write_lock(conn):
        conn.execute("INSERT INTO t VALUES (4)")
    assert not conn.in_transaction and conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 3
    conn.close()


def test_a_second_pc_waits_for_the_write_lock(tmp_path):
    b = sqlite3.connect(tmp_path / "x.db", timeout=10)
    b.execute("CREATE TABLE t (n INTEGER UNIQUE)")
    b.commit()

    def take():
        with numbering.write_lock(b):
            n = b.execute("SELECT COALESCE(MAX(n), 0) + 1 FROM t").fetchone()[0]
            b.execute("INSERT INTO t VALUES (?)", (n,))
        return n
    other = _held_lock_then(tmp_path / "x.db", lambda c: c.execute("INSERT INTO t VALUES (1)"), take)
    assert other.error is None and other.result == 2
    b.close()


# ---------------------------------------------------------------- F4: addendum number
def test_f4_two_addenda_at_the_same_moment_get_1_and_2(two, protocols):
    pc1, pc2, u = two
    cid = _new(pc1, protocols, "700/26", u["pat"], "final")

    def own(conn):
        conn.execute("INSERT INTO addenda (case_id, n, kind, text, created_at, signed_by, signature)"
                     " VALUES (?, 1, 'addendum', 'prvi', '2026-12-24T02:00:00', 'pat', 'sig')", (cid,))
    other = _held_lock_then(pc1, own, lambda: pc2.add_addendum(cid, "drugi", u["pat2"], "sig2"))
    assert other.error is None
    assert [(a["n"], a["text"]) for a in pc1.addenda(cid)] == [(1, "prvi"), (2, "drugi")]


def test_f4_the_database_refuses_a_second_addendum_with_the_same_number(two, protocols):
    pc1, _pc2, u = two
    cid = _new(pc1, protocols, "701/26", u["pat"], "final")
    pc1.add_addendum(cid, "prvi", u["pat"], "sig")
    with pytest.raises(sqlite3.IntegrityError):
        pc1.conn.execute("INSERT INTO addenda (case_id, n, kind, text, created_at, signed_by, signature)"
                         " VALUES (?, 1, 'addendum', 'dupli', '2026-12-24T02:00:00', 'pat', 'sig')", (cid,))
    pc1.conn.rollback()


def test_f4_sister_two_amendments_at_once_one_wins(two, protocols):
    pc1, pc2, u = two
    cid = _new(pc1, protocols, "702/26", u["pat"], "final")

    def own(conn):                                         # PC 1 is in the middle of its own „Izmeni izveštaj”
        conn.execute("UPDATE cases SET status='draft', version=version+1 WHERE id=?", (cid,))
    other = _held_lock_then(pc1, own, lambda: pc2.amend(cid, u["admin"], "druga izmena"))
    assert isinstance(other.error, ConflictError)          # the second sees the draft: no second version 1
    assert pc1.conn.execute("SELECT COUNT(*) FROM report_versions WHERE case_id=?", (cid,)).fetchone()[0] == 0
    assert {r[1] for r in pc1.conn.execute("PRAGMA index_list(report_versions)")} >= {"report_versions_number"}


# ---------------------------------------------------------------- F5: the same new PH number
def _insert_case(conn, number, cid_holder=None):
    cur = conn.execute("INSERT INTO cases (case_number, protocol_id, protocol_version, answers, created_at, updated_at,"
                       " status, rev) VALUES (?, 'stomach', '1', '{}', '2026-12-24T02:00:00', '2026-12-24T02:00:00',"
                       " 'draft', 1)", (number,))
    from sinoptik import casenum
    k = casenum.parse(number)
    conn.executemany("INSERT INTO case_nums (case_id, year, num) VALUES (?,?,?)",
                     [(cur.lastrowid, k.year, n) for n in k.numbers()])
    if cid_holder is not None:
        cid_holder.append(cur.lastrowid)


def test_f5_the_same_new_number_at_the_same_moment_is_refused_to_the_second_pc(two, protocols):
    pc1, pc2, u = two
    first = []
    other = _held_lock_then(pc1, lambda c: _insert_case(c, "800/26", first),
                            lambda: _new(pc2, protocols, "800/26", u["pat2"]))
    assert isinstance(other.error, NumberTaken) and "800/26" in str(other.error)
    assert [r["id"] for r in pc1.numbered_cases("800/26")] == first      # one case under the number


def test_f5_a_range_overlapping_a_number_just_saved_is_refused(two, protocols):
    pc1, pc2, u = two
    other = _held_lock_then(pc1, lambda c: _insert_case(c, "810/26"),
                            lambda: _new(pc2, protocols, "808-812/26", u["pat2"]))
    assert isinstance(other.error, NumberTaken) and "preklapa" in str(other.error)
    with pytest.raises(NumberTaken):                       # never, even when the window agreed to the exact number
        _new(pc2, protocols, "809-811/26", u["pat2"], same_number_ok=[r["id"] for r in pc2.numbered_cases("810/26")])


def test_f5_a_separate_report_under_the_same_number_needs_the_users_yes(two, protocols):
    pc1, pc2, u = two
    a = _new(pc1, protocols, "820/26", u["pat"])
    with pytest.raises(NumberTaken):
        _new(pc2, protocols, "820/26", u["pat2"])
    b = _new(pc2, protocols, "820/26", u["pat2"], same_number_ok=[a])    # „Sačuvati ipak kao poseban izveštaj?” – Da
    assert sorted(r["id"] for r in pc1.numbered_cases("820/26")) == sorted([a, b])
    with pytest.raises(NumberTaken):                       # a third one: the user agreed only to the first
        _new(pc1, protocols, "820/26", u["pat"], same_number_ok=[a])
    # existing cases: their own number saves as before (old data sharing a number too), a change is checked
    p = protocols["stomach"]
    meta = {"case_number": "820/26", "patient_id": "HID-1", "pathologist": u["pat"].display}
    pc1.save(a, meta, p, {"x": 1}, "tekst", "draft", user=u["pat"], expected_rev=pc1.rev(a))
    c = _new(pc1, protocols, "830/26", u["pat"])
    with pytest.raises(NumberTaken):
        pc1.save(c, dict(meta, case_number="819-821/26"), p, {}, "tekst", "draft", user=u["pat"],
                 expected_rev=pc1.rev(c))
    assert pc1.get(c)["case_number"] == "830/26"


def test_f5_ex_tempore_second_number_taken_meanwhile(two, protocols, monkeypatch):
    pc1, pc2, u = two
    p = protocols["stomach"]
    et = _new(pc1, protocols, "840/26", u["pat"])
    pc1.conn.execute("UPDATE cases SET et_stage='finding', status='final' WHERE id=?", (et,))
    pc1.conn.commit()
    from sinoptik import frozen
    real = frozen.check_second_number
    monkeypatch.setattr(frozen, "check_second_number",          # PC 2 checked before PC 1 saved 841/26
                        lambda db, c, text: ("841/26", "") if db is pc2 else real(db, c, text))
    _new(pc1, protocols, "841/26", u["pat"])
    with pytest.raises(ValueError, match="841/26"):
        pc2.create_linked_case(et, "841/26", p, u["pat2"])
    assert len(pc1.numbered_cases("841/26")) == 1


def test_f5_window_asks_its_usual_question_when_the_store_refuses(qapp_numbering, two, protocols, monkeypatch,
                                                                    tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox
    import sinoptik.ui.main_window as MW
    pc1, pc2, u = two
    asked, warned = [], []
    answer = {"q": QMessageBox.No}
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or answer["q"])
    w = MW.MainWindow(protocols, pc2, u["pat2"])
    w.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
    try:
        real = pc2.numbered_cases
        stale = {"left": 0}

        def numbered(number, exclude=None, user=None):          # the window looked a moment before PC 1 saved
            if stale["left"]:
                stale["left"] -= 1
                return []
            return real(number, exclude=exclude, user=user)
        monkeypatch.setattr(pc2, "numbered_cases", numbered)
        first = _new(pc1, protocols, "850/26", u["pat"])
        w.f_case.setText("850/26")
        w.f_pid.setText("HID-2")
        stale["left"] = 1
        assert not w.save("draft")                          # the user answers „Ne”: nothing saved, nothing lost
        assert asked and "850/26" in asked[-1] and "već postoji" in asked[-1]
        assert w.case_id is None and w.f_case.text() == "850/26" and w.f_pid.text() == "HID-2"
        assert [r["id"] for r in real("850/26")] == [first]
        answer["q"] = QMessageBox.Yes                       # „Da”: a separate report, saved
        assert w.save("draft") and w.case_id not in (None, first)
        assert len(real("850/26")) == 2 and not warned
    finally:
        w.dirty = False
        w.close()
        from PySide6.QtWidgets import QApplication
        for f in w.findChildren(MW._ActivityFilter):
            QApplication.instance().removeEventFilter(f)


@pytest.fixture(scope="module")
def qapp_numbering():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- F6: slide numbers
def _slides(number, n=1, stain="HE"):
    return LB.slide_labels(number, [LB.SlideSpec("000001", stain, n)])


def test_f6_two_lab_pcs_printing_slides_of_one_block_get_different_numbers(two):
    pc1, pc2, u = two

    def own(conn):                                          # PC 1 has just reserved slide 1 of block 1
        conn.execute("INSERT INTO label_prints (number, kind, code, slide, stain, by_user, host, at)"
                     " VALUES ('900/26', ?, '000001', 1, 'HE', 'his', 'PC1', '2026-12-24T02:00:00')", (LB.SLIDE,))
    other = _held_lock_then(pc1, own, lambda: rfzo.reserve_labels(pc2.conn, u["his"], _slides("900/26", 1, "PAS"),
                                                                  host="PC2"))
    assert other.error is None
    done, rows = other.result
    assert [(x.slide, x.stain) for x in done] == [(2, "PAS")] and len(rows) == 1
    got = pc1.conn.execute("SELECT slide, stain, host FROM label_prints WHERE number='900/26' ORDER BY slide").fetchall()
    assert [tuple(r) for r in got] == [(1, "HE", "PC1"), (2, "PAS", "PC2")]    # both printed, both counted (RFZO)


def test_f6_reserve_continues_release_gives_back_and_cassettes_count_once(two):
    pc1, _pc2, u = two
    done, rows = rfzo.reserve_labels(pc1.conn, u["his"], _slides("901/26", 2))
    assert [x.slide for x in done] == [1, 2]
    done2, rows2 = rfzo.reserve_labels(pc1.conn, u["his"], _slides("901/26", 2))   # a stale preview (1, 2)
    assert [x.slide for x in done2] == [3, 4]
    rfzo.release_labels(pc1.conn, rows2)                    # the printer failed: 3 and 4 are free again
    assert LB.next_slide_numbers(pc1.conn, "901/26") == {"000001": 3}
    cas = LB.cassette_labels("901/26", ["1", "2"])
    assert len(rfzo.reserve_labels(pc1.conn, u["his"], cas)[1]) == 2
    assert rfzo.reserve_labels(pc1.conn, u["his"], cas)[1] == []                 # printed again: counted once
    with pytest.raises(sqlite3.IntegrityError):             # the database refuses slide 1 twice, whatever the stain
        pc1.conn.execute("INSERT INTO label_prints (number, kind, code, slide, stain, at) VALUES"
                         " ('901/26', ?, '000001', 1, 'PAS', '2026-12-24')", (LB.SLIDE,))
    pc1.conn.rollback()


def test_f6_label_window_prints_the_reserved_numbers(two, qapp_numbering, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui.labels import LabelDialog
    pc1, pc2, u = two
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.Ok)
    _new(pc1, LB_PROTOCOLS(pc1), "910/26", u["pat"])
    qs = QSettings(str(tmp_path / "l.ini"), QSettings.IniFormat)
    d = LabelDialog(None, "910/26", slides=[LB.SlideSpec("000001", "HE", 2)], settings=qs, db=pc2, user=u["his"])
    try:
        out = LB.Output(driver="zpl_file", path=str(tmp_path / "a.zpl"))
        d.current_output = lambda: out
        assert [x.slide for x in d.labels()] == [1, 2]          # the preview
        monkeypatch.setattr(LB, "next_slide_numbers", lambda conn, case: {})       # this window looked ...
        rfzo.reserve_labels(pc1.conn, u["his"], _slides("910/26", 1), host="PC1")   # ... before PC 1 printed slide 1
        d.print_labels()
        text = (tmp_path / "a.zpl").read_text(encoding="utf-8")
        assert "910/26-000001-2" in text and "910/26-000001-3" in text and "910/26-000001-1" not in text
        assert "brojevi nastavljeni" in d.status.text()
        assert pc1.conn.execute("SELECT COUNT(*) FROM label_prints WHERE number='910/26'").fetchone()[0] == 3
        # a print that fails gives its numbers back
        out.path = str(tmp_path / "nema" / "folder" / "b.zpl")
        monkeypatch.setattr(LB, "send", lambda labels, o: (_ for _ in ()).throw(LB.PrintError("štampač ne radi")))
        d.print_labels()
        assert pc1.conn.execute("SELECT COUNT(*) FROM label_prints WHERE number='910/26'").fetchone()[0] == 3
    finally:
        d.close()


def LB_PROTOCOLS(db):
    return db.protocols


# ---------------------------------------------------------------- sisters
def test_konzilijum_same_meeting_at_once_gets_the_clear_message_and_the_next_position(two, protocols):
    from sinoptik import konzilijum as K
    pc1, pc2, u = two
    cid, other_cid = _new(pc1, protocols, "920/26", u["pat"]), _new(pc1, protocols, "921/26", u["pat"])
    board_id = K.add_board(pc1.conn, "Tumor board", u["admin"])

    def own(conn):                                          # PC 1 is putting case 920/26 on the meeting
        conn.execute("INSERT INTO konz_entries (case_id, board_id, meeting_date, position, added_at) VALUES"
                     " (?,?,?,1,'2026-12-24')", (cid, board_id, "2026-12-28"))
    other = _held_lock_then(pc1, own, lambda: K.add_case(pc2.conn, cid, board_id, "2026-12-28", user=u["pat2"]))
    assert isinstance(other.error, K.KonzError) and "već na konzilijumu" in str(other.error)   # not IntegrityError
    K.add_case(pc2.conn, other_cid, board_id, "2026-12-28", user=u["pat2"])
    assert [r[0] for r in pc1.conn.execute("SELECT position FROM konz_entries ORDER BY position")] == [1, 2]


def test_nm_order_number_waits_for_the_lock(tmp_path, protocols):
    from tests.test_thyroid_orders import _order, _users
    pc1 = CaseDB(tmp_path / "nm.db", protocols)
    u = _users(pc1)
    pc2 = CaseDB(tmp_path / "nm.db", protocols)
    s, report, o = _order(pc1, u)
    first = s.save(o, u["nm"])
    cols = [r[1] for r in pc1.conn.execute("PRAGMA table_info(nm_orders)") if r[1] != "id"]
    src = ", ".join("seq + 1" if c == "seq" else c for c in cols)

    def own(conn):                                          # PC 1 has just given the next NM number
        conn.execute(f"INSERT INTO nm_orders ({', '.join(cols)}) SELECT {src} FROM nm_orders WHERE id=?",
                     (first["id"],))
    from sinoptik import thyroid_orders as N
    s2 = N.NmOrderStore(pc2.conn)
    _s, _r, o2 = _order(pc2, u, report=report, n=2)
    other = _held_lock_then(pc1, own, lambda: s2.save(o2, u["nm"]))
    assert other.error is None and other.result["seq"] == first["seq"] + 2
    pc1.conn.close()
    pc2.conn.close()


# ---------------------------------------------------------------- duplicates already in the data
def test_duplicates_in_old_data_never_stop_the_program(tmp_path, protocols):
    path = tmp_path / "stara.db"
    db = CaseDB(path, protocols)
    pat = db.users.create("pat", "Petar Patolog", "pathologist", PW, title="dr", must_change=False)
    cid = _new(db, protocols, "950/26", pat, "final")
    db.conn.execute("DROP INDEX addenda_number")            # a database from before this version ...
    db.conn.execute("DROP INDEX label_prints_slide_number")
    for n in (1, 1, 2):                                      # ... where two PCs once took the same numbers
        db.conn.execute("INSERT INTO addenda (case_id, n, kind, text, created_at, signed_by, signature)"
                        " VALUES (?, ?, 'addendum', 'x', '2026-12-01T08:00:00', 'pat', 'sig')", (cid, n))
    for stain in ("HE", "PAS"):                              # before v0.154.0 every print started at slide 1
        db.conn.execute("INSERT INTO label_prints (number, kind, code, slide, stain, at) VALUES"
                        " ('950/26', ?, '000001', 1, ?, '2026-11-01')", (LB.SLIDE, stain))
    db.conn.execute("DELETE FROM settings WHERE key LIKE 'start_ok:%'")   # SU2: an older program left no mark
    db.conn.commit()
    db.conn.close()
    log = Path(os.environ["PROGRAMDATA"])
    db = CaseDB(path, protocols)                              # starts as usual
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "addenda_number" not in names and "label_prints_slide_number" not in names
    assert "report_versions_number" in names
    assert db.conn.execute("SELECT COUNT(*) FROM addenda").fetchone()[0] == 3          # untouched
    notes = [n for n in board.notices(db.conn) if n["title"] == numbering.NOTICE_TITLE]
    assert len(notes) == 2 and all(n["must_read"] and n["audience_levels"] == "admin" for n in notes)
    assert any("broj dodatka" in n["body"] and "n=1 (2×)" in n["body"] for n in notes)
    logged = "".join(p.read_text(encoding="utf-8") for p in log.rglob("sinoptik.log"))
    assert "addenda_number" in logged and "Podaci nisu menjani" in logged
    db.conn.close()
    db = CaseDB(path, protocols)                              # the next start: no second notice
    assert len([n for n in board.notices(db.conn) if n["title"] == numbering.NOTICE_TITLE]) == 2
    db.conn.execute("DELETE FROM addenda WHERE id=2")         # corrected by hand ...
    db.conn.commit()
    assert numbering.ensure(db.conn)["addenda_number"] is True     # ... and the rule is made at the next start
    db.conn.close()


def test_ensure_is_idempotent_and_skips_missing_tables(tmp_path):
    conn = sqlite3.connect(tmp_path / "x.db")
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("CREATE TABLE addenda (id INTEGER PRIMARY KEY, case_id INTEGER, n INTEGER)")
    conn.commit()
    first = numbering.ensure(conn)
    assert first["addenda_number"] is True and first["label_prints_slide_number"] is None
    assert numbering.ensure(conn) == first                    # ten PCs starting together: same answer, no error
    conn.close()
