"""v0.155 (code review group 3, third A): a published version is trusted only when the Administrator recorded its
check sum in the shared database at publishing (C29); the install lock of a long first installation (C30); the
program folder of the nightly tasks (ST1) and the sync-folder name test (C31) in netcheck. Simulated folders and a
plain SQLite database only."""
import os
import sqlite3
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import netcheck, storage, update  # noqa: E402
from sinoptik.update import UpdateError  # noqa: E402


def make_tree(d: Path, version: str, schema: int = 13) -> Path:
    (d / "sinoptik").mkdir(parents=True, exist_ok=True)
    (d / "sinoptik" / "__init__.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
    (d / "sinoptik" / "db.py").write_text(f"X = 1\nSCHEMA_VERSION = {schema}\n", encoding="utf-8")
    (d / "main.py").write_text("print('BRPIS')\n", encoding="utf-8")
    (d / "protocols").mkdir(exist_ok=True)
    (d / "protocols" / "p.json").write_text("{}", encoding="utf-8")
    (d / "python").mkdir(exist_ok=True)
    (d / "python" / "pythonw.exe").write_bytes(b"MZ-w")
    (d / "python" / "python.exe").write_bytes(b"MZ-c")
    (d / "Sinoptik.bat").write_text("@echo off\n", encoding="utf-8")
    return d


def make_zip(tmp: Path, version: str, schema: int = 13, extra: bytes = b"") -> Path:
    build = make_tree(tmp / f"build-{version}-{len(extra)}" / "BRPIS", version, schema)
    if extra:
        (build / "sinoptik" / "x.py").write_bytes(extra)
    out = tmp / f"Sinoptik-{version}-portable-win64.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(build.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(build.parent).as_posix())
    return out


@pytest.fixture(autouse=True)
def _no_ini(monkeypatch):
    monkeypatch.setattr(storage, "ini_value", lambda section, key: None)


@pytest.fixture
def pc(tmp_path):
    """A PC with base 0.54.0 and the share with a real (plain) case database next to the update folder."""
    root = make_tree(tmp_path / "BRPIS", "0.54.0")
    share = tmp_path / "server" / "Sinoptik"
    share.mkdir(parents=True)
    db = share / "sinoptik.db"
    conn = storage.connect(db)
    conn.execute("CREATE TABLE cases (id INTEGER PRIMARY KEY)")
    conn.commit()
    cfg = storage.Config(db, server=False, source=tmp_path / "sinoptik.ini")
    yield {"root": root, "folder": share / update.DEFAULT_FOLDER, "cfg": cfg, "tmp": tmp_path, "conn": conn,
           "db": db}
    conn.close()


def recorder(pc, by="Admin (admin)"):
    return lambda r, back: update.record_release_at(pc["db"], None, r, back=back, by=by, host="PC1")


def _quiet(_line):
    pass


# ---------------------------------------------------------------- C29: the record in the database
def test_publishing_records_the_check_sum_before_the_manifest(pc):
    m = update.publish(make_zip(pc["tmp"], "0.55.0", 13), pc["folder"], by="Admin", record=recorder(pc))
    rows = pc["conn"].execute("SELECT sha256, version, file, size, back, by_user, host FROM update_releases").fetchall()
    assert [tuple(r) for r in rows] == [(m.sha256, "0.55.0", m.file, m.size, 0, "Admin (admin)", "PC1")]
    assert update.recorded(pc["conn"], m.sha256, "0.55.0")
    assert not update.recorded(pc["conn"], m.sha256, "0.56.0")          # same zip named as another version
    assert update.release_problem(pc["conn"], m) is None


def test_a_record_that_cannot_be_written_publishes_nothing(pc):
    def broken(r, back):
        raise sqlite3.OperationalError("database is locked")

    with pytest.raises(UpdateError, match="nije zabeležena"):
        update.publish(make_zip(pc["tmp"], "0.55.0", 13), pc["folder"], record=broken)
    assert update.read_manifest(pc["folder"]) is None


def test_no_table_yet_means_nothing_is_trusted(pc):
    m = update.publish(make_zip(pc["tmp"], "0.55.0", 13), pc["folder"])        # an older BRPIS: no record
    assert not update.recorded(pc["conn"], m.sha256, m.version)
    assert "nije zabeležena" in update.release_problem(pc["conn"], m)
    assert "nije zabeležena" in update.default_verifier(pc["cfg"])(m)


def test_a_replaced_zip_and_manifest_are_not_trusted(pc):
    m = update.publish(make_zip(pc["tmp"], "0.55.0", 13), pc["folder"], record=recorder(pc))
    # someone with write access to the share puts another zip and a matching objava.json there
    evil = make_zip(pc["tmp"] / "x", "0.56.0", 13, extra=b"import os\n")
    bad = update.publish(evil, pc["folder"])
    assert bad.sha256 != m.sha256
    assert update.release_problem(pc["conn"], bad) is not None
    lines = []
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=lines.append)
    assert res.target is None and res.error is None and not update.installed(pc["root"], "0.56.0")
    assert any("nije zabeležena" in t for t in lines)


def test_the_starter_installs_a_recorded_version(pc):
    update.publish(make_zip(pc["tmp"], "0.55.0", 13), pc["folder"], record=recorder(pc))
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    assert res.target == pc["root"] / "verzije" / "0.55.0" and res.error is None


def test_an_untrusted_manifest_leaves_the_version_in_use(pc):
    update.publish(make_zip(pc["tmp"], "0.55.0", 13), pc["folder"], record=recorder(pc))
    assert update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet).version == "0.55.0"
    update.publish(make_zip(pc["tmp"] / "y", "0.56.0", 13), pc["folder"])          # not recorded
    res = update.prepare(pc["cfg"], "0.55.0", pc["root"] / "verzije" / "0.55.0", log=_quiet)
    assert res.version == "0.55.0" and res.target is None and update.read_pointer(pc["root"]) == "0.55.0"


def test_a_database_that_cannot_be_read_installs_nothing(pc, tmp_path):
    m = update.publish(make_zip(pc["tmp"], "0.55.0", 13), pc["folder"], record=recorder(pc))
    missing = storage.Config(tmp_path / "nema" / "sinoptik.db", server=False)
    assert "ne može da se proveri" in update.default_verifier(missing)(m)
    assert "ne može da se proveri" in update.default_verifier(None)(m)
    enc = storage.Config(pc["db"], encrypted=True, server=False, key_path=tmp_path / "nema.key")
    assert "ne može da se proveri" in update.default_verifier(enc)(m)


def test_going_back_needs_the_earlier_record_and_records_the_step_back(pc):
    known = lambda r: update.recorded(pc["conn"], r.sha256, r.version)          # noqa: E731
    update.publish(make_zip(pc["tmp"], "0.55.0", 13), pc["folder"])           # published by an older BRPIS
    update.publish(make_zip(pc["tmp"] / "b", "0.56.0", 13), pc["folder"], record=recorder(pc))
    with pytest.raises(UpdateError, match="nije zabeležena u bazi kao objava"):
        update.go_back(pc["folder"], record=recorder(pc), known=known)
    assert update.read_manifest(pc["folder"]).version == "0.56.0"

    update.publish(make_zip(pc["tmp"] / "c", "0.57.0", 13), pc["folder"], record=recorder(pc))
    back = update.go_back(pc["folder"], by="Admin", record=recorder(pc), known=known)
    assert back.back and back.version == "0.56.0"
    assert update.release_problem(pc["conn"], back) is None
    last = pc["conn"].execute("SELECT version, back FROM update_releases ORDER BY id DESC LIMIT 1").fetchone()
    assert tuple(last) == ("0.56.0", 1)


def test_a_step_back_must_be_the_newest_record(pc):
    update.publish(make_zip(pc["tmp"], "0.55.0", 13), pc["folder"], record=recorder(pc))
    m55 = update.read_manifest(pc["folder"])
    update.publish(make_zip(pc["tmp"] / "b", "0.56.0", 13), pc["folder"], record=recorder(pc))
    # a changed objava.json that turns the recorded 0.55.0 into a step back, without the Administrator
    fake = update.Manifest(m55.version, m55.schema, m55.file, m55.sha256, m55.size, forced=True, back=True)
    assert "nije poslednja objava" in update.release_problem(pc["conn"], fake)
    assert update.check(None, "0.56.0", 13, m=fake,
                        verify=lambda m: update.release_problem(pc["conn"], m)) is None


def test_the_running_program_gets_no_notice_for_an_untrusted_version(pc):
    m = update.publish(make_zip(pc["tmp"], "0.55.0", 13), pc["folder"])
    verify = lambda x: update.release_problem(pc["conn"], x)                     # noqa: E731
    assert update.check(pc["folder"], "0.54.0", 13, verify=verify) is None
    update.record_release(pc["conn"], m.release(), by="Admin")
    n = update.check(pc["folder"], "0.54.0", 13, verify=verify)
    assert n is not None and n.version == "0.55.0"


def test_install_ahead_skips_an_untrusted_version(pc):
    update.publish(make_zip(pc["tmp"], "0.55.0", 13), pc["folder"])
    lines = []
    assert update.install_ahead(pc["folder"], "0.54.0", 13, code=pc["root"], log=lines.append,
                                verify=lambda m: "nije zabeležena") is None
    assert not update.installed(pc["root"], "0.55.0") and "nije zabeležena" in lines[0]
    assert update.install_ahead(pc["folder"], "0.54.0", 13, code=pc["root"], log=_quiet,
                                verify=lambda m: None) == pc["root"] / "verzije" / "0.55.0"


def test_record_release_ends_a_pending_transaction_first(pc):
    conn = pc["conn"]
    conn.execute("INSERT INTO cases (id) VALUES (1)")                          # someone's pending write
    update.record_release(conn, update.Release("0.55.0", 13, "a.zip", "AB" * 32, 10), by="Admin")
    assert not conn.in_transaction
    assert conn.execute("SELECT sha256 FROM update_releases").fetchone()[0] == "ab" * 32


# ---------------------------------------------------------------- ST1: a protected program folder
def test_a_protected_program_folder_runs_the_version_in_use_without_an_error(pc, monkeypatch):
    update.publish(make_zip(pc["tmp"], "0.55.0", 13), pc["folder"], record=recorder(pc))
    monkeypatch.setattr(update, "can_write", lambda root: False)
    lines = []
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=lines.append)
    assert res.target is None and res.error is None and res.version == "0.54.0"
    assert any("noćni zadatak ili Administrator" in t for t in lines)
    assert update.install_ahead(pc["folder"], "0.54.0", 13, code=pc["root"], log=_quiet,
                                verify=lambda m: None) is None


def test_switch_writes_nothing_when_the_pointer_already_names_the_version(tmp_path, monkeypatch):
    root = make_tree(tmp_path / "BRPIS", "0.54.0")
    update.switch(root, "0.55.0", "0.54.0")
    assert update.read_pointer(root) == "0.55.0"

    def refuse(*a, **kw):
        raise PermissionError("zaštićen folder")

    monkeypatch.setattr(update, "write_pointer", refuse)
    update.switch(root, "0.55.0", "0.54.0")                                    # protected folder: no write needed
    with pytest.raises(PermissionError):
        update.switch(root, "0.56.0", "0.55.0")


def test_can_write(tmp_path, monkeypatch):
    root = make_tree(tmp_path / "BRPIS", "0.54.0")
    assert update.can_write(root)
    real = Path.mkdir

    def denied(self, *a, **kw):
        if self.name == update.VERSIONS_DIR:
            raise PermissionError("Pristup je odbijen")
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "mkdir", denied)
    assert not update.can_write(tmp_path / "drugi")


# ---------------------------------------------------------------- C30: the install lock
def test_a_live_installer_keeps_its_lock_past_fifteen_minutes(tmp_path):
    root = tmp_path / "BRPIS"
    vd = update.versions_dir(root)
    vd.mkdir(parents=True)
    lock = vd / update.LOCK
    live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        lock.write_text(f"{live.pid} 2026-12-23 02:00:00 {update._this_pc()}", encoding="utf-8")
        old = time.time() - update.LOCK_STALE_S - 60                         # a long first installation
        os.utime(lock, (old, old))
        assert update.lock_active(root)
        older = time.time() - update.LOCK_ALIVE_MAX_S - 60                   # a reused process number
        os.utime(lock, (older, older))
        assert not update.lock_active(root)
    finally:
        live.kill()
        live.wait()


def test_the_installer_refreshes_its_lock(tmp_path):
    root = tmp_path / "BRPIS"
    with update.InstallLock(root) as lock:
        old = time.time() - update.LOCK_STALE_S + 30
        os.utime(lock.path, (old, old))
        lock.touch()                                                       # too soon after taking it: no write
        assert lock.path.stat().st_mtime == pytest.approx(old, abs=1)
        lock.touch(now=time.time() + update.LOCK_TOUCH_S + 1)
        assert time.time() - lock.path.stat().st_mtime < 5
    assert not lock.path.exists()


def test_install_refreshes_the_lock_while_it_copies(pc, monkeypatch):
    update.publish(make_zip(pc["tmp"], "0.55.0", 13), pc["folder"], record=recorder(pc))
    touched = []
    real = update.InstallLock.touch
    monkeypatch.setattr(update.InstallLock, "touch", lambda self, now=None: (touched.append(1), real(self, now)))
    update.install(update.read_manifest(pc["folder"]), pc["folder"], pc["root"])
    assert touched


# ---------------------------------------------------------------- C31: sync folders by whole path components
@pytest.mark.parametrize("path, marker", [
    (r"C:\Users\pat\OneDrive - IOV\Sinoptik", "onedrive"),
    (r"C:\Users\pat\OneDrive\Sinoptik", "onedrive"),
    (r"D:\Dropbox (Lična)\baza", "dropbox"),
    (r"G:\Google Drive\baza", "google drive"),
    (r"C:\Users\pat\iCloudDrive\baza", "iclouddrive"),
    (r"C:\MEGA\baza", "mega"),
    (r"\\boxsrv\Box Sync\baza", "box sync"),
    (r"\\OMEGA\Sinoptik", None),
    (r"\\server\Megaline\baza", None),
    (r"\\server\boxsync2\baza", None),
    (r"D:\Sinoptik", None),
    ("/home/pat/Dropbox/baza", "dropbox"),
])
def test_sync_folders_are_found_by_whole_name(path, marker):
    assert netcheck.sync_marker(path) == marker


def test_a_server_named_omega_is_not_a_sync_folder():
    r = netcheck.Report(Path(r"\\OMEGA\Sinoptik"), "PC1")
    netcheck._path_checks(r)
    assert r.checks[0].state == netcheck.OK


# ---------------------------------------------------------------- ST1: who may change the program folder
ADMINS, SYSTEM, USERS, AUTH = "S-1-5-32-544", "S-1-5-18", "S-1-5-32-545", "S-1-5-11"
PERSON = "S-1-5-21-111-222-333-1105"
READ_EXEC = 0x1200A9
MODIFY = 0x1301BF
FULL = 0x1F01FF


def acl(*entries):
    return [(t, f, m, s) for t, f, m, s in entries]


PROGRAM_FILES = acl((0, 0, FULL, SYSTEM), (0, 0, FULL, ADMINS), (0, 0, READ_EXEC, USERS),
                    (0, 0x0B, netcheck.GENERIC_ALL, "S-1-3-0"))        # CREATOR OWNER, inherit only
NEW_FOLDER_ON_C = acl((0, 0, FULL, SYSTEM), (0, 0, FULL, ADMINS), (0, 0, READ_EXEC, USERS), (0, 0, MODIFY, AUTH))


def test_judge_program_files_is_safe():
    assert netcheck.judge(ADMINS, PROGRAM_FILES) == ([], [])


def test_judge_a_new_folder_on_c_lets_every_user_change_it():
    assert netcheck.judge(ADMINS, NEW_FOLDER_ON_C) == ([AUTH], [])


def test_judge_inherit_only_and_deny_entries():
    only_children = acl((0, 0x0B, MODIFY, USERS))
    assert netcheck.judge(ADMINS, only_children) == ([], [])
    denied = acl((1, 0, 0x2 | 0x4 | 0x40 | 0x10000 | 0x40000 | 0x80000, "S-1-1-0"), (0, 0, MODIFY, AUTH))
    assert netcheck.judge(ADMINS, denied) == ([], [])
    denied_other = acl((1, 0, MODIFY, PERSON), (0, 0, MODIFY, AUTH))       # a deny for one account only
    assert netcheck.judge(ADMINS, denied_other) == ([AUTH], [])


def test_judge_no_list_owner_and_named_accounts():
    assert netcheck.judge(ADMINS, None) == (["S-1-1-0"], [])               # NULL DACL: everyone may do everything
    assert netcheck.judge(PERSON, PROGRAM_FILES) == ([], [PERSON])          # the owner may change the permissions
    assert netcheck.judge(ADMINS, acl((0, 0, MODIFY, PERSON))) == ([], [PERSON])
    assert netcheck.judge(ADMINS, acl((0, 0, MODIFY, "S-1-5-21-1-2-3-513"))) == (["S-1-5-21-1-2-3-513"], [])
    assert netcheck.judge(ADMINS, acl((0, 0, FULL, "S-1-5-21-1-2-3-512"))) == ([], [])     # Domain Admins


def make_program(root: Path) -> Path:
    for d in ("python", "sinoptik", "verzije"):
        (root / d).mkdir(parents=True, exist_ok=True)
    (root / "main.py").write_text("x", encoding="utf-8")
    (root / "python" / "python.exe").write_bytes(b"MZ")
    return root


def test_program_folder_access_reads_every_part_and_the_parent(tmp_path, monkeypatch):
    monkeypatch.setenv("SystemDrive", "Q:")
    root = make_program(tmp_path / "Program Files" / "BRPIS")
    seen = []

    def reader(p):
        seen.append(Path(p))
        return ADMINS, PROGRAM_FILES

    state, lines = netcheck.program_folder_access(root, reader=reader)
    assert state == netcheck.OK and lines == []
    assert {root, root / "main.py", root / "python", root / "python" / "python.exe", root / "sinoptik",
            root / "verzije", root.parent} <= set(seen)

    def open_main(p):
        return (ADMINS, NEW_FOLDER_ON_C) if Path(p).name == "main.py" else (ADMINS, PROGRAM_FILES)

    state, lines = netcheck.program_folder_access(root, reader=open_main)
    assert state == netcheck.FAIL and "Authenticated Users" in lines[0] and "main.py" in lines[0]

    def parent_open(p):
        if Path(p) == root.parent:
            return ADMINS, acl((0, 0, FULL, USERS))                           # may delete and replace BRPIS
        return ADMINS, PROGRAM_FILES

    state, lines = netcheck.program_folder_access(root, reader=parent_open)
    assert state == netcheck.FAIL and "nadređeni folder" in lines[0]

    def named(p):
        return ADMINS, PROGRAM_FILES + acl((0, 0, MODIFY, PERSON))

    state, lines = netcheck.program_folder_access(root, reader=named, lookup=lambda sid: "IOV\\tehnicar")
    assert state == netcheck.WARN and "IOV\\tehnicar" in lines[0]

    def unreadable(p):
        raise PermissionError("pristup odbijen")

    state, lines = netcheck.program_folder_access(root, reader=unreadable)
    assert state == netcheck.WARN and "nisu pročitane" in lines[0]


def test_program_folder_in_a_profile_or_on_the_network_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("SystemDrive", "C:")
    reader = lambda p: (ADMINS, PROGRAM_FILES)                                 # noqa: E731
    state, lines = netcheck.program_folder_access(Path(r"C:\Users\pat\Desktop\BRPIS"), reader=reader)
    assert state == netcheck.FAIL and "korisničkom profilu" in lines[0]
    state, lines = netcheck.program_folder_access(Path(r"\\server\programi\BRPIS"), reader=reader)
    assert state == netcheck.FAIL and "mrežnom folderu" in lines[0]


def test_dozvole_command_exit_codes_and_text(tmp_path, monkeypatch, capsys):
    root = make_program(tmp_path / "BRPIS")
    results = iter([(netcheck.OK, []), (netcheck.WARN, ["nalog X može da menja: main.py"]),
                    (netcheck.FAIL, ["Users (Korisnici) može da menja: folder programa"])])
    monkeypatch.setattr(netcheck, "program_folder_access", lambda r: next(results))
    assert netcheck.main(["--dozvole", str(root)]) == 0
    assert netcheck.main(["--dozvole", str(root)]) == 1
    assert netcheck.main(["--dozvole", str(root)]) == 2
    out = capsys.readouterr().out
    assert "u redu za noćne zadatke" in out and "Zadatak NIJE napravljen" in out and "Program Files" in out

    def crash(r):
        raise RuntimeError("ctypes")

    monkeypatch.setattr(netcheck, "program_folder_access", crash)
    assert netcheck.main(["--dozvole", str(root)]) == 3
    assert netcheck.main([]) == 2


def test_provera_shows_the_program_folder_line(tmp_path, monkeypatch):
    monkeypatch.setenv("SystemDrive", "Q:")                                 # tmp_path is in a profile on Windows
    root = make_program(tmp_path / "BRPIS")
    r = netcheck.Report(tmp_path, "PC1")
    netcheck._program_check(r, server=True, root=root, reader=lambda p: (ADMINS, NEW_FOLDER_ON_C))
    assert r.checks[-1].name == "Dozvole foldera programa" and r.checks[-1].state == netcheck.FAIL
    netcheck._program_check(r, server=False, root=root, reader=lambda p: (ADMINS, NEW_FOLDER_ON_C))
    assert r.checks[-1].state == netcheck.WARN                              # workstation: a warning only
    netcheck._program_check(r, server=True, root=root, reader=lambda p: (ADMINS, PROGRAM_FILES))
    assert r.checks[-1].state == netcheck.OK


def test_the_set_up_scripts_check_the_folder_before_making_a_task():
    here = Path(__file__).resolve().parents[1] / "tools" / "portable"
    for name in ("server_task.bat", "Zakazi obuku diktata.bat", "Zakazi obuku provere organa.bat"):
        text = (here / name).read_text(encoding="utf-8")
        check = text.index('-m sinoptik.netcheck --dozvole "%~dp0."')
        assert check < text.index("schtasks /Create") and "goto :folder_nije_zasticen" in text, name


# ---------------------------------------------------------------- the window side (update_ui hook)
def test_watcher_trusts_only_recorded_versions_and_remembers_the_answer(pc):
    from types import SimpleNamespace

    from sinoptik.ui import update_ui
    m = update.publish(make_zip(pc["tmp"], "0.55.0", 13), pc["folder"])
    me = SimpleNamespace(_trust={}, db=SimpleNamespace(conn=pc["conn"]), cfg=None)
    assert "nije zabeležena" in update_ui.UpdateWatcher.verify(me, m)
    me.db = None                                                   # answered from memory within a minute
    assert "nije zabeležena" in update_ui.UpdateWatcher.verify(me, m)
    update.record_release(pc["conn"], m.release(), by="Admin")
    me.db, me._trust = SimpleNamespace(conn=pc["conn"]), {}
    assert update_ui.UpdateWatcher.verify(me, m) is None
    background = update_ui.UpdateWatcher._verify_in_thread(SimpleNamespace(db=SimpleNamespace(path=pc["db"]),
                                                                           cfg=None))
    assert background(m) is None


def test_watcher_does_not_force_a_restart_it_cannot_follow(pc, monkeypatch):
    from types import SimpleNamespace

    from sinoptik.ui import update_ui
    monkeypatch.setattr(update, "code_dir", lambda: pc["root"])
    me = SimpleNamespace(db=None)
    n = update.Notice("0.55.0", True, "")
    monkeypatch.setattr(update, "can_write", lambda root: False)
    assert not update_ui.UpdateWatcher._can_follow(me, n)          # protected folder, version not installed
    monkeypatch.setattr(update, "installed", lambda root, v: root / "verzije" / v)
    assert update_ui.UpdateWatcher._can_follow(me, n)
    monkeypatch.setattr(update, "installed", lambda root, v: None)
    monkeypatch.setattr(update, "can_write", lambda root: True)
    assert update_ui.UpdateWatcher._can_follow(me, n)


def test_publish_dialog_records_with_the_administrators_name(pc):
    from types import SimpleNamespace

    from sinoptik.ui import update_ui
    me = SimpleNamespace(db=None, user=None, _who=lambda: "")
    assert update_ui.PublishDialog._record(me) is None
    me = SimpleNamespace(db=SimpleNamespace(path=pc["db"], key=None), user=SimpleNamespace(username="admin"),
                         _who=lambda: "Dr Admin")
    rec = update_ui.PublishDialog._record(me)
    update.publish(make_zip(pc["tmp"], "0.55.0", 13), pc["folder"], record=rec)
    row = pc["conn"].execute("SELECT version, by_user FROM update_releases").fetchone()
    assert tuple(row) == ("0.55.0", "Dr Admin (admin)")
