"""v0.156.1, findings CI1, CI3, TS1 and BP1 of the whole-code review (pregled-koda/pregled.md): the GitHub test set-up.

CI1  the tests install exactly the package versions the zip ships (one lock file, with check sums)
BP1  the zip is reproducible: every package and dependency pinned with SHA-256, the embeddable Python and the
     Tesseract model and licence pinned with SHA-256, Tesseract itself pinned to one Chocolatey version
CI3  actions pinned to a commit, least rights per job, an existing Release of another commit is never overwritten,
     Linux checks that every collected test ran exactly once, the smoke test checks the files and the database
TS1  a test run never reads or changes the real settings and folders of the PC it runs on
"""
import ast
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PORTABLE = ROOT / "tools" / "portable"
WORKFLOWS = ROOT / ".github" / "workflows"
LINUX = (WORKFLOWS / "linux.yml").read_text(encoding="utf-8")
WINDOWS = (WORKFLOWS / "windows.yml").read_text(encoding="utf-8")
BUILD = (PORTABLE / "build_portable.py").read_text(encoding="utf-8")

sys.path.insert(0, str(ROOT / "tools" / "ci"))
import check_lock  # noqa: E402


def _assigned(name: str):
    """The literal value of a top-level assignment in build_portable.py (read, not imported)."""
    for node in ast.parse(BUILD).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} nije u build_portable.py")


def _pins(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if "==" in line and not line.startswith("-"):
            name, version = line.split("==", 1)
            out[check_lock.norm(name)] = version.strip()
    return out


# ---------------------------------------------------------------- CI1, BP1: one lock file
def test_lock_has_every_pinned_package_at_the_same_version():
    pins = _pins(PORTABLE / "requirements.txt")
    lock = {n: v for n, v, _m in check_lock.entries(PORTABLE / "requirements-lock.txt")}
    assert len(pins) >= 25 and "pyside6-essentials" in pins
    wrong = {n: (v, lock.get(n)) for n, v in pins.items() if lock.get(n) != v}
    assert not wrong, f"requirements-lock.txt nije obnovljen posle promene requirements.txt: {wrong}"
    assert "pyside6" not in lock and "pyside6-addons" not in lock       # only the Essentials, as in the zip


def test_every_package_of_the_lock_has_check_sums():
    text = (PORTABLE / "requirements-lock.txt").read_text(encoding="utf-8")
    blocks = re.split(r"\n(?=[A-Za-z0-9])", text.split("\n", 2)[2] if text.startswith("#") else text)
    packages = [b for b in blocks if "==" in b.split("\n", 1)[0]]
    assert len(packages) == len(check_lock.entries(PORTABLE / "requirements-lock.txt")) >= 40
    for b in packages:
        hashes = re.findall(r"--hash=sha256:([0-9a-f]{64})\b", b)
        assert hashes, f"bez kontrolnog zbira: {b.splitlines()[0]}"


def test_lock_reader_and_markers(tmp_path):
    lines = ["# x", "colorama==0.4.6 ; sys_platform == 'win32' \\", "    --hash=sha256:" + "a" * 64,
             "PySide6_Essentials==6.12.0 \\", "    --hash=sha256:" + "b" * 64, "    # via -r x"]
    p = tmp_path / "lock.txt"
    p.write_text("\n".join(lines), encoding="utf-8")
    assert check_lock.entries(p) == [("colorama", "0.4.6", "sys_platform == 'win32'"),
                                     ("pyside6-essentials", "6.12.0", None)]
    assert check_lock.applies(None) and check_lock.applies("sys_platform == 'win32'") == (sys.platform == "win32")


def test_tests_and_zip_install_the_lock_with_check_sums():
    for wf in (LINUX, WINDOWS):
        assert "--require-hashes -r tools/portable/requirements-lock.txt" in wf
        assert "python tools/ci/check_lock.py" in wf                   # and the versions checked after pytest
        assert "-r requirements.txt" not in wf                         # no longer the open-ended versions
    assert WINDOWS.count("--require-hashes -r tools/portable/requirements-lock.txt") == 2   # tests + zip job
    assert '"--require-hashes", "-r", str(LOCK_FILE)' in BUILD
    root = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "-r tools/portable/requirements.txt" in root
    assert set(_pins(ROOT / "requirements.txt")) == set()               # no versions of its own


def test_python_of_the_tests_is_the_embeddable_python_of_the_zip():
    versions = {re.search(r'PYTHON_VERSION: "([0-9.]+)"', wf).group(1) for wf in (LINUX, WINDOWS)}
    assert len(versions) == 1
    embed = _assigned("EMBED_SHA256")
    (v,) = versions
    assert v in embed and v.count(".") == 2, (v, embed)
    assert all(re.fullmatch(r"[0-9a-f]{64}", s) for s in embed.values()), embed


def test_tesseract_model_licence_and_program_are_pinned():
    for name in ("TESSDATA", "TESS_LICENSE"):
        url, sha, size = _assigned(name)
        assert "/main/" not in url and url.startswith("https://raw.githubusercontent.com/tesseract-ocr/"), url
        assert re.fullmatch(r"[0-9a-f]{64}", sha) and size > 1000
    assert re.search(r'TESSERACT_CHOCO: "\d+\.\d+\.\d+\.\d+"', WINDOWS)
    chocos = re.findall(r"choco install tesseract[^\n]*", WINDOWS)
    assert len(chocos) == 2 and all("--version $env:TESSERACT_CHOCO" in c for c in chocos)


def test_build_checks_every_download(tmp_path, monkeypatch):
    sys.path.insert(0, str(PORTABLE))
    import build_portable as B
    with pytest.raises(SystemExit, match="nije na spisku"):
        B.embed_sha256("3.99.1")
    bad = tmp_path / "python-3.14.11-embed-amd64.zip"
    bad.write_bytes(b"not python")
    with pytest.raises(SystemExit, match="kontrolni zbir"):
        B.get_embed_zip("3.14.11", str(bad), tmp_path)
    calls = []
    monkeypatch.setattr(B.preuzimanje, "download_checked", lambda url, dest, sha, size=None: calls.append(
        (url, sha, size)) or dest)
    B._download(B.TESSDATA, tmp_path / "eng.traineddata")
    B.get_embed_zip("3.14.11", None, tmp_path / "cache")
    assert calls == [B.TESSDATA, (B.EMBED_URL.format(v="3.14.11"), B.EMBED_SHA256["3.14.11"], None)]


# ---------------------------------------------------------------- CI3
def test_actions_are_pinned_to_a_commit():
    for wf in (LINUX, WINDOWS):
        uses = re.findall(r"uses:\s*(\S+)", wf)
        assert uses
        for u in uses:
            assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", u), u


def test_only_the_release_job_may_write():
    top = WINDOWS.split("\njobs:", 1)[0]
    assert re.search(r"\npermissions:\n  contents: read\n", top) and "write" not in top
    assert WINDOWS.count("contents: write") == 1
    release_job = WINDOWS.split("\n  test-and-portable:", 1)[1]
    assert "contents: write" in release_job.split("steps:", 1)[0]
    assert "permissions:\n  contents: read" in LINUX


def test_release_of_an_existing_version_from_another_commit_is_refused():
    step = WINDOWS.split("GitHub Release v<verzija>", 1)[1]
    guard = step.index('if [ "$na" != "$GITHUB_SHA" ]')
    assert step.index('gh api "repos/$GITHUB_REPOSITORY/commits/$tag"') < guard < step.index("gh release upload")
    assert "exit 1" in step[guard:step.index("gh release upload")]


def test_linux_checks_that_every_collected_test_ran_once():
    assert "python tools/ci/check_shards.py prikupljeni-testovi.txt test-results.xml test-results-serial.xml" in LINUX
    assert "--collect-only -q" in LINUX and "test-results.xml:97" not in LINUX


def test_smoke_test_checks_every_shipped_file_and_the_encrypted_database():
    smoke = (PORTABLE / "smoke_test.py").read_text(encoding="utf-8")
    assert "build_portable.APP_FILES" in smoke and "build_portable.PORTABLE_FILES" in smoke
    for needed in ("CaseDB(path, key=key)", "SO.open_orders(db.conn)", "storage.connect(p, key, readonly=True)",
                   "localhost", "storage.verify(p, key)"):
        assert needed in smoke, needed


# ---------------------------------------------------------------- TS1
def test_settings_and_folders_of_the_pc_are_not_used(tmp_path, tmp_path_factory):
    from PySide6.QtCore import QSettings, QStandardPaths
    from sinoptik import storage
    temp = tmp_path_factory.getbasetemp()
    for name in ("APPDATA", "LOCALAPPDATA", "PROGRAMDATA"):
        assert Path(os.environ[name]).is_relative_to(temp) and Path(os.environ[name]).is_dir(), name
    assert storage.machine_dir().is_relative_to(temp)
    assert list(tmp_path.iterdir()) == []                          # the test's own folder stays empty
    s = QSettings("IOV", "Sinoptik")
    assert s.format() == QSettings.Format.IniFormat and Path(s.fileName()).is_relative_to(temp), s.fileName()
    s.setValue("proba", "1")
    s.sync()
    assert Path(s.fileName()).is_file()
    assert Path(QSettings().fileName()).is_relative_to(temp)
    assert Path(QSettings(QSettings.Scope.SystemScope, "IOV", "Sinoptik").fileName()).is_relative_to(temp)
    own = QSettings(str(tmp_path / "own.ini"), QSettings.IniFormat)     # a test's own file stays its own
    assert Path(own.fileName()) == tmp_path / "own.ini"
    assert QStandardPaths.isTestModeEnabled()


def test_each_test_starts_with_empty_settings():
    from PySide6.QtCore import QSettings
    assert QSettings("IOV", "Sinoptik").value("proba") is None       # not left by the test above
    assert QSettings("IOV", "Sinoptik").allKeys() == []


# ---------------------------------------------------------------- the cleanup after a test (Windows part 3, v0.156.1)
def test_a_windows_queued_calls_run_before_it_is_put_away():
    """A call a window queued with QTimer.singleShot(0, …) runs in the cleanup after its test, while the window
    exists, also when no window is old enough to be deleted yet; it never waits for a later test."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import conftest
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QWidget
    app = QApplication.instance() or QApplication([])
    win = QWidget()
    win.show()
    ran = []
    QTimer.singleShot(0, lambda: ran.append(win.isVisible()))
    conftest._delete_windows_left_open(app)
    assert ran == [True]                              # ran, and before the window was hidden
    assert win.isHidden()
