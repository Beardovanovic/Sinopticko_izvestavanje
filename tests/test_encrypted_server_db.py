"""v0.153.0, fix group 1 third A (code review of v0.152.1): the shared database on the server set-up – encrypted
(SQLCipher) and reached through a network path of the form \\\\SERVER\\Folder – works the way docs/PILOT.md says.

C1   read-only openings work through a network path (and with #, ?, % or š in a folder name)
C1b  the organ check reads a photo index published on a network path
C33  one definition of "database error" (storage.Errors …) catches the SQLCipher driver's errors too
C50  the Skener board works on an encrypted database
C58  fragment counting starts on an encrypted database; its errors go to the log once
C3   columns and starter lists added at every start survive two PCs starting at the same second
C20  a wrong or renamed database path never silently becomes a new empty database
C6   a failed move or encryption leaves no readable copy behind

On Linux a path that starts with exactly two slashes ("//home/…") is the same folder as "/home/…", so the program
builds the same shape of SQLite address for it as for \\\\SERVER\\Folder on Windows; that is how these tests reach
the network-path code without a network.
"""
import ast
import os
import sqlite3
import tempfile
import time
from datetime import datetime
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import fragments, nonconformance, organ_check, storage, supplies, tissue  # noqa: E402
from sinoptik import scanner_orders as SO  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def unc(p: Path) -> Path:
    """The same folder reached as a network path. Linux: two leading slashes (the shape of \\\\SERVER\\Folder that
    the program turns into the same SQLite address). Windows: the administrative share \\\\localhost\\C$\\… where
    the runner has it, otherwise the folder as it is (the address itself is checked by the test above)."""
    p = Path(p).resolve()
    if os.name != "nt":
        return Path("/" + str(p))
    drive = p.drive.rstrip(":")
    share = Path(f"\\\\localhost\\{drive}$\\") / p.relative_to(p.anchor)
    return share if len(drive) == 1 and share.exists() else p


def add_cases(db: CaseDB, n: int = 3) -> None:
    with db.conn:
        for i in range(n):
            db.conn.execute("INSERT INTO cases (case_number, protocol_id, protocol_version, answers, status, "
                            "report_text, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                            (f"{100 + i}/26", "x", "1", "{}", "draft", "", "2026-12-22T10:00:00",
                             "2026-12-22T10:00:00"))


@pytest.fixture(autouse=True)
def _own_temp(tmp_path, monkeypatch):
    """copy_database's temporary folders go under this test's folder (C6 checks they are gone)."""
    t = tmp_path / "_temp"
    t.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(t))
    monkeypatch.setattr(storage, "machine_dir", lambda: tmp_path / "programdata")
    return t


@pytest.fixture(params=["plain", "encrypted"])
def key(request):
    assert storage.cipher_available(), "sqlcipher3 nije dostupan"
    return storage.new_key() if request.param == "encrypted" else None


# ---------------------------------------------------------------- C1, C1b
def test_sqlite_address_of_a_network_path_a_drive_letter_and_odd_folder_names(monkeypatch):
    monkeypatch.setattr(storage, "_ON_WINDOWS", True)
    assert storage.sqlite_uri(r"\\SERVER\Sinoptik\sinoptik.db") == "file:////SERVER/Sinoptik/sinoptik.db?mode=ro"
    assert storage.sqlite_uri(r"S:\Sinoptik\sinoptik.db") == "file:S:/Sinoptik/sinoptik.db?mode=ro"
    assert storage.sqlite_uri(r"C:\Baza #1\a?b%c š.db") == "file:C:/Baza%20%231/a%3Fb%25c%20%C5%A1.db?mode=ro"
    monkeypatch.setattr(storage, "_ON_WINDOWS", False)
    assert storage.sqlite_uri("/home/x/sinoptik.db") == "file:/home/x/sinoptik.db?mode=ro"
    assert storage.sqlite_uri(r"\\SERVER\Sinoptik\sinoptik.db") == "file:////SERVER/Sinoptik/sinoptik.db?mode=ro"


def test_read_only_opening_and_check_through_a_network_path(tmp_path, key):
    db = CaseDB(tmp_path / "share" / "sinoptik.db", key=key)
    add_cases(db, 4)
    db.conn.close()
    path = unc(tmp_path / "share") / "sinoptik.db"
    storage.connect(path, key, readonly=True).close()       # a new PC checks its recovery code this way
    assert storage.verify(path, key) == 4


@pytest.mark.parametrize("folder", ["baza #1", "100% & 2", "Patologija š"])     # "?": address test above
def test_read_only_opening_of_a_folder_with_special_characters(tmp_path, folder):
    key = storage.new_key()
    target = tmp_path / folder / "sinoptik.db"
    db = CaseDB(target, key=key)
    add_cases(db, 2)
    db.conn.close()
    assert storage.verify(target, key) == 2
    assert storage.verify(unc(tmp_path / folder) / "sinoptik.db", key) == 2


def test_move_to_the_shared_folder_through_a_network_path(tmp_path, key):
    src = CaseDB(tmp_path / "local" / "sinoptik.db")
    add_cases(src, 3)
    src.conn.close()
    share = tmp_path / "share"
    share.mkdir()
    n = storage.move_database(tmp_path / "local" / "sinoptik.db", None, unc(share) / "sinoptik.db", key)
    assert n == 3
    assert sorted(p.name for p in share.iterdir()) == ["sinoptik.db"]
    assert storage.verify(share / "sinoptik.db", key) == 3


def test_organ_check_reads_a_photo_index_published_on_a_network_path(tmp_path):
    idx = tmp_path / "indeksi" / "fotografije.db"
    idx.parent.mkdir()
    c = sqlite3.connect(idx)
    c.execute("CREATE TABLE photo_file (rel TEXT, size INTEGER, mtime REAL, keys TEXT, guess TEXT, state TEXT)")
    c.execute("INSERT INTO photo_file VALUES ('a.jpg', 10, 1.0, '100/26', NULL, 'ok')")
    c.commit()
    c.close()
    rows = organ_check._photo_rows(unc(tmp_path / "indeksi") / "fotografije.db")
    assert [r[0] for r in rows] == ["a.jpg"]


# ---------------------------------------------------------------- C33
def _sqlcipher_error_classes():
    import sqlcipher3.dbapi2 as cipher
    return cipher


def test_one_definition_of_database_error_covers_both_drivers():
    cipher = _sqlcipher_error_classes()
    assert not issubclass(cipher.Error, sqlite3.Error)       # why `except sqlite3.Error` was not enough
    for err, group in ((cipher.Error, storage.Errors), (cipher.OperationalError, storage.OperationalErrors),
                       (cipher.IntegrityError, storage.IntegrityErrors), (sqlite3.Error, storage.Errors),
                       (sqlite3.IntegrityError, storage.IntegrityErrors)):
        try:
            raise err("x")
        except group:
            pass


def test_a_unique_number_clash_on_the_encrypted_database_is_caught(tmp_path):
    db = CaseDB(tmp_path / "s.db", key=storage.new_key())
    db.conn.execute("CREATE TABLE t (n INTEGER UNIQUE)")
    db.conn.execute("INSERT INTO t VALUES (1)")
    with pytest.raises(storage.IntegrityErrors):
        db.conn.execute("INSERT INTO t VALUES (1)")


# storage.py defines the tuples; localindex.py works only on this PC's own index files with the plain sqlite3
# driver (never the encrypted database), so sqlite3's own errors are the right ones there.
LOCAL_FILES = {"storage.py", "localindex.py"}


def test_no_handler_outside_storage_names_sqlite3_errors():
    """C33: every `except` names storage.Errors / OperationalErrors / IntegrityErrors, so that it also catches the
    SQLCipher driver's errors on the encrypted database."""
    bad = []
    for path in sorted((ROOT / "sinoptik").rglob("*.py")):
        if path.name in LOCAL_FILES:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and node.type is not None:
                for n in ast.walk(node.type):
                    if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "sqlite3":
                        bad.append(f"{path.relative_to(ROOT)}:{node.lineno} sqlite3.{n.attr}")
    assert bad == []


# ---------------------------------------------------------------- C50
def test_skener_board_on_an_encrypted_database(tmp_path):
    key = storage.new_key()
    db = CaseDB(tmp_path / "s.db", key=key)
    assert type(db.conn.raw).__module__.startswith("sqlcipher3")      # RCN1: behind the program's stand-in
    with db.conn:
        db.conn.execute("INSERT INTO scanner_orders (folder, created_at, reason, readings) VALUES (?,?,?,?)",
                        ("slide-1", "2026-12-22T10:00:00Z", SO.UNREADABLE, '{"a": "100/26"}'))
    rows = SO.open_orders(db.conn)
    assert [(r["folder"], r["readings"]) for r in rows] == [("slide-1", {"a": "100/26"})]
    assert SO.get(db.conn, "slide-1")["reason"] == SO.UNREADABLE
    assert SO.finished(db.conn) == []
    assert SO.counts(db.conn)
    assert db.conn.row_factory is not None                   # the connection's own row factory is left alone
    assert db.conn.execute("SELECT 1 AS one").fetchone()["one"] == 1


def test_skener_cancel_on_a_locked_encrypted_database_returns_false(tmp_path):
    key = storage.new_key()
    db = CaseDB(tmp_path / "s.db", key=key)
    with db.conn:
        db.conn.execute("INSERT INTO scanner_orders (folder, created_at, reason) VALUES ('slide-1', ?, ?)",
                        ("2026-12-22T10:00:00Z", SO.UNREADABLE))
    other = storage.connect(tmp_path / "s.db", key)
    other.execute("PRAGMA busy_timeout = 100")
    db.conn.execute("PRAGMA busy_timeout = 100")
    other.execute("BEGIN EXCLUSIVE")
    try:
        assert SO.cancel(db.conn, "slide-1") is False         # "the database is away": no exception
        SO._bump(db.conn)
    finally:
        other.rollback()
        other.close()
    assert SO.cancel(db.conn, "slide-1") is True


def test_scanner_board_rows_on_a_connection_without_a_row_factory(tmp_path):
    conn = sqlite3.connect(tmp_path / "p.db")
    SO.ensure(conn)
    conn.execute("INSERT INTO scanner_orders (folder, created_at, reason) VALUES ('s', '2026-12-22T10:00:00Z', 'x')")
    conn.commit()
    assert SO.open_orders(conn)[0]["folder"] == "s"
    assert conn.row_factory is None


# ---------------------------------------------------------------- C58
def _local_index(path: Path) -> sqlite3.Connection:
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE IF NOT EXISTS slide_index (folder TEXT PRIMARY KEY, state TEXT, scanned TEXT, "
              "mtime REAL)")
    c.execute("INSERT OR IGNORE INTO slide_index VALUES ('slide-1', 'ok', ?, ?)",
              (datetime.now().date().isoformat(), time.time()))
    c.commit()
    return c


def test_fragment_counting_starts_on_an_encrypted_database(tmp_path, key, monkeypatch):
    db = CaseDB(tmp_path / "s.db", key=key)
    assert db.conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'slide_fragments'").fetchone()
    (tmp_path / "root").mkdir()
    counted = []
    monkeypatch.setattr(tissue, "slide_areas", lambda p: (counted.append(str(p)) or ([1.5, 0.7], 8.0)))
    n = fragments.step(db.conn, [(None, str(tmp_path / "root"))], by="test",
                       connect_local=lambda name: _local_index(tmp_path / "idx.db"))
    assert n == 1 and len(counted) == 1
    assert fragments.counts(db.conn) == {"counted": 1, "failed": 0}
    assert fragments.results(db.conn, ["slide-1"])["slide-1"]["areas"] == [1.5, 0.7]


def test_fragment_counting_on_an_encrypted_database_made_before_the_table(tmp_path, monkeypatch):
    """A database whose slide_fragments table is missing (made before v0.153.0) is not a dead end any more."""
    key = storage.new_key()
    db = CaseDB(tmp_path / "s.db", key=key)
    db.conn.execute("DROP TABLE slide_fragments")
    db.conn.commit()
    (tmp_path / "root").mkdir()
    monkeypatch.setattr(tissue, "slide_areas", lambda p: ([2.0], 8.0))
    assert fragments.counts(db.conn) == {"counted": 0, "failed": 0}
    assert fragments.step(db.conn, [(None, str(tmp_path / "root"))],
                          connect_local=lambda name: _local_index(tmp_path / "idx.db")) == 1


def test_fragment_counter_logs_an_error_once_and_its_recovery(tmp_path, monkeypatch):
    lines = []
    calls = {"n": 0}

    def flaky(shared, targets, by=None, stop=None):
        calls["n"] += 1
        if calls["n"] <= 3:
            raise storage.StorageError("no such table: slide_fragments")
        return 0

    monkeypatch.setattr(fragments, "step", flaky)
    monkeypatch.setattr(fragments, "IDLE_SECONDS", 0.01)
    monkeypatch.setattr(fragments, "PAUSE_SECONDS", 0.01)
    c = fragments.Counter(lambda: sqlite3.connect(":memory:"), "PC", log=lines.append)
    c.tick([(None, str(tmp_path))])
    deadline = time.time() + 10
    while calls["n"] < 5 and time.time() < deadline:
        time.sleep(0.02)
    c.stop()
    assert lines[0] == "Broj fragmenata: brojanje ne radi – StorageError: no such table: slide_fragments"
    assert lines[1] == "Broj fragmenata: brojanje ponovo radi."
    assert len(lines) == 2


# ---------------------------------------------------------------- C3
class _Stale:
    """A connection that still sees the table as it was before another PC added the column."""

    def __init__(self, conn, missing: str):
        self.conn, self.missing, self.first = conn, missing, True

    def execute(self, sql, *a):
        cur = self.conn.execute(sql, *a)
        if sql.startswith("PRAGMA table_info") and self.first:
            self.first = False
            return [r for r in cur.fetchall() if r[1] != self.missing]
        return cur


def test_a_column_another_pc_added_at_the_same_second_is_not_an_error(tmp_path, key):
    path = tmp_path / "s.db"
    a = storage.connect(path, key)
    a.execute("CREATE TABLE t (id INTEGER)")
    a.commit()
    b = storage.connect(path, key)
    assert storage.add_column(a, "t", "x", "TEXT") is True
    assert storage.add_column(_Stale(b, "x"), "t", "x", "TEXT") is False      # "duplicate column name"
    with pytest.raises(storage.Errors):
        storage.add_column(b, "nema_tabele_t", "x", "TEXT")


def test_two_pcs_starting_together_on_one_database(tmp_path, key):
    path = tmp_path / "s.db"
    CaseDB(path, key=key).conn.close()
    a, b = storage.connect(path, key), storage.connect(path, key)
    for conn in (a, b, a):
        supplies.create(conn)
        nonconformance.create(conn)
    assert a.execute("SELECT COUNT(*) FROM lab_supply_categories").fetchone()[0] == len(supplies.starter())
    assert a.execute("SELECT COUNT(*) FROM nc_kinds").fetchone()[0] == len(nonconformance.SEED_KINDS)


def test_a_starter_list_is_seeded_once_even_when_both_pcs_saw_it_empty(tmp_path):
    path = tmp_path / "s.db"
    a, b = storage.connect(path), storage.connect(path)
    a.execute("CREATE TABLE kinds (name TEXT)")
    a.commit()
    seed = lambda c: c.execute("INSERT INTO kinds VALUES ('x')")            # noqa: E731
    # both looked before either wrote: only the check under the write lock decides
    assert storage.seed_once(a, "SELECT 1 FROM kinds LIMIT 1", seed) is True
    assert storage.seed_once(b, "SELECT 1 FROM kinds LIMIT 1", seed) is False
    assert a.execute("SELECT COUNT(*) FROM kinds").fetchone()[0] == 1


# ---------------------------------------------------------------- C20
@pytest.mark.parametrize("empty_file", [False, True])
def test_a_wrong_database_path_is_never_a_new_empty_database(tmp_path, empty_file):
    path = tmp_path / "share" / "sinoptik.db"
    if empty_file:
        path.parent.mkdir()
        path.write_bytes(b"")
    with pytest.raises(storage.MissingDatabase) as e:
        CaseDB(path, create=False)
    assert "nije pronađena" in str(e.value) and "ključ" not in str(e.value).lower()
    assert isinstance(e.value, storage.StorageError)
    assert not path.exists() or path.stat().st_size == 0
    assert not (tmp_path / "share").exists() or empty_file


def test_an_existing_database_opens_with_create_false(tmp_path):
    path = tmp_path / "sinoptik.db"
    add_cases(CaseDB(path), 2)
    assert CaseDB(path, create=False).count() == 2


# ---------------------------------------------------------------- C6
def _leftovers(*folders: Path) -> list[str]:
    return sorted(p.name for f in folders for p in f.iterdir())


def test_encrypting_a_copy_leaves_no_readable_snapshot(tmp_path, _own_temp):
    db = CaseDB(tmp_path / "local" / "sinoptik.db")
    add_cases(db, 2)
    out = tmp_path / "share"
    out.mkdir()
    key = storage.new_key()
    storage.copy_database(db.conn, out / "x.db", key)
    assert _leftovers(out, _own_temp) == ["x.db"]
    assert not storage.is_plain_sqlite(out / "x.db")
    assert storage.verify(out / "x.db", key) == 2


def test_a_failed_encryption_leaves_nothing_behind(tmp_path, _own_temp, monkeypatch):
    db = CaseDB(tmp_path / "local" / "sinoptik.db")
    add_cases(db, 2)
    out = tmp_path / "share"
    out.mkdir()

    class Broken:
        def connect(self, *a, **k):
            raise storage.StorageError("disk is full")

    monkeypatch.setattr(storage, "_cipher", Broken())
    with pytest.raises(storage.StorageError):
        storage.copy_database(db.conn, out / "x.db", storage.new_key())
    assert _leftovers(out, _own_temp) == []


def test_a_failed_move_leaves_no_copy_beside_the_destination(tmp_path, monkeypatch):
    db = CaseDB(tmp_path / "local" / "sinoptik.db")
    add_cases(db, 3)
    db.conn.close()
    share = tmp_path / "share"
    share.mkdir()
    monkeypatch.setattr(storage, "verify", lambda path, key: 1)           # the copy does not match
    with pytest.raises(storage.StorageError, match="ne odgovara"):
        storage.move_database(tmp_path / "local" / "sinoptik.db", None, share / "sinoptik.db", None)
    assert _leftovers(share) == []
    assert (tmp_path / "local" / "sinoptik.db").exists()                  # the original is untouched


def test_old_leftovers_are_removed_at_start_and_fresh_ones_stay(tmp_path, _own_temp):
    path = tmp_path / "share" / "sinoptik.db"
    add_cases(CaseDB(path), 1)
    old = time.time() - 2 * 86400
    for name in ("sinoptik.db.tmp", "sinoptik.db.plain.tmp", "drugo.db.tmp"):
        f = path.parent / name
        f.write_bytes(b"SQLite format 3\x00")
        os.utime(f, (old, old))
    fresh = path.parent / "sinoptik_sifrovana.db.tmp"
    fresh.write_bytes(b"x")
    stale_dir = _own_temp / (storage.TMP_PREFIX + "abc")
    stale_dir.mkdir()
    (stale_dir / "snimak.db").write_bytes(b"x")
    os.utime(stale_dir, (old, old))
    CaseDB(path, create=False).conn.close()
    assert _leftovers(path.parent) == ["sinoptik.db", "sinoptik_sifrovana.db.tmp"]
    assert not stale_dir.exists()


def test_sweep_never_touches_the_database_or_other_files(tmp_path):
    folder = tmp_path / "share"
    folder.mkdir()
    old = time.time() - 3 * 86400
    names = ["sinoptik.db", "sinoptik_premestena_2026-12-01_1000.db", "sinoptik.db-journal", "beleska.txt"]
    for n in names:
        (folder / n).write_bytes(b"x")
        os.utime(folder / n, (old, old))
    assert storage.sweep_leftovers(folder, now=time.time()) == []
    assert _leftovers(folder) == sorted(names)


# ---------------------------------------------------------------- C53 (integration): the failed slides are listed
def test_indexing_window_lists_the_slides_whose_label_failed(tmp_path):
    from PySide6.QtWidgets import QApplication, QPlainTextEdit
    QApplication.instance() or QApplication([])
    from sinoptik import slides as S
    from sinoptik.ui.indexing import FAILED_LINK, IndexingDialog
    db = CaseDB(tmp_path / "server" / "sinoptik.db")
    idx = S.SlideIndex(sqlite3.connect(str(tmp_path / "preparati.db")), shared=db.conn)
    with idx.conn:
        idx.conn.execute("INSERT INTO slide_index (folder, state, reason, source, updated_at) "
                         "VALUES (?, 'failed', ?, 'none', '2026-12-22T10:00:00')",
                         ("slide-2026-12-02T10-00-00-R1-S2", "nalepnica ne može da se pročita: fajl je oštećen"))
    dlg = IndexingDialog(None, None, idx, lambda: None, db=db, tab=1)
    dlg._slides_done({"keys": {"slide-2026-12-02T10-00-00-R1-S2"}, "seconds": 0.1, "todo": 0, "complete": True,
                      "missing": 0})
    assert f"href='{FAILED_LINK}'" in dlg.s_info.text()
    shown = dlg.show_failed_slides()
    text = shown.findChild(QPlainTextEdit).toPlainText()
    assert "slide-2026-12-02T10-00-00-R1-S2\tnalepnica ne može da se pročita: fajl je oštećen" in text
    shown.close()
    dlg.done(0)
