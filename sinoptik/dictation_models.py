"""Per-user dictation models: versioned packages between the strong machine and the dictation PCs (v0.51).

Bojan, 27 Nov 2026: dictation runs on the ordinary PCs, training on a second strong PC, „with direct export of
learned to first one”. The strong machine (dictation_train.py) writes every adopted model of a user as a package in
the model folder on the server (default <folder of the database>\\diktat_modeli):

    diktat_modeli\\<user>\\current.json         {"version": 3, "previous": 2}
    diktat_modeli\\<user>\\v0003\\manifest.json  user, version, base, error rates, sha256 of every file
    diktat_modeli\\<user>\\v0003\\model\\         CTranslate2 Whisper (faster-whisper loads it; ~1.6 GB int8)
    diktat_modeli\\<user>\\v0003\\adapter\\       the LoRA adapter the next round continues from (~60 MB)

A dictation PC copies the current version of the signed-in user to %LOCALAPPDATA%\\Sinoptik\\diktat_modeli (sync),
checks every checksum, and the final pass of the dictation uses it; without one the user dictates on the base model.
A PC that cannot reach the folder gets the package as one file (export_package / import_package, USB).

faster-whisper (CTranslate2) cannot load a LoRA adapter at run time, so each package carries a merged model; the
previous version is kept for a one-step return (rollback). No Qt, no torch.

v0.59: the department model („Model odeljenja”, trained on the pooled audio of all users) is a package like any
other, under the reserved name DEPARTMENT (folder diktat_modeli\\@odeljenje; '@' never comes out of safe_name, so no
user's folder can be the same). At sign-in choose_for() picks the model of the final pass: the personal model if
it exists and tested better than the department model on the user's own test set, else the department model if
it exists (and is switched on), else the base model.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

FORMAT = 1
MANIFEST = "manifest.json"
CURRENT = "current.json"
OK_MARK = ".provereno"                     # local copy whose checksums were verified
PACKAGE_EXT = ".sinoptik-model"            # export file (zip, stored)
KEEP_LOCAL = 2                             # current + previous on a dictation PC


DEPARTMENT = "@odeljenje"                 # the department model's name in packages, rounds and dictation_models
PERSONAL, DEPT, BASE = "personal", "department", "base"


class PackageError(Exception):
    pass


def safe_name(username: str) -> str:
    if username == DEPARTMENT:
        return DEPARTMENT
    name = re.sub(r"[^A-Za-z0-9._-]", "_", username or "_") or "_"
    if name != (username or ""):
        # DA2: „mića” and „miša” both gave „mi_a” and shared one folder; a name with letters replaced now carries a
        # short fingerprint of the full user name (plain ASCII names keep the folder they have)
        name += "-" + hashlib.sha256((username or "").encode("utf-8")).hexdigest()[:8]
    return name


def version_dir(root: Path, username: str, version: int) -> Path:
    return Path(root) / safe_name(username) / f"v{int(version):04d}"


def local_root() -> Path:
    from .dictation_learn import local_dir
    return local_dir() / "diktat_modeli"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file() and p.name not in (MANIFEST, OK_MARK))


def read_json(path: Path) -> dict | None:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------- writing (strong machine)
def write_package(root: Path, username: str, version: int, model_src: Path, adapter_src: Path | None = None,
                  info: dict | None = None) -> Path:
    """Copies the model (and adapter) into a new version folder, writes the manifest with checksums last.
    Does not make it current (adopt)."""
    dst = version_dir(root, username, version)
    if dst.exists():
        raise PackageError(f"verzija {version} već postoji: {dst}")
    tmp = dst.with_name(dst.name + ".pisanje")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(model_src, tmp / "model")
    if adapter_src and Path(adapter_src).is_dir():
        shutil.copytree(adapter_src, tmp / "adapter")
    files = {p.relative_to(tmp).as_posix(): sha256(p) for p in _files(tmp)}
    manifest = {"format": FORMAT, "username": username, "version": int(version),
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "bytes": sum((tmp / f).stat().st_size for f in files), "files": files, **(info or {})}
    _write_json(tmp / MANIFEST, manifest)
    os.replace(tmp, dst)
    return dst


def current(root: Path, username: str) -> dict:
    return read_json(Path(root) / safe_name(username) / CURRENT) or {}


def adopt(root: Path, username: str, version: int) -> dict:
    """Makes the version current; the one before becomes the previous (kept), older ones are removed."""
    user_dir = Path(root) / safe_name(username)
    if not (version_dir(root, username, version) / MANIFEST).is_file():
        raise PackageError(f"nema paketa verzije {version}")
    old = current(root, username).get("version")
    state = {"version": int(version), "previous": int(old) if old and int(old) != int(version) else None,
             "changed_at": datetime.now().isoformat(timespec="seconds")}
    _write_json(user_dir / CURRENT, state)
    keep = {state["version"], state["previous"]}
    for p in user_dir.glob("v[0-9][0-9][0-9][0-9]"):
        if p.is_dir() and int(p.name[1:]) not in keep and int(p.name[1:]) < state["version"]:
            shutil.rmtree(p, ignore_errors=True)
    return state


def rollback(root: Path, username: str) -> dict:
    """One step back: the previous version becomes current again (the newer one stays until the next round)."""
    st = current(root, username)
    prev = st.get("previous")
    if not prev or not (version_dir(root, username, prev) / MANIFEST).is_file():
        raise PackageError("Nema prethodne verzije modela za ovog korisnika.")
    state = {"version": int(prev), "previous": None, "rolled_back_from": st.get("version"),
             "changed_at": datetime.now().isoformat(timespec="seconds")}
    _write_json(Path(root) / safe_name(username) / CURRENT, state)
    return state


def reset_to_base(root: Path, username: str) -> None:
    """The user dictates on the base model again (packages stay on the server)."""
    p = Path(root) / safe_name(username) / CURRENT
    if p.is_file():
        _write_json(p, {"version": None, "previous": current(root, username).get("version"),
                        "changed_at": datetime.now().isoformat(timespec="seconds")})


def next_version(root: Path, username: str) -> int:
    user_dir = Path(root) / safe_name(username)
    nums = [int(p.name[1:5]) for p in user_dir.glob("v[0-9][0-9][0-9][0-9]*")] if user_dir.is_dir() else []
    return max(nums, default=0) + 1


# ---------------------------------------------------------------- checking
def verify(folder: Path) -> dict:
    """The manifest, if every file it lists is there with the same checksum; PackageError otherwise."""
    m = read_json(Path(folder) / MANIFEST)
    if not m or m.get("format") != FORMAT or not m.get("files"):
        raise PackageError(f"neispravan paket (nema manifest.json): {folder}")
    for rel, digest in m["files"].items():
        if rel.startswith("adapter/") and not (Path(folder) / "adapter").is_dir():
            continue                                     # a dictation PC's copy: the adapter is for training only
        p = Path(folder) / rel
        if not p.is_file():
            raise PackageError(f"nedostaje {rel}")
        if sha256(p) != digest:
            raise PackageError(f"kontrolni zbir se ne slaže: {rel}")
    if not (Path(folder) / "model" / "model.bin").is_file():
        raise PackageError("u paketu nema modela (model/model.bin)")
    return m


# ---------------------------------------------------------------- dictation PC
def _local_current(username: str) -> dict:
    return read_json(local_root() / safe_name(username) / CURRENT) or {}


def local_model(username: str) -> Path | None:
    """The verified local model folder of the user's current version, or None (base model)."""
    st = _local_current(username)
    v = st.get("version")
    if not v:
        return None
    d = version_dir(local_root(), username, v)
    return d / "model" if (d / OK_MARK).is_file() and (d / "model" / "model.bin").is_file() else None


def _install_local(src: Path, username: str, version: int) -> Path:
    dst = version_dir(local_root(), username, version)
    if (dst / OK_MARK).is_file():
        return dst
    tmp = dst.with_name(dst.name + ".kopiranje")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, tmp, ignore=shutil.ignore_patterns("adapter", OK_MARK))
    m = verify(tmp)
    if m.get("username") != username or int(m.get("version") or 0) != int(version):
        shutil.rmtree(tmp, ignore_errors=True)
        raise PackageError("paket pripada drugom korisniku ili verziji")
    (tmp / OK_MARK).write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
    shutil.rmtree(dst, ignore_errors=True)
    os.replace(tmp, dst)
    return dst


def _set_local_current(username: str, version: int | None) -> None:
    d = local_root() / safe_name(username)
    d.mkdir(parents=True, exist_ok=True)
    _write_json(d / CURRENT, {"version": version, "changed_at": datetime.now().isoformat(timespec="seconds")})
    keep = sorted((int(p.name[1:]) for p in d.glob("v[0-9][0-9][0-9][0-9]") if p.is_dir()), reverse=True)
    keep = [k for k in keep if k != version][:KEEP_LOCAL - 1] + ([version] if version else [])
    for p in d.glob("v[0-9][0-9][0-9][0-9]*"):
        if p.is_dir() and (not p.name[1:].isdigit() or int(p.name[1:]) not in keep):
            shutil.rmtree(p, ignore_errors=True)


def sync(root: Path | None, username: str) -> tuple[Path | None, str]:
    """Brings the user's current version from the server folder to this PC (copies only what is new) and returns
    (model folder or None for the base model, message). Without the server folder the local copy stays in use."""
    if not username:
        return None, ""
    what = "model odeljenja" if username == DEPARTMENT else "lični model"
    st = current(root, username) if root else {}
    if root is None or not (Path(root) / safe_name(username)).is_dir():
        local = local_model(username)
        return local, (f"{what} (lokalna kopija)" if local else "")
    v = st.get("version")
    if not v:
        if _local_current(username).get("version"):
            _set_local_current(username, None)
        return None, "osnovni model"
    try:
        _install_local(version_dir(root, username, v), username, v)
    except (OSError, PackageError) as e:
        local = local_model(username)
        return local, f"novi {what} nije preuzet ({e})"
    _set_local_current(username, v)
    return local_model(username), f"{what} v{v}"


# ---------------------------------------------------------------- which model a user dictates on (v0.59)
def choose(personal: int | None, department: int | None, dept_on: bool, comparison: dict | None) -> str:
    """PERSONAL if the user has a personal model and the last comparison on the user's own test set (made with these
    very versions) found it better than the department model; else DEPT if a department model exists and is on;
    else PERSONAL if there is one; else BASE. A new user without a test set starts on the department model."""
    if not dept_on or not department:
        return PERSONAL if personal else BASE
    if not personal:
        return DEPT
    c = comparison or {}
    p, d = c.get("personal"), c.get("dept")
    if (c.get("personal_version") == personal and c.get("dept_version") == department and p is not None
            and d is not None and p < d):
        return PERSONAL
    return DEPT


def _version_seen(root: Path | None, username: str) -> int | None:
    """The current version as the server folder has it, or this PC's verified copy when the folder is out of reach
    (same rule as sync)."""
    if root is not None and (Path(root) / safe_name(username)).is_dir():
        return current(root, username).get("version")
    return _local_current(username).get("version") if local_model(username) else None


def choose_for(conn, root: Path | None, username: str) -> tuple[str, int | None]:
    """(PERSONAL | DEPT | BASE, version) of the final pass for the signed-in user."""
    from . import dictation_learn as dl
    if not username:
        return BASE, None
    personal = _version_seen(root, username)
    try:
        on = dl.department_enabled(conn)
        comp = (dl.dept_eval(conn).get("users") or {}).get(username)
    except Exception:                                        # noqa: BLE001 (older database)
        on, comp = False, None
    department = _version_seen(root, DEPARTMENT) if on else None
    kind = choose(personal, department, on, comp)
    return kind, personal if kind == PERSONAL else department if kind == DEPT else None


def owner(kind: str, username: str) -> str | None:
    """The package name for a choice: the user's own, the department's, or None for the base model."""
    return username if kind == PERSONAL else DEPARTMENT if kind == DEPT else None


def label(kind: str, version: int | None = None) -> str:
    v = f" v{version}" if version else ""
    return f"lični model{v}" if kind == PERSONAL else f"model odeljenja{v}" if kind == DEPT else "osnovni model"


def needs_copy(root: Path | None, username: str) -> bool:
    """Whether sync would copy a new version (to run it in the background with a message)."""
    if not root or not username:
        return False
    v = current(root, username).get("version")
    return bool(v) and not (version_dir(local_root(), username, v) / OK_MARK).is_file()


# ---------------------------------------------------------------- USB
def export_package(root: Path, username: str, target: Path, version: int | None = None) -> Path:
    """One file with the user's current (or given) version, for a PC that cannot reach the model folder."""
    v = version or current(root, username).get("version")
    if not v:
        raise PackageError("Model odeljenja još ne postoji." if username == DEPARTMENT else
                           "Korisnik još nema lični model.")
    src = version_dir(root, username, v)
    verify(src)
    target = Path(target)
    if target.suffix != PACKAGE_EXT:
        target = target.with_name(target.name + PACKAGE_EXT)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as z:
        for p in [src / MANIFEST, *_files(src)]:
            rel = p.relative_to(src).as_posix()
            if rel.startswith("adapter/"):
                continue                                 # the adapter is for training only
            z.write(p, rel)
    os.replace(tmp, target)
    return target


def import_package(path: Path) -> dict:
    """Installs an exported package on this PC as the current model of its user (checked); returns the manifest."""
    import tempfile
    path = Path(path)
    with tempfile.TemporaryDirectory(dir=local_root().parent if local_root().parent.is_dir() else None) as t:
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                if name.startswith(("/", "\\")) or ".." in Path(name).parts:
                    raise PackageError("neispravan paket")
            z.extractall(t)
        m = verify(Path(t))
        username, v = m["username"], int(m["version"])
        _install_local(Path(t), username, v)
    _set_local_current(username, v)
    return m


# ---------------------------------------------------------------- the database's record
def record_adopted(conn, username: str, version: int, manifest: dict) -> None:
    with conn:
        conn.execute("UPDATE dictation_models SET status='previous' WHERE username=? AND status='current'",
                     (username,))
        conn.execute("UPDATE dictation_models SET status='retired' WHERE username=? AND status='previous' AND"
                     " version<>(SELECT MAX(version) FROM dictation_models WHERE username=? AND status='previous')",
                     (username, username))
        conn.execute("INSERT OR REPLACE INTO dictation_models (username, version, created_at, base, wer, status,"
                     " sha256, bytes) VALUES (?,?,?,?,?,?,?,?)",
                     (username, version, manifest.get("created_at") or datetime.now().isoformat(timespec="seconds"),
                      manifest.get("base"), manifest.get("wer"), "current",
                      hashlib.sha256(json.dumps(manifest.get("files", {}), sort_keys=True).encode()).hexdigest(),
                      manifest.get("bytes")))


def record_rollback(conn, username: str, state: dict) -> None:
    with conn:
        conn.execute("UPDATE dictation_models SET status='retired' WHERE username=? AND status='current'", (username,))
        if state.get("version"):
            conn.execute("UPDATE dictation_models SET status='current' WHERE username=? AND version=?",
                         (username, state["version"]))
