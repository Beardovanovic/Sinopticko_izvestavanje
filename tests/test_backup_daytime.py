"""Group 7 (v0.159.0): a backup made during work is safe for colleagues and is accepted; what a restore and the
night task say. Faults of the pre-pilot restore drill (R1-R9) and of the ten-PC stress test (F1-F3)."""
import importlib.util
import sqlite3
import sys
import threading
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sinoptik import backup as B  # noqa: E402
from sinoptik import serverdb, storage  # noqa: E402
from sinoptik.backup import BackupBusy, BackupError, BackupManager  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "machine_dir", lambda: tmp_path / "programdata")


def _db(tmp_path, protocols, n=3, key=None, name="s.db"):
    db = CaseDB(tmp_path / "baza" / name, protocols, key=key)
    p = protocols["anus"]
    for i in range(n):
        db.save(None, {"case_number": f"{i + 1}/26", "patient_id": f"P{i}"}, p, {}, "t")
    return db


def _wait(pred, timeout=30.0):
    end = time.monotonic() + timeout
    while not pred():
        if time.monotonic() > end:
            raise AssertionError("isteklo vreme")
        time.sleep(0.02)


def _fail(bm, kind="auto", message="x", at=None):
    bm._record(dict(at=(at or B._now()).isoformat(), file="", size=0, cases=0, ok=0, kind=kind, message=message))


def _good(bm, at):
    bm._record(dict(at=at.isoformat(), file="", size=0, cases=1, ok=1, kind="scheduled", message="ok"))


# ================================================================ R1 / F1: a copy made while colleagues save
def test_copy_made_while_a_colleague_saves_is_accepted(tmp_path, protocols):
    """The old check counted the cases BEFORE the copy and refused a copy that had more (6 of 6 failures with three
    writers). Now the copy is checked against itself and a case saved during the copy is simply in it."""
    db = _db(tmp_path, protocols, n=40)
    bm = BackupManager(db, tmp_path / "bak")
    bm.pages = 4                                        # many small steps: the colleague's saves fall in between
    saved, stop, copying = [], threading.Event(), threading.Event()

    def colleague():
        other = CaseDB(db.path, protocols)              # another PC on the same database
        p = protocols["anus"]
        copying.wait(10)
        for i in range(4):
            if stop.is_set():
                return
            saved.append(other.save(None, {"case_number": f"{100 + i}/26", "patient_id": f"Q{i}"}, p, {}, "t"))
            time.sleep(0.05)
    seen = []
    bm.on_progress = lambda text, done, total: (seen.append(text), copying.set())
    t = threading.Thread(target=colleague)
    t.start()
    try:
        rec = bm.run("manual")
    finally:
        stop.set()
        t.join()
    assert len(saved) == 4 and any("počinje iznova" in t for t in seen)   # the saves fell inside the copy
    assert rec["ok"] == 1 and rec["cases"] == 44 and db.count() == 44
    assert any("ok" == r[0] for r in db.conn.execute("SELECT message FROM backups WHERE ok=1"))
    with zipfile.ZipFile(rec["file"]) as z:
        z.extract("sinoptik.db", tmp_path / "x")
    ok, msg, n = B.verify_file(tmp_path / "x" / "sinoptik.db", None)
    assert ok and n == rec["cases"]


def test_verify_checks_every_encrypted_page(tmp_path, protocols, monkeypatch):
    key = storage.new_key()
    db = _db(tmp_path, protocols, key=key)
    rec = BackupManager(db, tmp_path / "bak").run("manual")
    with zipfile.ZipFile(rec["file"]) as z:
        z.extract("sinoptik.db", tmp_path / "x")
    raw = tmp_path / "x" / "sinoptik.db"
    assert storage.cipher_problems(storage.connect(raw, key, readonly=True)) == []
    called = []
    real = storage.cipher_problems
    monkeypatch.setattr(storage, "cipher_problems", lambda c: called.append(1) or ["stranica 3: HMAC"])
    ok, msg, _ = B.verify_file(raw, None, key)
    assert not ok and "cipher_integrity_check" in msg and called
    monkeypatch.setattr(storage, "cipher_problems", real)


# ================================================================ F2 / F3 / R9: small steps, no one step by day
def test_every_daytime_copy_is_stepped_and_only_the_night_one_is_one_step(tmp_path, protocols, monkeypatch):
    db = _db(tmp_path, protocols)
    bm = BackupManager(db, tmp_path / "bak")
    got = []
    real = storage.backup_into

    def spy(src, out, pages=None, **kw):
        got.append(pages)
        return real(src, out, pages, **kw)
    monkeypatch.setattr(storage, "backup_into", spy)
    for kind in ("manual", "pre-restore", "pre-import", "auto"):
        bm.run(kind)
        db.conn.execute("DELETE FROM backups")
        db.conn.commit()
    bm.run("scheduled")
    assert got == [B.STEP_PAGES] * 4 + [None] and B.STEP_PAGES <= 1024


def test_stepped_copy_pauses_between_steps(tmp_path):
    src = sqlite3.connect(tmp_path / "a.db")
    src.execute("CREATE TABLE t (x)")
    src.executemany("INSERT INTO t VALUES (randomblob(4000))", [()] * 100)
    src.commit()
    out = sqlite3.connect(tmp_path / "b.db")
    t0 = time.monotonic()
    steps = []
    storage.backup_into(src, out, pages=10, pause=0.03, progress=lambda d, t, r: steps.append(d))
    assert len(steps) >= 10 and time.monotonic() - t0 >= 0.03 * 9
    assert out.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 100


def test_a_copy_that_cannot_finish_gives_up_without_an_error(tmp_path, protocols, monkeypatch):
    """Colleagues kept saving: no one-step copy, a record "rad u toku", and no red line while the last good copy is
    younger than 24 h; red and a warning for the Administrator once it is older."""
    db = _db(tmp_path, protocols)
    bm = BackupManager(db, tmp_path / "bak")

    def busy(*a, **kw):
        raise storage.CopyGaveUp("Baza je bila stalno zauzeta.", restarts=40)
    monkeypatch.setattr(storage, "copy_database", busy)
    _good(bm, B._now() - timedelta(hours=3))
    with pytest.raises(BackupBusy, match="radi u bazi"):
        bm.run("manual")
    f = bm.last_failure()
    assert f["busy"] and f["kind"] == "manual"
    level, text = bm.status()
    assert level == "ok" and "Dnevna kopija nije napravljena" in text and "poslednja uspešna" in text
    assert bm.attention() is None
    db.conn.execute("UPDATE backups SET at=? WHERE ok=1", ((B._now() - timedelta(hours=30)).isoformat(),))
    db.conn.commit()
    level, text = bm.status()
    assert level == "alarm" and bm.attention() == text
    assert bm.warn_once() == text and bm.warn_once() is None          # one warning per problem
    assert not list((tmp_path / "bak").glob("*.zip*"))


def test_a_real_fault_is_red_at_once(tmp_path, protocols, monkeypatch):
    db = _db(tmp_path, protocols)
    bm = BackupManager(db, tmp_path / "bak")
    _good(bm, B._now() - timedelta(hours=2))
    _fail(bm, "auto", "kopiranje nije uspelo: disk pun")
    level, text = bm.status()
    assert level == "alarm" and "disk pun" in text and bm.attention()


def test_automatic_daytime_copy_is_tried_at_most_twice_a_day(tmp_path, protocols, monkeypatch):
    db = _db(tmp_path, protocols)
    bm = BackupManager(db, tmp_path / "bak")
    assert bm.auto_allowed()
    _fail(bm, "auto", f"{B.BUSY}: zauzeto")
    assert bm.auto_allowed()
    _fail(bm, "manual", f"{B.BUSY}: zauzeto")                        # the button does not count
    assert bm.auto_allowed()
    _fail(bm, "auto", f"{B.BUSY}: zauzeto")
    assert not bm.auto_allowed()
    with pytest.raises(BackupError, match="više ne pokušava"):
        bm.run("auto")
    _fail(bm, "auto", "x", at=B._now() - timedelta(days=1, hours=1))   # yesterday's tries do not count
    db.conn.execute("DELETE FROM backups WHERE at >= ?", (B._now().replace(hour=0, minute=0).isoformat(),))
    db.conn.commit()
    assert bm.auto_allowed()
    assert bm.run("manual")["ok"] == 1                                # the button always works


def test_closing_the_program_stops_a_running_copy_soon(tmp_path, protocols, monkeypatch):
    db = _db(tmp_path, protocols)
    bm = BackupManager(db, tmp_path / "bak")
    monkeypatch.setattr(B, "CLOSE_GIVE_UP_S", 0.3)
    started = threading.Event()

    def endless(src, dst, key=None, pages=None, deadline=None, **kw):
        started.set()
        while True:
            end = deadline() if deadline else None
            if end is not None and time.monotonic() > end:
                raise storage.CopyGaveUp("Kopiranje je prekinuto.", stopped=True)
            time.sleep(0.02)
    monkeypatch.setattr(storage, "copy_database", endless)
    assert bm.start_background("auto")
    started.wait(10)
    t0 = time.monotonic()
    with pytest.raises(BackupError, match="prekinuta"):
        bm.run("auto")                                     # what closing the window does
    assert time.monotonic() - t0 < 10 and not bm.busy
    assert bm.last_failure() is None                       # cut short by closing: not a failed try


# ================================================================ the window: retry, warning, the manual button
def _win(qapp, bm, admin=True):
    from PySide6.QtWidgets import QLabel, QMainWindow

    class W(QMainWindow):
        def __init__(self):
            super().__init__()
            self.backups, self.backup_label, self.updates = bm, QLabel(), 0
            self.user = type("U", (), {"can": staticmethod(lambda r: admin and r == "manage")})()

        def _update_backup_label(self):
            self.updates += 1
    return W()


def test_failed_start_of_day_copy_is_tried_once_more_then_the_admin_is_warned(tmp_path, protocols, qapp,
                                                                             monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui import backup_worker as W
    db = _db(tmp_path, protocols)
    bm = BackupManager(db, tmp_path / "bak")
    _good(bm, B._now() - timedelta(hours=30))

    def busy(*a, **kw):
        raise storage.CopyGaveUp("Baza je bila stalno zauzeta.", restarts=9)
    monkeypatch.setattr(storage, "copy_database", busy)
    timers, warned = [], []
    monkeypatch.setattr(W.QTimer, "singleShot", lambda ms, ctx, fn: timers.append((ms, fn)))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    win = _win(qapp, bm)
    assert W.run_auto(win)
    bm.wait(30)
    _wait(lambda: (qapp.processEvents(), win.updates)[1] >= 1)
    assert [ms for ms, _ in timers] == [W.RETRY_MS] and not warned
    assert "radi u bazi" in win.statusBar().currentMessage()
    timers[0][1]()                                          # an hour later
    bm.wait(30)
    _wait(lambda: (qapp.processEvents(), win.updates)[1] >= 2)
    assert len(timers) == 1 and len(warned) == 1 and "Dnevna kopija nije napravljena" in warned[0]
    assert not W.run_auto(win) and len(warned) == 1         # not again today, and the warning only once
    win.deleteLater()


def test_backup_now_runs_in_the_background_with_progress(tmp_path, protocols, qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui.auth_dialogs import BackupDialog
    db = _db(tmp_path, protocols)
    bm = BackupManager(db, tmp_path / "bak")
    user = type("U", (), {"can": staticmethod(lambda r: True), "username": "admin"})()
    said = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: said.append(a[2]) or QMessageBox.Ok)
    gate = threading.Event()
    real = storage.copy_database
    window_thread = threading.current_thread()
    copied_on = []

    def slow(*a, **kw):
        copied_on.append(threading.current_thread())
        gate.wait(10)
        return real(*a, **kw)
    monkeypatch.setattr(storage, "copy_database", slow)
    d = BackupDialog(bm, user)
    assert "diktati" in d.not_in.text() and "NISU u kopiji" in d.not_in.text()       # R4
    d.backup_now()
    assert bm.busy and not d.now.isEnabled() and not d.progress.isHidden()        # the window is not frozen
    gate.set()
    bm.wait(60)
    _wait(lambda: (qapp.processEvents(), said)[1])
    assert "napravljena i proverena (3" in said[0] and copied_on[0] is not window_thread
    assert d.now.isEnabled() and d.progress.isHidden() and d.table.rowCount() == 1
    said.clear()

    def busy(*a, **kw):
        raise storage.CopyGaveUp("Baza je bila stalno zauzeta.", restarts=9)
    monkeypatch.setattr(storage, "copy_database", busy)
    d.backup_now()
    bm.wait(30)
    _wait(lambda: (qapp.processEvents(), said)[1])
    assert "nije napravljena" in said[0] and "Ponovite" in said[0] and "jedan" not in said[0]
    d.deleteLater()


# ================================================================ R2: damaged copy is not "a wrong code"
def _damaged_copy(tmp_path, protocols, page: int):
    key = storage.new_key()
    db = _db(tmp_path, protocols, key=key, n=30)
    rec = BackupManager(db, tmp_path / "bak").run("manual")
    with zipfile.ZipFile(rec["file"]) as z:
        data = bytearray(z.read("sinoptik.db"))
    start = page * 4096 + 100
    data[start:start + 200] = bytes(200)
    bad = tmp_path / f"sinoptik_2026-12-24_0300_ostecena{page}.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("sinoptik.db", bytes(data))
    return key, Path(rec["file"]), bad


def test_damaged_backup_is_not_called_a_wrong_code(tmp_path, protocols):
    key, good, bad = _damaged_copy(tmp_path, protocols, page=0)        # the first page: the file does not open
    with pytest.raises(BackupError, match="oštećena") as e:
        serverdb.open_backup(bad, key)
    assert "kod za oporavak nije problem" in str(e.value)
    with pytest.raises(storage.StorageError, match="pogrešan ključ"):
        serverdb.open_backup(good, storage.new_key())                  # a wrong code is still told as such
    key2, _, bad2 = _damaged_copy(tmp_path / "b", protocols, page=2)    # a page inside: opens, check fails
    with pytest.raises(BackupError, match="oštećena"):
        serverdb.open_backup(bad2, key2)


def test_damaged_backup_does_not_ask_for_the_code_again(tmp_path, protocols, qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui import server_setup, storage_dialogs
    key, _, bad = _damaged_copy(tmp_path, protocols, page=0)
    asked, warned = [], []
    monkeypatch.setattr(storage_dialogs, "KeyEntryDialog", lambda *a, **k: asked.append(a) or None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    assert server_setup._open_with_code(None, bad, key) is None
    assert not asked and "oštećena" in warned[0]


def test_cipher_diagnosis_tells_wrong_from_damaged(tmp_path, protocols):
    key, good, bad = _damaged_copy(tmp_path, protocols, page=0)
    for name, zp in (("dobra", good), ("losa", bad)):
        with zipfile.ZipFile(zp) as z:
            z.extract("sinoptik.db", tmp_path / name)
    assert storage.cipher_diagnosis(tmp_path / "dobra" / "sinoptik.db", storage.new_key()) == "wrong"
    assert storage.cipher_diagnosis(tmp_path / "losa" / "sinoptik.db", key) == "damaged"


# ================================================================ R3: the night task that cannot open the database
def _main():
    spec = importlib.util.spec_from_file_location("brpis_main_test", ROOT / "main.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_night_without_key_file_is_red_everywhere_and_warns_the_admin(tmp_path, protocols, monkeypatch, qapp):
    db = _db(tmp_path, protocols)
    db.set_setting("backup_dir", str(tmp_path / "bak"))
    bm = BackupManager(db)
    _good(bm, B._now() - timedelta(hours=20))
    m = _main()
    cfg = storage.Config(db.path, encrypted=True, server=True, key_path=tmp_path / "nema" / "kljuc.bin")
    class App:
        def __init__(self, *a):
            pass

        def __getattr__(self, name):
            return lambda *a, **k: None
    monkeypatch.setattr(m, "QCoreApplication", App)
    monkeypatch.setattr(m, "_headless_update", lambda cfg, wait=True: None)
    monkeypatch.setattr(m.storage, "load_config", lambda d: cfg)
    logged = []
    monkeypatch.setattr(m, "_log", logged.append)
    assert m.scheduled_backup() == 2
    st = B.read_night_status(db.path)
    assert st and not st["ok"] and "kljuc.bin" in st["message"] and "P0" not in B.night_file(db.path).read_text("utf-8")
    level, text = bm.status()
    assert level == "alarm" and text.startswith("Noćna kopija nije uspela") and "kljuc.bin" in text
    # a workstation of the same database (not the server) sees it on its status line too
    assert BackupManager(CaseDB(db.path, protocols), active=False).status()[0] == "alarm"
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui import server_setup
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    admin = type("U", (), {"can": staticmethod(lambda r: True), "username": "admin"})()
    server_setup.on_admin_start(db, admin, bm)
    server_setup.on_admin_start(db, admin, bm)
    assert len(warned) == 1 and "kljuc.bin" in warned[0]
    # the next good copy ends it
    B.write_night_status(db.path, True, "ok")
    _good(bm, B._now())
    assert bm.status()[0] == "ok" and bm.attention() is None


# ================================================================ R5, R6, R7
def test_copy_carries_no_backup_lock(tmp_path, protocols):
    db = _db(tmp_path, protocols)
    rec = BackupManager(db, tmp_path / "bak").run("manual")
    with zipfile.ZipFile(rec["file"]) as z:
        z.extract("sinoptik.db", tmp_path / "x")
    c = sqlite3.connect(tmp_path / "x" / "sinoptik.db")
    assert c.execute("SELECT value FROM settings WHERE key='backup_lock'").fetchone() in (None, (None,))
    c.close()


def test_unreachable_backup_folder_is_a_message_and_a_record(tmp_path, protocols):
    db = _db(tmp_path, protocols)
    blocker = tmp_path / "datoteka"
    blocker.write_text("nije folder")
    bm = BackupManager(db, blocker / "kopije")
    with pytest.raises(BackupError, match="nije dostupan"):
        bm.run("manual")
    assert "nije dostupan" in bm.last_failure()["message"] and bm.status()[0] == "alarm"
    with pytest.raises(BackupError, match="nije dostupan"):
        BackupManager(db).set_folder(blocker / "kopije")


def test_restore_on_the_server_keeps_this_computers_folders(tmp_path, protocols):
    db = _db(tmp_path, protocols)
    db.set_setting("backup_dir", str(tmp_path / "stari"))
    db.set_setting(B.MIRROR_KEY, str(tmp_path / "stari_drugi"))
    bm = BackupManager(db)
    (tmp_path / "stari").mkdir()
    rec = bm.run("manual")
    db.set_setting("backup_dir", str(tmp_path / "novi"))
    db.set_setting(B.MIRROR_KEY, None)
    with zipfile.ZipFile(rec["file"]) as z:                 # a copy of an older version still carried the lock
        z.extract("sinoptik.db", tmp_path / "x")
    c = sqlite3.connect(tmp_path / "x" / "sinoptik.db")
    c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('backup_lock', 'STARI-PC:1|2999-01-01T00:00:00')")
    c.commit()
    c.close()
    old = tmp_path / "sinoptik_2026-12-01_0200.zip"
    with zipfile.ZipFile(old, "w") as z:
        z.write(tmp_path / "x" / "sinoptik.db", "sinoptik.db")
    bm.restore(old)
    assert db.setting("backup_dir") == str(tmp_path / "novi") and db.setting(B.MIRROR_KEY) is None
    assert db.setting("backup_lock") is None


def test_pilot_md_tells_what_is_not_backed_up_and_no_longer_contradicts_itself():
    text = (ROOT / "docs" / "PILOT.md").read_text(encoding="utf-8")
    assert "Šta NIJE u rezervnoj kopiji" in text and "diktat_modeli" in text and "modeli\\organi" in text
    limits = text[text.index("## 7. Ograničenja"):text.index("## 7a.")]
    assert "**šifrovan**" in limits and "Samo kod **nešifrovane** baze" in limits
