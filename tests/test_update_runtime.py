"""Two-part install (finding 9 of the speed review, 7 Dec 2026): python\\ and tesseract\\ unpacked once per PC into
verzije\\_runtime\\<key>\\ and hard-linked into every version with the same runtime; the program and the .pyc files
unpacked per version; full unpacking where links are not possible; cleanup and rollback; a running version installs
a newly published one ahead in the background. Real hard links (Linux and the Windows CI run alike)."""
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import storage, update  # noqa: E402


# ---------------------------------------------------------------- fake portable builds with a runtime
def make_tree(d: Path, version: str, schema: int = 13, runtime: str = "rt1") -> Path:
    """A portable build: the program (sinoptik\\, protocols\\, main.py), licence\\ with the version in it, and a
    runtime whose content depends only on `runtime` (its .pyc files depend on the build, as in the real zips)."""
    (d / "sinoptik").mkdir(parents=True, exist_ok=True)
    (d / "sinoptik" / "__init__.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
    (d / "sinoptik" / "db.py").write_text(f"X = 1\nSCHEMA_VERSION = {schema}\n", encoding="utf-8")
    (d / "main.py").write_text("print('BRPIS')\n", encoding="utf-8")
    (d / "protocols").mkdir(exist_ok=True)
    (d / "protocols" / "p.json").write_text("{}", encoding="utf-8")
    (d / "Sinoptik.bat").write_text("@echo off\n", encoding="utf-8")
    (d / "licence").mkdir(exist_ok=True)
    (d / "licence" / "SADRZAJ.txt").write_text(f"BRPIS {version} - licence\n", encoding="utf-8")
    py = d / "python"
    (py / "Lib" / "site-packages" / "pkg" / "__pycache__").mkdir(parents=True, exist_ok=True)
    (py / "pythonw.exe").write_bytes(b"MZ-w " + runtime.encode())
    (py / "python.exe").write_bytes(b"MZ-c " + runtime.encode())
    (py / "python314._pth").write_text("python314.zip\n.\nLib\\site-packages\n..\nimport site\n", encoding="ascii")
    (py / "Lib" / "site-packages" / "pkg" / "__init__.py").write_text(f"R = {runtime!r}\n", encoding="utf-8")
    (py / "Lib" / "site-packages" / "pkg" / "big.dll").write_bytes(b"D" * 50_000)
    (py / "Lib" / "site-packages" / "pkg" / "__pycache__" / "__init__.cpython-314.pyc").write_bytes(
        b"PYC " + version.encode())                                 # differs per build, like the real ones
    (d / "tesseract" / "tessdata").mkdir(parents=True, exist_ok=True)
    (d / "tesseract" / "tesseract.exe").write_bytes(b"MZ-t " + runtime.encode())
    (d / "tesseract" / "tessdata" / "eng.traineddata").write_bytes(b"T" * 20_000)
    return d


def make_zip(tmp: Path, version: str, schema: int = 13, runtime: str = "rt1") -> Path:
    build = make_tree(tmp / f"build-{version}" / "BRPIS", version, schema, runtime)
    out = tmp / f"Sinoptik-{version}-portable-win64.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(build.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(build.parent).as_posix())
    return out


@pytest.fixture(autouse=True)
def _no_ini(monkeypatch):
    monkeypatch.setattr(storage, "ini_value", lambda section, key: None)


@pytest.fixture(autouse=True)
def _recorded(monkeypatch):
    """C29 (v0.155) has its own tests in test_update_trust.py; here every publication counts as recorded by the
    Administrator."""
    monkeypatch.setattr(update, "default_verifier", lambda cfg: (lambda m: None))
    monkeypatch.setattr(update, "release_problem", lambda conn, m: None)


@pytest.fixture
def pc(tmp_path):
    root = make_tree(tmp_path / "Desktop" / "Sinoptik", "0.54.0")
    (root / "modeli").mkdir()
    share = tmp_path / "server" / "Sinoptik"
    share.mkdir(parents=True)
    cfg = storage.Config(share / "sinoptik.db", server=False, source=tmp_path / "sinoptik.ini")
    return {"root": root, "folder": share / update.DEFAULT_FOLDER, "cfg": cfg, "tmp": tmp_path}


def _quiet(_line):
    pass


def publish(pc, version, schema=13, runtime="rt1", **kw):
    return update.publish(make_zip(pc["tmp"], version, schema, runtime), pc["folder"], **kw)


def runtimes(root: Path) -> list[str]:
    d = update.versions_dir(root) / update.RUNTIME_DIR
    return sorted(p.name for p in d.iterdir()) if d.is_dir() else []


def mark(d: Path) -> dict:
    return json.loads((d / update.MARK).read_text(encoding="utf-8"))


def same(a: Path, b: Path) -> bool:
    return os.path.samefile(a, b)


# ---------------------------------------------------------------- the key
def test_runtime_key_follows_only_the_runtime_files(tmp_path):
    def key(version, runtime="rt1"):
        z = make_zip(tmp_path / version / runtime, version, runtime=runtime)
        return update.runtime_key(update.runtime_files(z, "BRPIS/"))

    a, b, c = key("0.55.0"), key("0.56.0"), key("0.57.0", "rt2")
    assert a and a == b             # program, licence\SADRZAJ.txt and the .pyc files differ: the same runtime
    assert c != a                   # a runtime file changed
    files = update.runtime_files(make_zip(tmp_path / "0.55.0" / "rt1", "0.55.0"), "BRPIS/")
    assert "python/python.exe" in files and "tesseract/tessdata/eng.traineddata" in files
    assert not any(r.endswith(".pyc") or r.startswith(("sinoptik/", "licence/", "protocols/")) for r in files)
    assert update.runtime_key({"sinoptik/x.py": (1, 2)}) is None          # no python\: nothing to share


# ---------------------------------------------------------------- fresh PC, second version, changed runtime
def test_fresh_pc_unpacks_the_runtime_once_and_links_it_into_the_version(pc):
    publish(pc, "0.55.0")
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    v = pc["root"] / "verzije" / "0.55.0"
    assert res.target == v and update.installed(pc["root"], "0.55.0") == v
    [key] = runtimes(pc["root"])
    rt = update.runtime_dir(pc["root"], key)
    assert update.runtime_ok(rt, key) and mark(v)["runtime"] == key
    for rel in ("python/python.exe", "python/pythonw.exe", "tesseract/tesseract.exe",
                "python/Lib/site-packages/pkg/big.dll"):
        assert same(v / rel, rt / rel) and os.stat(v / rel).st_nlink >= 2
    pyc = "python/Lib/site-packages/pkg/__pycache__/__init__.cpython-314.pyc"
    assert (v / pyc).read_bytes() == b"PYC 0.55.0" and os.stat(v / pyc).st_nlink == 1    # per version, own file
    assert not (rt / pyc).exists()                                   # Python never writes into the shared copy
    assert (v / "licence" / "SADRZAJ.txt").read_text(encoding="utf-8").startswith("BRPIS 0.55.0")
    assert update.read_pointer(pc["root"]) == "0.55.0"
    assert update.launch_command(v, []) == [str(v / "python" / "pythonw.exe"), str(v / "main.py")]


def test_second_version_with_the_same_runtime_unpacks_only_the_program(pc, monkeypatch):
    publish(pc, "0.55.0")
    update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    real, picked = update.extract, []

    def counting(zip_path, prefix, dest, progress=update._noop, keep=None):
        n = real(zip_path, prefix, dest, progress, keep)
        picked.append((dest.name, keep is update._runtime_file, n))
        return n

    monkeypatch.setattr(update, "extract", counting)
    publish(pc, "0.56.0")
    res = update.prepare(pc["cfg"], "0.55.0", pc["root"] / "verzije" / "0.55.0", log=_quiet)
    v5, v6 = pc["root"] / "verzije" / "0.55.0", pc["root"] / "verzije" / "0.56.0"
    assert res.target == v6
    assert [p for p in picked if p[1]] == []                         # the runtime was not unpacked again
    assert len(runtimes(pc["root"])) == 1 and mark(v6)["runtime"] == mark(v5)["runtime"]
    assert same(v5 / "python" / "python.exe", v6 / "python" / "python.exe")
    assert mark(v6)["written"] < 2_000                               # only the program and the .pyc files


def test_a_changed_runtime_gets_its_own_folder_and_the_old_one_goes_with_its_versions(pc):
    publish(pc, "0.55.0")
    update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    old_key = mark(pc["root"] / "verzije" / "0.55.0")["runtime"]
    publish(pc, "0.56.0", runtime="rt2")
    update.prepare(pc["cfg"], "0.55.0", pc["root"] / "verzije" / "0.55.0", log=_quiet)
    new_key = mark(pc["root"] / "verzije" / "0.56.0")["runtime"]
    assert new_key != old_key and runtimes(pc["root"]) == sorted([old_key, new_key])
    assert (pc["root"] / "verzije" / "0.56.0" / "python" / "python.exe").read_bytes() == b"MZ-c rt2"
    # 0.55.0 is the previous version (going back): its runtime stays
    update.prune(pc["root"], {"0.56.0"})
    assert runtimes(pc["root"]) == sorted([old_key, new_key])
    publish(pc, "0.57.0", runtime="rt2")
    update.prepare(pc["cfg"], "0.56.0", pc["root"] / "verzije" / "0.56.0", log=_quiet)
    # 0.55.0 is neither current nor previous any more: the version and then its runtime are removed
    assert not (pc["root"] / "verzije" / "0.55.0").exists() and runtimes(pc["root"]) == [new_key]
    assert update.runtime_ok(update.runtime_dir(pc["root"], new_key), new_key)


# ---------------------------------------------------------------- interrupted, cut and changed runtimes
def test_an_interrupted_runtime_unpack_is_thrown_away_and_done_again(pc):
    publish(pc, "0.55.0")
    key = update.runtime_key(update.runtime_files(pc["folder"] / "Sinoptik-0.55.0-portable-win64.zip", "BRPIS/"))
    base = update.versions_dir(pc["root"]) / update.RUNTIME_DIR
    (base / (key + update.PART) / "python").mkdir(parents=True)        # power cut during the unpack
    (base / (key + update.PART) / "python" / "python.exe").write_bytes(b"MZ")
    (base / key / "python").mkdir(parents=True)                        # a runtime folder without its marker
    (base / key / "python" / "python.exe").write_bytes(b"MZ-c rt1")
    assert not update.runtime_ok(base / key, key)
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    assert res.target and update.runtime_ok(base / key, key) and runtimes(pc["root"]) == [key]
    assert same(res.target / "python" / "pythonw.exe", base / key / "python" / "pythonw.exe")


@pytest.mark.parametrize("damage", ["deleted", "changed in place"])
def test_a_damaged_runtime_is_unpacked_again_before_the_next_version_links_to_it(pc, damage):
    publish(pc, "0.55.0")
    update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    v5 = pc["root"] / "verzije" / "0.55.0"
    key = mark(v5)["runtime"]
    rt = update.runtime_dir(pc["root"], key)
    dll = rt / "python" / "Lib" / "site-packages" / "pkg" / "big.dll"
    if damage == "deleted":
        dll.unlink()                                                    # e.g. antivirus took it
    else:
        with open(v5 / "python" / "Lib" / "site-packages" / "pkg" / "big.dll", "ab") as fh:
            fh.write(b"x")                                              # written through a link: changes for all
    assert not update.runtime_ok(rt, key)
    publish(pc, "0.56.0")
    res = update.prepare(pc["cfg"], "0.55.0", v5, log=_quiet)
    assert res.target and update.runtime_ok(rt, key)
    assert os.stat(res.target / "python" / "Lib" / "site-packages" / "pkg" / "big.dll").st_size == 50_000
    assert same(res.target / "python" / "python.exe", rt / "python" / "python.exe")


def test_a_cancelled_install_leaves_only_part_names_and_the_next_start_installs(pc):
    publish(pc, "0.55.0")
    m = update.read_manifest(pc["folder"])
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        return calls["n"] > 3                                            # stops during the copy or the unpack

    with pytest.raises(update.UpdateCancelled):
        update.install(m, pc["folder"], pc["root"], cancel=cancel)
    vd = update.versions_dir(pc["root"])
    assert update.installed(pc["root"], "0.55.0") is None and not (vd / update.LOCK).exists()
    assert not (vd / "0.55.0").exists()
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    assert res.target == vd / "0.55.0" and not list(vd.glob("*.part")) and not list((vd / "_runtime").glob("*.part"))


# ---------------------------------------------------------------- no links possible: full unpack as before
def test_without_hard_links_the_version_is_unpacked_in_full(pc, monkeypatch):
    def refuse(*_a, **_k):
        raise OSError(1, "Links are not supported on this disk (FAT32)")

    monkeypatch.setattr(update.os, "link", refuse)
    lines = []
    publish(pc, "0.55.0")
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=lines.append)
    v = pc["root"] / "verzije" / "0.55.0"
    assert res.target == v and mark(v)["runtime"] is None
    assert os.stat(v / "python" / "python.exe").st_nlink == 1 and (v / "tesseract" / "tesseract.exe").is_file()
    assert any("raspakuje cela" in ln for ln in lines)
    update.prune(pc["root"], {"0.55.0"})
    assert runtimes(pc["root"]) == []                                  # nobody uses the runtime: removed


def test_a_link_that_does_not_reach_the_runtime_falls_back_to_the_full_unpack(pc, monkeypatch):
    monkeypatch.setattr(update.os, "link", lambda src, dst: shutil.copyfile(src, dst))     # copies, not links
    publish(pc, "0.55.0")
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    assert res.target and mark(res.target)["runtime"] is None and update.installed(pc["root"], "0.55.0")


# ---------------------------------------------------------------- removing versions, rollback, old starters
def test_deleting_a_linked_version_folder_never_touches_the_shared_runtime(pc):
    publish(pc, "0.55.0")
    update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    publish(pc, "0.56.0")
    update.prepare(pc["cfg"], "0.55.0", pc["root"] / "verzije" / "0.55.0", log=_quiet)
    v5, v6 = pc["root"] / "verzije" / "0.55.0", pc["root"] / "verzije" / "0.56.0"
    key = mark(v6)["runtime"]
    rt = update.runtime_dir(pc["root"], key)
    shutil.rmtree(v5)                                   # how old and new code (and Explorer) delete a version
    assert update.runtime_ok(rt, key) and (v6 / "python" / "python.exe").read_bytes() == b"MZ-c rt1"
    assert update.runtimes_in_use(pc["root"]) == {key}
    update._trash(v6)                                   # the last version that used it, the way prune deletes
    assert update.runtime_ok(rt, key)                   # still whole; only now unused
    assert update.runtimes_in_use(pc["root"]) == set()


def test_going_back_to_the_previous_linked_version(pc):
    publish(pc, "0.55.0")
    update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    publish(pc, "0.56.0", runtime="rt2")
    v6 = update.prepare(pc["cfg"], "0.55.0", pc["root"] / "verzije" / "0.55.0", log=_quiet).target
    assert update.read_pointer(pc["root"], update.PREVIOUS) == "0.55.0"
    update.go_back(pc["folder"], by="Admin")
    res = update.prepare(pc["cfg"], "0.56.0", v6, log=_quiet)
    v5 = pc["root"] / "verzije" / "0.55.0"
    assert res.target == v5 and update.read_pointer(pc["root"]) == "0.55.0"
    assert (v5 / "python" / "pythonw.exe").read_bytes() == b"MZ-w rt1"   # its own runtime is still there
    assert len(runtimes(pc["root"])) == 2                                # 0.56.0 is now the previous one


def test_an_old_starter_sees_a_linked_version_as_a_complete_folder(pc):
    """The base folder of every PC runs the update code of its own (older) version: it must find, start and prune
    a linked version exactly like a fully unpacked one."""
    publish(pc, "0.55.0")
    update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    v = pc["root"] / "verzije" / "0.55.0"
    # the checks of the v0.54 starter: marker, main.py, version; then python\pythonw.exe for the start
    assert (v / update.MARK).is_file() and (v / "main.py").is_file() and update.folder_version(v) == "0.55.0"
    assert update.is_portable(v) and (v / "python" / "python.exe").is_file()
    assert all((v / r).exists() for r in update.REQUIRED)
    # "Objavi ovu verziju" from a linked version packs the real files
    info = update.pack_folder(v, pc["tmp"] / "out" / "Sinoptik-0.55.0-portable-win64.zip")
    with zipfile.ZipFile(pc["tmp"] / "out" / "Sinoptik-0.55.0-portable-win64.zip") as z:
        assert z.read("BRPIS/python/python.exe") == b"MZ-c rt1" and info.version == "0.55.0"


def test_an_old_layout_version_next_to_linked_ones(pc):
    """A version that an older installer unpacked in full (or the forced update from an old version did) stays
    startable and is never taken for a runtime user."""
    old = make_tree(pc["root"] / "verzije" / "0.55.0", "0.55.0")
    (old / update.MARK).write_text(json.dumps({"version": "0.55.0"}), encoding="utf-8")
    update.write_pointer(pc["root"], "0.55.0")
    publish(pc, "0.55.0")
    publish(pc, "0.56.0")
    res = update.prepare(pc["cfg"], "0.55.0", old, log=_quiet)
    v6 = pc["root"] / "verzije" / "0.56.0"
    assert res.target == v6 and mark(v6)["runtime"]
    assert update.installed(pc["root"], "0.55.0") == old and os.stat(old / "python" / "python.exe").st_nlink == 1
    assert update.runtimes_in_use(pc["root"]) == {mark(v6)["runtime"]}
    update.go_back(pc["folder"])                                        # back to the old-layout one
    assert update.prepare(pc["cfg"], "0.56.0", v6, log=_quiet).target == old


def test_the_old_installer_unpacks_the_new_zip_in_full_and_it_starts(pc):
    """A PC whose running version has the installer of before this change (forced update from it): it unpacks
    everything, which is still a complete version."""
    z = make_zip(pc["tmp"], "0.55.0")
    info = update.inspect_zip(z)
    dest = pc["tmp"] / "full"
    update.extract(z, info.prefix, dest)                                # what the old install() did
    assert all((dest / r).exists() for r in update.REQUIRED) and (dest / "tesseract" / "tesseract.exe").is_file()


# ---------------------------------------------------------------- the lock
def test_a_lock_left_by_a_program_that_ended_does_not_block(pc):
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    vd = update.versions_dir(pc["root"])
    vd.mkdir(parents=True)
    here = update._this_pc()
    (vd / update.LOCK).write_text(f"{p.pid} 2026-12-07 07:00:00 {here}", encoding="utf-8")
    assert not update.lock_active(pc["root"])
    # the same dead process number from another PC (program folder on a share), or from an older version that wrote
    # no PC name: the number means nothing here, the 15-minute rule stays
    (vd / update.LOCK).write_text(f"{p.pid} 2026-12-07 07:00:00 drugi-racunar", encoding="utf-8")
    assert update.lock_active(pc["root"])
    (vd / update.LOCK).write_text(f"{p.pid} 2026-12-07 07:00:00", encoding="utf-8")
    assert update.lock_active(pc["root"])
    old = time.time() - update.LOCK_STALE_S - 5
    os.utime(vd / update.LOCK, (old, old))
    assert not update.lock_active(pc["root"])
    with update.InstallLock(pc["root"]):
        assert update.lock_active(pc["root"])                          # this program holds it
    live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        (vd / update.LOCK).write_text(f"{live.pid} 2026-12-07 07:00:00 {here}", encoding="utf-8")
        assert update.lock_active(pc["root"])
        with pytest.raises(update.UpdateError, match="već instalira"):
            update.InstallLock(pc["root"]).__enter__()
        update.cleanup(pc["root"])                                      # nothing is thrown away meanwhile
        (vd / "_runtime" / "abc.part").mkdir(parents=True)
        update.cleanup(pc["root"])
        assert (vd / "_runtime" / "abc.part").is_dir()
    finally:
        live.kill()
        live.wait()
    update.cleanup(pc["root"])
    assert not (vd / "_runtime" / "abc.part").exists()


# ---------------------------------------------------------------- installing ahead (the running program)
def test_install_ahead_prepares_a_new_version_without_switching(pc):
    publish(pc, "0.55.0")
    lines = []
    v = update.install_ahead(pc["folder"], "0.54.0", 13, code=pc["root"], log=lines.append)
    assert v == pc["root"] / "verzije" / "0.55.0" and update.installed(pc["root"], "0.55.0")
    assert update.read_pointer(pc["root"]) is None                      # never switched: the next start does it
    assert update.install_ahead(pc["folder"], "0.54.0", 13, code=pc["root"], log=lines.append) is None   # done
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    assert res.target == v and not res.installing and update.read_pointer(pc["root"]) == "0.55.0"


@pytest.mark.parametrize("case", ["forced", "back", "other schema", "not newer", "nothing published"])
def test_install_ahead_leaves_forced_and_other_cases_to_the_restart(pc, case):
    if case == "forced":
        publish(pc, "0.55.0", forced=True)
    elif case == "other schema":
        publish(pc, "0.55.0", schema=14)
    elif case == "not newer":
        publish(pc, "0.54.0")
    elif case == "back":
        publish(pc, "0.53.0")
        publish(pc, "0.55.0")
        update.go_back(pc["folder"])
    running = "0.55.0" if case == "back" else "0.54.0"
    assert update.install_ahead(pc["folder"], running, 13, code=pc["root"], log=_quiet) is None
    assert not (pc["root"] / "verzije").exists() or not [p for p in (pc["root"] / "verzije").iterdir()
                                                         if p.name[0].isdigit()]


def test_install_ahead_failure_is_only_logged(pc, monkeypatch):
    publish(pc, "0.55.0")
    (pc["folder"] / "Sinoptik-0.55.0-portable-win64.zip").write_bytes(b"cut")    # the zip on the share is broken
    lines = []
    assert update.install_ahead(pc["folder"], "0.54.0", 13, code=pc["root"], log=lines.append) is None
    assert lines and "nije uspelo" in lines[-1] and update.installed(pc["root"], "0.55.0") is None


def test_the_watcher_installs_ahead_once_per_version_and_never_while_forced(pc, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMainWindow
    from sinoptik.ui import update_ui
    QApplication.instance() or QApplication([])
    win = QMainWindow()
    watcher = update_ui.UpdateWatcher(win, None, pc["cfg"], pc["tmp"], start=False)
    runs = []

    def fake_run(folder, running, schema, m=None, cancel=None, log=None, verify=None):
        runs.append((folder, running, m.version if m else None, cancel()))

    monkeypatch.setattr(update_ui.update, "install_ahead", fake_run)
    notices = iter([update.Notice("0.55.0", False, "x"), update.Notice("0.55.0", False, "x"),
                    update.Notice("0.56.0", True, "forced")])
    monkeypatch.setattr(update_ui.update, "check", lambda *a, **k: next(notices))
    monkeypatch.setattr(update_ui, "ForcedUpdateNotice", lambda *_a: type("D", (), {"show": lambda s: None})())
    assert watcher.install_ahead("0.55.0", run=fake_run)
    watcher._ahead_thread.join(5)
    assert runs == [(pc["folder"], update_ui.__version__, None, False)]
    watcher.check()                                     # the same version again: no second try this session
    watcher.check()
    watcher._ahead_thread.join(5)
    assert len(runs) == 1
    watcher.check()                                     # a forced update: the restart installs, not this
    assert watcher.notice.forced and not watcher.install_ahead("0.57.0", run=fake_run)
    watcher.stop_ahead()
    assert watcher._ahead_stop.is_set()
    win.close()


# ---------------------------------------------------------------- measured on a real-sized build
def test_written_bytes_of_a_second_version_are_a_fraction_of_a_full_install(pc):
    publish(pc, "0.55.0")
    update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    publish(pc, "0.56.0")
    update.prepare(pc["cfg"], "0.55.0", pc["root"] / "verzije" / "0.55.0", log=_quiet)
    full = sum(f.stat().st_size for f in (pc["root"] / "verzije" / "0.56.0").rglob("*") if f.is_file())
    assert mark(pc["root"] / "verzije" / "0.56.0")["written"] * 10 < full
