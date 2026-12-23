"""v0.54: forced automatic update on all PCs (Bojan, 27 Nov 2026) – publishing, the starter's local install and
switch, interrupted copies, the running program's check, drafts across a forced restart. Simulated folders only:
a fake portable build (main.py, sinoptik/, protocols/, python/*.exe) zipped the way build_portable.py zips it."""
import hashlib
import json
import os
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import storage, update  # noqa: E402
from sinoptik.update import UpdateError  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- fake portable builds
def make_tree(d: Path, version: str, schema: int = 13, filler: int = 0) -> Path:
    (d / "sinoptik").mkdir(parents=True, exist_ok=True)
    (d / "sinoptik" / "__init__.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
    (d / "sinoptik" / "db.py").write_text(f"X = 1\nSCHEMA_VERSION = {schema}\n", encoding="utf-8")
    (d / "main.py").write_text("print('Sinoptik')\n", encoding="utf-8")
    (d / "protocols").mkdir(exist_ok=True)
    (d / "protocols" / "p.json").write_text("{}", encoding="utf-8")
    (d / "python").mkdir(exist_ok=True)
    (d / "python" / "pythonw.exe").write_bytes(b"MZ-w")
    (d / "python" / "python.exe").write_bytes(b"MZ-c")
    (d / "Sinoptik.bat").write_text("@echo off\n", encoding="utf-8")
    if filler:
        (d / "python" / "big.dll").write_bytes(os.urandom(filler))
    return d


def make_zip(tmp: Path, version: str, schema: int = 13, filler: int = 0, models: bool = True,
             folder: str = "Sinoptik") -> Path:
    """folder: the folder inside the zip – "Sinoptik" in older zips, "BRPIS" in the build since the R2 rename."""
    build = tmp / f"build-{version}-{schema}" / folder
    make_tree(build, version, schema, filler)
    if models:
        (build / "modeli" / "whisper").mkdir(parents=True, exist_ok=True)
        (build / "modeli" / "whisper" / "model.bin").write_bytes(b"0" * 1000)
    out = tmp / f"Sinoptik-{version}-portable-win64.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(build.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(build.parent).as_posix())
    return out


@pytest.fixture
def pc(tmp_path):
    """A PC: the program folder of today (base 0.54.0, with its models and sinoptik.ini) and the server share."""
    root = make_tree(tmp_path / "Desktop" / "Sinoptik", "0.54.0")
    (root / "modeli" / "whisper").mkdir(parents=True)
    (root / "modeli" / "whisper" / "model.bin").write_bytes(b"MY-MODEL")
    (root / "sinoptik.ini").write_text("[baza]\nputanja = x\n", encoding="utf-8")
    share = tmp_path / "server" / "Sinoptik"
    share.mkdir(parents=True)
    folder = share / update.DEFAULT_FOLDER
    cfg = storage.Config(share / "sinoptik.db", server=False, source=tmp_path / "sinoptik.ini")
    return {"root": root, "folder": folder, "cfg": cfg, "tmp": tmp_path}


@pytest.fixture(autouse=True)
def _no_ini(monkeypatch):
    monkeypatch.setattr(storage, "ini_value", lambda section, key: None)


@pytest.fixture(autouse=True)
def _recorded(monkeypatch):
    """C29 (v0.155) has its own tests in test_update_trust.py; here every publication counts as recorded by the
    Administrator."""
    monkeypatch.setattr(update, "default_verifier", lambda cfg: (lambda m: None))
    monkeypatch.setattr(update, "release_problem", lambda conn, m: None)


def _quiet(_line):
    pass


# ---------------------------------------------------------------- versions and zips
def test_version_order():
    assert update.vkey("0.54.0") < update.vkey("0.54.1") < update.vkey("0.100.0")
    assert update.vkey("0.43.1") > update.vkey("0.43")
    assert update.newer("1.0.0", "0.99.9") and not update.newer("0.54.0", "0.54.0")
    with pytest.raises(UpdateError):
        update.vkey("nova")


def test_zip_version_and_schema_are_read_from_inside(tmp_path):
    info = update.inspect_zip(make_zip(tmp_path, "0.55.0", 14), full_check=True)
    assert (info.version, info.schema, info.prefix) == ("0.55.0", 14, "Sinoptik/")


def test_not_a_sinoptik_zip_and_a_cut_zip_are_refused(tmp_path):
    other = tmp_path / "Sinoptik-9.9.9-portable-win64.zip"
    with zipfile.ZipFile(other, "w") as z:
        z.writestr("readme.txt", "x")
    with pytest.raises(UpdateError, match="nije prenosiva"):
        update.inspect_zip(other)
    good = make_zip(tmp_path, "0.55.0", filler=300_000)
    data = good.read_bytes()
    cut = tmp_path / "cut" / good.name
    cut.parent.mkdir()
    cut.write_bytes(data[: len(data) // 2])                    # a copy interrupted half way
    with pytest.raises(UpdateError):
        update.inspect_zip(cut, full_check=True)
    broken = tmp_path / "broken" / good.name                   # all bytes there, but one changed: CRC check
    broken.parent.mkdir()
    b = bytearray(data)
    i = data.index(b"big.dll") + 200
    b[i] ^= 0xFF
    broken.write_bytes(bytes(b))
    with pytest.raises(UpdateError):
        update.inspect_zip(broken, full_check=True)


def test_zip_with_a_path_outside_the_folder_is_refused(tmp_path, pc):
    z = make_zip(tmp_path, "0.55.0")
    with zipfile.ZipFile(z, "a") as zz:
        zz.writestr("Sinoptik/../../zlo.bat", "format c:")
    with pytest.raises(UpdateError, match="nedozvoljenu"):
        update.extract(z, "Sinoptik/", tmp_path / "out")
    assert not (tmp_path / "zlo.bat").exists()


# ---------------------------------------------------------------- publishing
def test_publish_copies_checks_and_writes_the_manifest(pc):
    z = make_zip(pc["tmp"], "0.55.0", 14)
    m = update.publish(z, pc["folder"], by="Admin", host="PC1", forced=False)
    published = pc["folder"] / "Sinoptik-0.55.0-portable-win64.zip"
    assert published.read_bytes() == z.read_bytes()
    assert m.sha256 == hashlib.sha256(z.read_bytes()).hexdigest() and m.size == z.stat().st_size
    again = update.read_manifest(pc["folder"])
    assert (again.version, again.schema, again.by, again.host, again.previous) == ("0.55.0", 14, "Admin", "PC1", None)
    assert not list(pc["folder"].glob("*.part")) and not list(pc["folder"].glob("*.tmp"))


def test_publish_newer_only_and_the_schema_guard(pc):
    update.publish(make_zip(pc["tmp"], "0.55.0", 14), pc["folder"])
    with pytest.raises(UpdateError, match="novija verzija 0.55.0"):
        update.publish(make_zip(pc["tmp"], "0.54.5", 14), pc["folder"])
    m = update.publish(make_zip(pc["tmp"], "0.55.0", 14), pc["folder"], forced=True)    # same again: e.g. forced
    assert m.forced and m.previous is None
    with pytest.raises(UpdateError, match="šemi 15"):            # an older program cannot open the database
        update.publish(make_zip(pc["tmp"], "0.54.5", 14), pc["folder"], db_schema=15, allow_older=True)
    m = update.publish(make_zip(pc["tmp"], "0.54.5", 14), pc["folder"], db_schema=14, allow_older=True)
    assert m.back and m.version == "0.54.5"


def test_only_the_current_and_the_previous_zip_stay(pc):
    for v in ("0.55.0", "0.56.0", "0.57.0"):
        m = update.publish(make_zip(pc["tmp"], v, 14), pc["folder"])
    assert m.previous.version == "0.56.0"
    assert sorted(p.name for p in pc["folder"].glob("*.zip")) == ["Sinoptik-0.56.0-portable-win64.zip",
                                                                  "Sinoptik-0.57.0-portable-win64.zip"]


def test_going_back_while_the_database_allows_it(pc):
    update.publish(make_zip(pc["tmp"], "0.55.0", 14), pc["folder"])
    update.publish(make_zip(pc["tmp"], "0.56.0", 15), pc["folder"])
    m = update.read_manifest(pc["folder"])
    assert not update.can_go_back(m, 15) and update.can_go_back(m, 14)
    with pytest.raises(UpdateError, match="povratak više nije moguć"):
        update.go_back(pc["folder"], db_schema=15)                # the newer version already upgraded the database
    back = update.go_back(pc["folder"], by="Admin", db_schema=14)
    assert (back.version, back.forced, back.back, back.previous.version) == ("0.55.0", True, True, "0.56.0")
    (pc["folder"] / "Sinoptik-0.56.0-portable-win64.zip").unlink()
    with pytest.raises(UpdateError, match="nije u folderu"):
        update.go_back(pc["folder"])                               # back again to 0.56.0, but its zip is gone


def test_half_written_manifest_is_reported_not_trusted(pc):
    pc["folder"].mkdir()
    (pc["folder"] / update.MANIFEST).write_text('{"version": "0.55.0", "sch', encoding="utf-8")
    with pytest.raises(UpdateError, match="nije cela"):
        update.read_manifest(pc["folder"])
    (pc["folder"] / update.MANIFEST).write_text(json.dumps(
        {"version": "0.55.0", "schema": 14, "file": "../../x.zip", "sha256": "0", "size": 1}), encoding="utf-8")
    with pytest.raises(UpdateError, match="neispravan fajl"):
        update.read_manifest(pc["folder"])


def test_pack_the_running_folder_without_models_and_local_files(pc):
    root = pc["root"]
    (root / "verzije" / "0.53.0").mkdir(parents=True)
    out = pc["tmp"] / "pack" / "Sinoptik-0.54.0-portable-win64.zip"
    info = update.pack_folder(root, out)
    names = zipfile.ZipFile(out).namelist()
    assert update.ZIP_FOLDER == "BRPIS/" and info.prefix == "BRPIS/"           # same folder as the build makes
    assert info.version == "0.54.0" and "BRPIS/main.py" in names and "BRPIS/python/pythonw.exe" in names
    assert not [n for n in names if n.startswith(("BRPIS/modeli", "BRPIS/verzije", "BRPIS/sinoptik.ini"))]


# ---------------------------------------------------------------- the starter on a PC
def test_a_zip_with_the_brpis_folder_installs_like_the_old_sinoptik_folder(pc):
    """R2: the build now puts BRPIS/ inside the zip (the zip FILE keeps its Sinoptik-… name). The starter finds the
    folder by its content (sinoptik/__init__.py beside main.py) – the same _prefix/extract code since v0.54.0 – so
    every installed base folder accepts it and unpacks it without the folder name."""
    z = make_zip(pc["tmp"], "0.55.0", 14, folder="BRPIS")
    assert z.name == "Sinoptik-0.55.0-portable-win64.zip" and update.ZIP_RE.match(z.name)
    info = update.inspect_zip(z, full_check=True)
    assert (info.version, info.schema, info.prefix) == ("0.55.0", 14, "BRPIS/")
    update.publish(z, pc["folder"])
    assert update.read_manifest(pc["folder"]).file == "Sinoptik-0.55.0-portable-win64.zip"
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    target = pc["root"] / "verzije" / "0.55.0"
    assert res.target == target and res.installing and res.error is None
    assert (target / "main.py").is_file() and (target / "python" / "pythonw.exe").is_file()
    assert not (target / "BRPIS").exists() and not (target / "modeli").exists()
    assert update.folder_version(target) == "0.55.0" and update.read_pointer(pc["root"]) == "0.55.0"


def test_base_version_installs_the_published_one(pc):
    update.publish(make_zip(pc["tmp"], "0.55.0", 14), pc["folder"])
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    target = pc["root"] / "verzije" / "0.55.0"
    assert res.target == target and res.installing and res.error is None
    assert update.folder_version(target) == "0.55.0" and (target / update.MARK).is_file()
    assert update.read_pointer(pc["root"]) == "0.55.0"
    assert update.read_pointer(pc["root"], update.PREVIOUS) == "0.54.0"
    assert not (target / "modeli").exists()                       # models are not part of the update
    assert (pc["root"] / "modeli" / "whisper" / "model.bin").read_bytes() == b"MY-MODEL"
    assert (pc["root"] / "sinoptik.ini").read_text(encoding="utf-8").startswith("[baza]")
    assert not list((pc["root"] / "verzije" / update.DOWNLOAD_DIR).iterdir())     # the local zip is removed
    # the new version itself, started by the starter: nothing more to do
    assert update.prepare(pc["cfg"], "0.55.0", target, log=_quiet).target is None
    # Sinoptik.bat still starts the base folder: it goes to the installed version without copying again
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    assert res.target == target and not res.installing


def test_interrupted_copy_changes_nothing_and_is_retried(pc, monkeypatch):
    update.publish(make_zip(pc["tmp"], "0.55.0", 14, filler=3 * update.CHUNK), pc["folder"])
    real = update.copy_file

    def cut(src, dst, progress=update._noop, what=""):
        with open(src, "rb") as fi, open(dst, "wb") as fo:
            fo.write(fi.read(update.CHUNK))
        raise OSError("Mrežna putanja nije pronađena")

    monkeypatch.setattr(update, "copy_file", cut)
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    assert res.target is None and "nije uspelo" in res.error
    assert update.read_pointer(pc["root"]) is None and not (pc["root"] / "verzije" / "0.55.0").exists()
    monkeypatch.setattr(update, "copy_file", real)
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    assert res.target == pc["root"] / "verzije" / "0.55.0"
    assert not list((pc["root"] / "verzije").rglob("*.part"))


def test_short_or_wrong_copy_is_refused(pc, monkeypatch):
    z = make_zip(pc["tmp"], "0.55.0", 14, filler=2 * update.CHUNK)
    update.publish(z, pc["folder"])
    published = pc["folder"] / z.name
    data = published.read_bytes()
    published.write_bytes(data[:-10])                               # the share serves a shorter file
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    assert "nije cela" in res.error and update.read_pointer(pc["root"]) is None
    mid = len(data) // 2
    published.write_bytes(data[:mid] + bytes([data[mid] ^ 0xFF]) + data[mid + 1:])   # same size, other bytes
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    assert "Kontrolni zbir" in res.error and update.read_pointer(pc["root"]) is None
    assert not (pc["root"] / "verzije" / "0.55.0").exists()


def test_interrupted_unpacking_leaves_only_a_part_folder(pc, monkeypatch):
    update.publish(make_zip(pc["tmp"], "0.55.0", 14), pc["folder"])
    real = update.extract

    def half(zip_path, prefix, dest, progress=update._noop, keep=None):
        (dest / "sinoptik").mkdir(parents=True)
        (dest / "sinoptik" / "__init__.py").write_text('__version__ = "0.55.0"\n')
        raise OSError("Disk je pun")

    monkeypatch.setattr(update, "extract", half)
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    assert res.error and (pc["root"] / "verzije" / "0.55.0.part").is_dir()
    assert not update.installed(pc["root"], "0.55.0") and update.read_pointer(pc["root"]) is None
    assert update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet).target is None   # a failed try: runs as is
    monkeypatch.setattr(update, "extract", real)
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    assert res.target and not (pc["root"] / "verzije" / "0.55.0.part").exists()


def test_a_folder_without_the_marker_is_not_a_version(pc):
    d = make_tree(pc["root"] / "verzije" / "0.55.0", "0.55.0")      # e.g. copied by hand, or half deleted
    update.write_pointer(pc["root"], "0.55.0")
    assert update.installed(pc["root"], "0.55.0") is None
    assert update.plan(pc["root"], "0.54.0", None).action == "run"
    update.publish(make_zip(pc["tmp"], "0.55.0", 14), pc["folder"])
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    assert res.target == d and (d / update.MARK).is_file()


def test_share_unreachable_starts_the_last_installed_version(pc):
    update.publish(make_zip(pc["tmp"], "0.55.0", 14), pc["folder"])
    update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    gone = pc["folder"].rename(pc["folder"].with_name("nema"))
    assert update.read_manifest(pc["folder"]) is None
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=_quiet)
    assert res.target == pc["root"] / "verzije" / "0.55.0" and res.error is None
    assert update.prepare(pc["cfg"], "0.55.0", res.target, log=_quiet).target is None
    assert gone.is_dir()


def test_local_database_only_gets_no_updates(pc):
    cfg = storage.Config(pc["tmp"] / "lokalno" / "sinoptik.db", source=None)
    assert update.update_folder(cfg) is None
    assert update.prepare(cfg, "0.54.0", pc["root"], log=_quiet).target is None


def test_ini_setting_names_the_update_folder(pc, monkeypatch):
    monkeypatch.setattr(storage, "ini_value", lambda s, k: r"\\SERVER\azur" if (s, k) == ("azuriranje", "folder")
                        else None)
    # Windows: \\SERVER\azur is the root of a share, so str() of the Path ends with a backslash; compare paths
    assert update.update_folder(pc["cfg"]) == Path(r"\\SERVER\azur")


def test_source_checkout_is_never_updated(pc, tmp_path):
    update.publish(make_zip(pc["tmp"], "9.0.0", 14), pc["folder"])
    assert update.prepare(pc["cfg"], "0.54.0", ROOT, log=_quiet).target is None


def test_plan_rules(pc):
    root = pc["root"]
    for v in ("0.53.0", "0.55.0"):
        d = make_tree(root / "verzije" / v, v)
        (d / update.MARK).write_text("{}")

    def m(v, back=False):
        return update.Manifest(v, 14, f"Sinoptik-{v}-portable-win64.zip", "0", 1, back=back)
    assert update.plan(root, "0.54.0", m("0.54.0")).action == "run"
    assert update.plan(root, "0.54.0", m("0.56.0")).action == "install"
    p = update.plan(root, "0.54.0", m("0.55.0"))
    assert (p.action, p.target) == ("switch", root / "verzije" / "0.55.0")
    # an Administrator who unpacked a newer version by hand is not sent down to the published one
    assert update.plan(root, "0.57.0", m("0.55.0")).action == "run"
    # going back: every PC follows the published version down
    assert update.plan(root, "0.55.0", m("0.53.0", back=True)).target == root / "verzije" / "0.53.0"
    assert update.plan(root, "0.55.0", m("0.54.0", back=True)).target == root          # the base folder itself
    update.write_pointer(root, "0.55.0")
    assert update.plan(root, "0.54.0", None).target == root / "verzije" / "0.55.0"     # no share: last switched


def test_old_versions_are_removed_but_not_a_running_one(pc, monkeypatch):
    root = pc["root"]
    for v in ("0.51.0", "0.52.0", "0.53.0", "0.55.0"):
        (make_tree(root / "verzije" / v, v) / update.MARK).write_text("{}")
    update.switch(root, "0.55.0", "0.53.0")
    real = os.rename

    def locked(src, dst):
        if Path(src).name == "0.52.0":
            raise PermissionError("Proces ne može da pristupi datoteci")
        return real(src, dst)

    monkeypatch.setattr(update.os, "rename", locked)
    assert update.prune(root, {"0.54.0"}) == ["0.51.0"]
    assert sorted(p.name for p in (root / "verzije").iterdir() if p.is_dir()) == ["0.52.0", "0.53.0", "0.55.0"]
    monkeypatch.setattr(update.os, "rename", real)
    assert update.prune(root, set()) == ["0.52.0"]                  # later, when that program has ended


def test_one_installation_at_a_time(pc):
    with update.InstallLock(pc["root"]):
        with pytest.raises(UpdateError, match="već instalira"):
            with update.InstallLock(pc["root"]):
                pass
    lock = pc["root"] / "verzije" / update.LOCK
    lock.write_text("123")
    old = lock.stat().st_mtime - update.LOCK_STALE_S - 10
    os.utime(lock, (old, old))
    with update.InstallLock(pc["root"]):                             # left by a PC switched off mid-install
        pass
    assert not lock.exists()


def test_program_folder_that_cannot_be_written(pc, monkeypatch):
    update.publish(make_zip(pc["tmp"], "0.55.0", 14), pc["folder"])
    real = Path.mkdir

    def denied(self, *a, **kw):
        if self.name == update.VERSIONS_DIR:
            raise PermissionError("Pristup je odbijen")
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "mkdir", denied)
    lines = []
    res = update.prepare(pc["cfg"], "0.54.0", pc["root"], log=lines.append)
    # ST1 (v0.155): a protected program folder is normal on the PCs with nightly tasks – no error box at every start,
    # the version in use runs and the log says who installs there
    assert res.target is None and res.error is None
    assert any("noćni zadatak ili Administrator" in t for t in lines)
    with pytest.raises(UpdateError, match="namerno zaštićen"):
        update.install(update.read_manifest(pc["folder"]), pc["folder"], pc["root"])


def test_nightly_run_updates_and_runs_the_new_version(pc, monkeypatch):
    update.publish(make_zip(pc["tmp"], "0.55.0", 14), pc["folder"])
    calls = []

    class P:
        def __init__(self, cmd, **kw):
            calls.append((cmd, kw))

        def wait(self):
            return 0

    monkeypatch.delenv(update.NO_HOP, raising=False)
    rc = update.headless(pc["cfg"], ["--backup"], log=_quiet, running="0.54.0", code=pc["root"], popen=P)
    target = pc["root"] / "verzije" / "0.55.0"
    assert rc == 0 and calls[0][0] == [str(target / "python" / "python.exe"), str(target / "main.py"), "--backup"]
    assert calls[0][1]["env"][update.NO_HOP] == "0.55.0"
    monkeypatch.setenv(update.NO_HOP, "0.55.0")                     # the started one does not hop again
    assert update.headless(pc["cfg"], ["--backup"], log=_quiet, running="0.55.0", code=target, popen=P) is None
    assert update.NO_HOP not in os.environ and len(calls) == 1


def test_outdated_tells_a_background_process_to_stop(pc):
    assert not update.outdated(pc["cfg"], "0.54.0", pc["root"])
    update.publish(make_zip(pc["tmp"], "0.55.0", 14), pc["folder"])
    assert update.outdated(pc["cfg"], "0.54.0", pc["root"])
    assert not update.outdated(pc["cfg"], "0.55.0", pc["root"])


def test_indexing_without_a_window_starts_the_new_version_and_does_not_wait(pc, monkeypatch):
    """v0.53 --indeksiranje runs all day: it asks update.outdated() without settings (indexshare), and the new
    version is started detached, without a console and without this process waiting for it."""
    update.publish(make_zip(pc["tmp"], "0.55.0", 14), pc["folder"])
    calls = []

    class P:
        def __init__(self, cmd, **kw):
            calls.append((cmd, kw))

        def wait(self):
            raise AssertionError("indexing must not wait for the new version")

    monkeypatch.setattr(update, "_last_cfg", None)
    assert not update.outdated(None, "0.54.0", pc["root"])         # no settings yet: only the pointer counts
    monkeypatch.setenv(update.NO_HOP, "0.54.0")                     # started by a starter: no hop now...
    assert update.headless(pc["cfg"], ["--indeksiranje"], log=_quiet, running="0.54.0", code=pc["root"],
                           popen=P, wait=False) is None
    assert update.outdated(None, "0.54.0", pc["root"])              # ...but the loop now sees the new version
    rc = update.headless(pc["cfg"], ["--indeksiranje"], log=_quiet, running="0.54.0", code=pc["root"],
                         popen=P, wait=False)
    target = pc["root"] / "verzije" / "0.55.0"
    assert rc == 0 and calls[0][0] == [str(target / "python" / "pythonw.exe"), str(target / "main.py"),
                                       "--indeksiranje"]


def test_program_folder_is_found_from_a_version_folder(tmp_path, monkeypatch):
    v = tmp_path / "Sinoptik" / "verzije" / "0.55.0"
    monkeypatch.setattr(storage, "__file__", str(v / "sinoptik" / "storage.py"))
    assert storage.app_dir() == tmp_path / "Sinoptik"               # sinoptik.ini and modeli\ beside the program
    monkeypatch.setattr(storage, "__file__", str(tmp_path / "Sinoptik" / "sinoptik" / "storage.py"))
    assert storage.app_dir() == tmp_path / "Sinoptik"
    assert update.install_root(v) == tmp_path / "Sinoptik"


# ---------------------------------------------------------------- running program: what the check says
def _m(v, schema=13, forced=False, back=False):
    return update.Manifest(v, schema, f"Sinoptik-{v}-portable-win64.zip", "0", 1, forced=forced, back=back)


def test_polite_or_forced():
    assert update.check(None, "0.54.0", 13, 13, m=_m("0.54.0")) is None
    assert update.check(None, "0.55.0", 13, 13, m=_m("0.54.0")) is None           # older, not going back
    n = update.check(None, "0.54.0", 13, 13, m=_m("0.55.0"))
    assert n.version == "0.55.0" and not n.forced                                 # next start is enough
    assert update.check(None, "0.54.0", 13, 13, m=_m("0.55.0", forced=True)).forced
    assert update.check(None, "0.54.0", 13, 13, m=_m("0.55.0", schema=14)).forced  # changes the database
    assert update.check(None, "0.55.0", 13, 13, m=_m("0.54.0", back=True)).forced
    n = update.check(None, "0.54.0", 13, 14, m=None)                              # another PC upgraded the database
    assert n.forced and n.version is None


# ---------------------------------------------------------------- the database refuses an older program
def test_newer_database_raises_a_clear_error(tmp_path):
    from sinoptik.db import SCHEMA_VERSION, CaseDB, NewerSchemaError
    p = tmp_path / "n.db"
    CaseDB(p).conn.close()
    c = storage.connect(p)
    c.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    c.commit()
    c.close()
    with pytest.raises(NewerSchemaError) as e:
        CaseDB(p)
    assert isinstance(e.value, storage.StorageError)
    assert (e.value.found, e.value.known) == (SCHEMA_VERSION + 1, SCHEMA_VERSION)
    assert "novijom verzijom" in str(e.value)


# ---------------------------------------------------------------- Qt: drafts, waiting, restart
@pytest.fixture(scope="module")
def protocols():
    from sinoptik.engine import load_all
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def windows(qapp, protocols, tmp_path):
    from PySide6.QtCore import QSettings
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    made = []

    def make(db, user):
        w = MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        made.append(w)
        return w
    yield make
    for w in made:
        w.dirty = False
        w.close()
        for f in w.findChildren(_ActivityFilter):
            qapp.removeEventFilter(f)


def _db(tmp_path, protocols):
    from sinoptik.db import CaseDB
    db = CaseDB(tmp_path / "c.db", protocols)
    users = {"pat": db.users.create("pat", "Dr Pat", "pathologist", "lozinka-1234", must_change=False),
             "teh": db.users.create("teh", "Teh", "technician", "lozinka-1234", must_change=False, lab="histo"),
             "admin": db.users.create("admin", "Admin", "admin", "lozinka-1234", must_change=False)}
    return db, users


def _no_boxes(monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: shown.append(a[2]) or 0))
    return shown


def test_draft_of_a_new_case_survives_the_restart(windows, protocols, tmp_path, monkeypatch):
    from sinoptik.ui import update_ui
    shown = _no_boxes(monkeypatch)
    db, users = _db(tmp_path, protocols)
    w = windows(db, users["pat"])
    w.f_case.setText("1234/26")
    w.f_pid.setText("PID-77")
    w.answers["gross_text"] = "Deo creva dužine 25 cm."
    w.dirty = True
    pid = w.f_protocol.currentData(0x0100)
    assert update_ui.keep_drafts(tmp_path, [w]) == 1 and not w.dirty
    w2 = windows(db, users["pat"])
    assert update_ui.restore_drafts(w2, tmp_path)
    assert (w2.f_case.text(), w2.f_pid.text(), w2.answers.get("gross_text")) == ("1234/26", "PID-77",
                                                                                "Deo creva dužine 25 cm.")
    assert w2.dirty and w2.case_id is None and w2.f_protocol.currentData(0x0100) == pid and shown
    assert not (tmp_path / update_ui.DRAFT_FILE).exists()           # used once


def test_draft_of_a_saved_case_reopens_that_case(windows, protocols, tmp_path, monkeypatch):
    from sinoptik.ui import update_ui
    shown = _no_boxes(monkeypatch)
    db, users = _db(tmp_path, protocols)
    w = windows(db, users["pat"])
    w.f_case.setText("2001/26")
    assert w.save("draft")
    cid = w.case_id
    w.answers["gross_text"] = "dopisano posle čuvanja"
    w.dirty = True
    update_ui.keep_drafts(tmp_path, [w])
    w.close()
    w2 = windows(db, users["pat"])
    update_ui.restore_drafts(w2, tmp_path)
    assert w2.case_id == cid and w2.answers["gross_text"] == "dopisano posle čuvanja" and w2.dirty
    assert "menjan" not in shown[0]


def test_another_users_draft_waits_for_its_owner(windows, protocols, tmp_path, monkeypatch):
    from sinoptik.ui import update_ui
    _no_boxes(monkeypatch)
    db, users = _db(tmp_path, protocols)
    w = windows(db, users["pat"])
    w.f_case.setText("3/26")
    w.dirty = True
    update_ui.keep_drafts(tmp_path, [w])
    other = windows(db, users["admin"])
    assert update_ui.restore_drafts(other, tmp_path) == []
    assert [d["user"] for d in update_ui.load_drafts(tmp_path)] == ["pat"]
    assert update_ui.keep_drafts(tmp_path, [other]) == 0             # nothing typed: the old draft stays
    assert update_ui.restore_drafts(windows(db, users["pat"]), tmp_path)


def test_technicians_makroskopija_window_is_drafted_too(qapp, protocols, tmp_path, monkeypatch):
    from sinoptik.ui import update_ui
    from sinoptik.ui.lab_window import LabWindow
    _no_boxes(monkeypatch)
    db, users = _db(tmp_path, protocols)
    board = LabWindow(db, users["teh"], standalone=True)
    board.show_grossing()
    g = board._gross_win
    g.f_case.setText("4321/26")
    g.answers["gross_text"] = "Makroskopski: tri komada tkiva."
    g.dirty = True
    assert update_ui.keep_drafts(tmp_path, update_ui._reporting_windows()) == 1
    assert update_ui.load_drafts(tmp_path)[0]["kind"] == "gross"
    g.close()
    board.close()
    board2 = LabWindow(db, users["teh"], standalone=True)
    assert update_ui.restore_drafts(board2, tmp_path)
    g2 = board2._gross_win
    assert g2.f_case.text() == "4321/26" and g2.answers["gross_text"].startswith("Makroskopski") and g2.dirty
    g2.dirty = False
    g2.close()
    board2.close()


def test_countdown_waits_for_dictation_and_for_windows_with_input(qapp, monkeypatch):
    from PySide6.QtWidgets import QDialog, QWidget
    from sinoptik.ui import update_ui

    class DictationBar(QWidget):
        state = "recording"

    bar = DictationBar()
    restarted = []

    class W:
        def restart(self):
            restarted.append(1)

    n = update_ui.ForcedUpdateNotice(W(), update.Notice("0.55.0", True, "test"), seconds=2)
    n.timer.stop()
    n.tick()
    n.tick()
    n.tick()
    assert n.remaining == 2 and "diktiranje" in n.text.text() and not restarted
    bar.state = "finishing"                                           # the final pass of the transcription
    n.tick()
    assert n.remaining == 2
    bar.state = "idle"
    n.tick()
    assert n.remaining == 1 and not restarted
    dlg = QDialog()
    dlg.setWindowTitle("Narudžbenica")
    monkeypatch.setattr(update_ui.QApplication, "activeModalWidget", staticmethod(lambda: dlg))
    n.tick()
    assert n.remaining == 0
    n.tick()
    assert "Narudžbenica" in n.text.text() and not restarted          # never closed by force
    from PySide6.QtWidgets import QMessageBox
    box = QMessageBox()
    monkeypatch.setattr(update_ui.QApplication, "activeModalWidget", staticmethod(lambda: box))
    assert update_ui.blocking_window() is None                        # a message holds no typed text
    monkeypatch.setattr(update_ui.QApplication, "activeModalWidget", staticmethod(lambda: None))
    n.tick()
    assert restarted == [1]
    bar.deleteLater()
    n.deleteLater()


def test_watcher_shows_polite_then_forced_and_restarts_with_drafts(windows, protocols, tmp_path, monkeypatch, qapp):
    from sinoptik.ui import update_ui
    db, users = _db(tmp_path, protocols)
    w = windows(db, users["pat"])
    w.f_case.setText("55/26")
    w.dirty = True
    folder = tmp_path / "azur"
    folder.mkdir()
    cfg = storage.Config(tmp_path / "c.db", source=tmp_path / "x.ini")
    monkeypatch.setattr(update, "update_folder", lambda c: folder)
    watcher = update_ui.UpdateWatcher(w, db, cfg, tmp_path, start=False)
    assert watcher.check() is None
    from sinoptik import __version__
    nxt = ".".join(str(x) for x in (update.vkey(__version__)[0], update.vkey(__version__)[1] + 1, 0))
    from sinoptik.db import SCHEMA_VERSION
    m = _m(nxt, SCHEMA_VERSION)
    update.write_manifest(folder, m)
    n = watcher.check()
    assert not n.forced and watcher.polite_widget is not None and watcher.forced_dialog is None
    m.forced = True
    update.write_manifest(folder, m)
    os.utime(folder / update.MANIFEST, ns=(1, 1))                       # a new stamp, as a new file would have
    n = watcher.check()
    assert n.forced and watcher.forced_dialog is not None and watcher.polite_widget is None
    watcher.forced_dialog.timer.stop()
    started = []
    assert watcher.restart(spawn=lambda: started.append(1) or True)
    assert started and not w.dirty
    assert update_ui.load_drafts(tmp_path)[0]["case_number"] == "55/26"
    qapp.processEvents()
    assert not w.isVisible()
    qapp.setQuitOnLastWindowClosed(True)


def test_run_with_progress_returns_the_result_or_the_error(qapp):
    from sinoptik.ui import update_ui

    def work(progress):
        progress(5, 10, "pola")
        return 42
    assert update_ui.run_with_progress(None, "Test", work) == 42

    def bad(progress):
        raise UpdateError("ne")
    with pytest.raises(UpdateError):
        update_ui.run_with_progress(None, "Test", bad)


def test_starter_installs_then_starts_the_new_version(qapp, pc, monkeypatch):
    from sinoptik import __version__
    from sinoptik.ui import update_ui
    # always newer than the running version (a fixed "0.99.0" stopped being newer once the program reached it)
    nxt = ".".join(str(x) for x in (update.vkey(__version__)[0], update.vkey(__version__)[1] + 1, 0))
    update.publish(make_zip(pc["tmp"], nxt, 14), pc["folder"])
    monkeypatch.setattr(update, "code_dir", lambda: pc["root"])
    monkeypatch.setattr(storage, "load_config", lambda d, argv=None: pc["cfg"])
    started = []
    monkeypatch.setattr(update, "spawn", lambda target, args, **kw: started.append((target, args)))
    monkeypatch.delenv(update.NO_HOP, raising=False)
    assert update_ui.starter(qapp, pc["tmp"], ["--x"]) == 0
    assert started == [(pc["root"] / "verzije" / nxt, ["--x"])]
    monkeypatch.setenv(update.NO_HOP, nxt)
    assert update_ui.starter(qapp, pc["tmp"], []) is None and len(started) == 1


def test_publish_option_is_administrator_only(windows, protocols, tmp_path):
    db, users = _db(tmp_path, protocols)
    assert windows(db, users["admin"]).a_publish.isVisible()
    assert not windows(db, users["pat"]).a_publish.isVisible()


# ---------------------------------------------------------------- one PC at a time upgrades the database
def _old_db(tmp_path, version):
    from sinoptik.db import CaseDB
    p = tmp_path / "shared" / "sinoptik.db"
    CaseDB(p).conn.close()
    c = storage.connect(p)
    c.execute(f"PRAGMA user_version = {version}")
    c.commit()
    c.close()
    return p


def test_second_pc_waits_in_the_queue_then_finds_the_upgrade_done(tmp_path, monkeypatch):
    import threading
    import time as _t
    from sinoptik import dblock
    from sinoptik.db import SCHEMA_VERSION, CaseDB
    p = _old_db(tmp_path, SCHEMA_VERSION - 1)
    other = dblock.UpgradeLock(p, "PC-GROSSING", beat_s=0.05).acquire()      # PC 1 is upgrading right now
    seen = []

    def wait(host, since, waited):
        seen.append(host)
        return True

    monkeypatch.setattr(dblock, "on_wait", wait)
    real_init = dblock.UpgradeLock.__init__

    def fast(self, *a, **kw):
        real_init(self, *a, **{**kw, "poll_s": 0.02})
    monkeypatch.setattr(dblock.UpgradeLock, "__init__", fast)

    def pc1_finishes():
        _t.sleep(0.3)
        c = storage.connect(p)
        c.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        c.commit()
        c.close()
        other.release()

    th = threading.Thread(target=pc1_finishes)
    th.start()
    backups = []
    monkeypatch.setattr(CaseDB, "backup", lambda self, tag: backups.append(tag))
    db = CaseDB(p)                                                             # PC 2
    th.join()
    assert seen and set(seen) == {"PC-GROSSING"}
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert backups == []                                 # no second backup and no second upgrade
    assert not dblock.lock_path(p).exists()


def test_heartbeat_keeps_a_long_upgrade_from_looking_stale(tmp_path):
    import time as _t
    from sinoptik import dblock
    p = tmp_path / "x.db"
    lock = dblock.UpgradeLock(p, "PC-A", beat_s=0.05).acquire()
    old = _t.time() - 1000
    os.utime(dblock.lock_path(p), (old, old))
    _t.sleep(0.25)
    h = dblock.holder(p)
    assert h["host"] == "PC-A" and h["age"] < 5                               # the stamp moved again
    lock.release()
    assert dblock.holder(p) is None


def test_stale_lock_of_a_switched_off_pc_is_taken_over(tmp_path):
    from sinoptik import dblock
    p = tmp_path / "x.db"
    dblock.lock_path(p).write_text('{"host": "PC-OFF", "since": "2026-11-27T10:00:00"}')
    old = os.path.getmtime(dblock.lock_path(p)) - dblock.STALE_S - 5
    os.utime(dblock.lock_path(p), (old, old))
    with dblock.UpgradeLock(p, "PC-B"):
        assert dblock.holder(p)["host"] == "PC-B"


def test_giving_up_the_wait_is_a_clear_error(tmp_path, monkeypatch):
    from sinoptik import dblock
    from sinoptik.db import SCHEMA_VERSION, CaseDB
    p = _old_db(tmp_path, SCHEMA_VERSION - 1)
    held = dblock.UpgradeLock(p, "PC-SERVER", beat_s=0.05).acquire()
    monkeypatch.setattr(dblock, "on_wait", lambda host, since, waited: False)   # the user pressed Odustani
    with pytest.raises(storage.StorageError, match="PC-SERVER"):
        CaseDB(p)
    held.release()


def test_current_database_takes_no_lock(tmp_path, monkeypatch):
    from sinoptik import dblock
    from sinoptik.db import CaseDB
    p = tmp_path / "c.db"
    CaseDB(p).conn.close()
    monkeypatch.setattr(dblock.UpgradeLock, "acquire", lambda self: pytest.fail("lock taken"))
    CaseDB(p).conn.close()


def test_publish_dialog_lists_which_pc_runs_which_version(tmp_path, protocols, qapp):
    from sinoptik import workplace
    from sinoptik.ui import update_ui
    db, users = _db(tmp_path, protocols)
    workplace.seen(db.conn, "0.54.0", 15, users["pat"], host="PC-PATOLOG")
    workplace.seen(db.conn, "0.53.0", 15, None, host="PC-LAB")
    workplace.set_state(db.conn, "čeka prelazak na 0.54.0 (prinudno)", host="PC-LAB")
    text = update_ui.pcs_text(db, "0.54.0")
    assert "PC-PATOLOG – 0.54.0" in text and "PC-LAB – 0.53.0" in text and "čeka prelazak" in text
    assert text.count("nije na objavljenoj verziji") == 1


def test_watcher_follows_the_live_refresh_tick(windows, protocols, tmp_path, monkeypatch):
    from sinoptik.ui import live as live_ui
    from sinoptik.ui import update_ui
    db, users = _db(tmp_path, protocols)
    w = windows(db, users["pat"])
    cfg = storage.Config(tmp_path / "c.db", source=tmp_path / "x.ini")
    watcher = update_ui.UpdateWatcher(w, db, cfg, tmp_path)
    assert watcher.live is live_ui.shared(db) and not watcher.timer.isActive()
    calls = []
    monkeypatch.setattr(update, "check", lambda *a, **k: calls.append(1))
    watcher.live.paced.emit()
    assert calls
