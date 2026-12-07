"""Automatic update of every PC from one published version (v0.54).

Publishing (Administrator, "Podešavanja → Objavi verziju…"): the portable zip of a version is checked (all files
readable, it is a Sinoptik portable build, version and database schema read from inside it), copied into the
update folder on the server share and checked again there (SHA-256 of the copy), and only then the manifest
``objava.json`` is replaced in one step. Older zips are removed; the current and the previous one stay, so the
Administrator can go back while the database has not been upgraded by the newer version.

    <update folder>\\objava.json                          version, schema, file, sha256, size, forced, date, ...
    <update folder>\\Sinoptik-0.54.0-portable-win64.zip
    <update folder>\\Sinoptik-0.53.0-portable-win64.zip    the previous one (going back)

The update folder is ``azuriranje`` beside the database (when the database is set up in sinoptik.ini), or
``[azuriranje] folder = ...`` in sinoptik.ini. A PC with only a local database gets no updates.

Every PC (the starter, the first step of main.py): when the published version is newer than the running one, it is
installed locally without administrator rights and without internet:

    <program folder>\\                    the folder the user has today (shortcut, Sinoptik.bat) = base version
    <program folder>\\verzije\\0.54.0\\     each installed version, complete (python, sinoptik, protocols, ...)
    <program folder>\\verzije\\trenutna.txt   the version to start; replaced in one step after a complete install
    <program folder>\\verzije\\prethodna.txt  the version that ran before (kept on disk for going back)

The zip is copied into ``verzije\\_preuzimanje`` (``.part`` until complete), size and SHA-256 are checked, it is
unpacked into ``verzije\\<version>.part``, the files are checked, a marker ``.instalirano`` is written and the
folder renamed to ``verzije\\<version>``. Only then the pointer changes. An interrupted copy or unpacking leaves only
``.part`` names, which the next start throws away. Models (``modeli\\``), sinoptik.ini, the dictation word list and
the local indexes in %LOCALAPPDATA% are never touched: they stay in the program folder, which storage.app_dir()
returns also for a version inside ``verzije``.

Every program that runs (main.py) starts the version the pointer names, so Sinoptik.bat, the scheduled backup
task and every other starter keep working unchanged.

Two-part install (v0.122.x, finding 9 of the speed review): between versions only the program itself changes
(sinoptik\\, protocols\\, about 26 MB); python\\ and tesseract\\ (the "runtime", about 765 MB) stay the same. The
runtime is unpacked once per PC into

    <program folder>\\verzije\\_runtime\\<key>\\       python\\, tesseract\\ and .runtime_ok (the list of files and sizes)

where <key> is a hash over the name, CRC and size of every runtime file in the zip except the .pyc and RECORD files (read
from the zip's own directory, no unpacking). Each version folder then gets ordinary python\\ and tesseract\\
folders whose files are hard links to that one copy (no file data written, no administrator rights; a link
survives moving the program folder, and deleting a version folder removes only its own links); the .pyc files are
unpacked per version (with pip's RECORD lists, which change every build), so Python never writes into the shared
copy. Before every reuse the runtime is checked
against its list (every file there, same size); a runtime that fails is unpacked again. Where links are not
possible (not NTFS, link limit, ...) the version is unpacked in full as before. To every older starter a linked
version looks exactly like a complete folder. Cleanup removes a runtime only when no kept version uses it.

A running version also installs a newly published (not forced) version ahead, in the background at low priority,
so the next start only switches (install_ahead; sinoptik/ui/update_ui.py starts it).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

VERSIONS_DIR = "verzije"
POINTER = "trenutna.txt"
PREVIOUS = "prethodna.txt"
MARK = ".instalirano"
LOCK = ".instalacija_u_toku"
MANIFEST = "objava.json"
DEFAULT_FOLDER = "azuriranje"
DOWNLOAD_DIR = "_preuzimanje"
TRASH_PREFIX = "_brisanje_"
PART = ".part"
RUNTIME_DIR = "_runtime"                       # verzije\\_runtime\\<key>\\ – python\\ and tesseract\\ shared by versions
RUNTIME_TOPS = ("python", "tesseract")
RUNTIME_MARK = ".runtime_ok"
CHUNK = 1 << 20
LOCK_STALE_S = 15 * 60
NO_HOP = "SINOPTIK_POKRENUTA_VERZIJA"          # set for a program the starter started: it does not start another
ZIP_NAME = "Sinoptik-{v}-portable-win64.zip"
ZIP_FOLDER = "BRPIS/"       # folder inside the zip (Sinoptik/ in older zips); found by content, so any name works
ZIP_RE = re.compile(r"^Sinoptik-[\w.]+-portable-win64\.zip$", re.I)
# Never part of an update: models stay where the workplace needs them, local settings and files stay.
SKIP_TOP = {"modeli", VERSIONS_DIR, "sinoptik.ini", "diktiranje_recnik.txt", "diktiranje_uzorci", "build", "dist"}
REQUIRED = ("main.py", "sinoptik/__init__.py", "sinoptik/db.py", "protocols", "python/pythonw.exe",
            "python/python.exe")

Progress = Callable[[int, int, str], None]          # (done, total, what) – total 0 = unknown


class UpdateError(Exception):
    pass


class UpdateCancelled(UpdateError):
    """The background install was stopped (the program ends or restarts); nothing half-installed stays."""


def _noop(_done: int, _total: int, _what: str) -> None:
    pass


# ---------------------------------------------------------------- versions
def vkey(version: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", str(version or ""))
    if not parts:
        raise UpdateError(f"Neispravna oznaka verzije: {version!r}")
    return tuple(int(p) for p in parts[:4]) + (0,) * (3 - min(3, len(parts)))


def newer(a: str, b: str) -> bool:
    return vkey(a) > vkey(b)


def code_dir() -> Path:
    """The folder of the running version (main.py, sinoptik\\, python\\)."""
    return Path(__file__).resolve().parents[1]


def install_root(code: Path) -> Path:
    """The program folder the user has: for verzije\\<v>\\ its parent's parent, otherwise the folder itself."""
    code = Path(code)
    return code.parent.parent if code.parent.name.lower() == VERSIONS_DIR else code


def is_portable(code: Path) -> bool:
    """Updates only for the portable build (its own Python), not for a source checkout or the .exe build."""
    return (Path(code) / "python" / "pythonw.exe").is_file() and (Path(code) / "main.py").is_file()


def folder_version(code: Path) -> str | None:
    try:
        text = (Path(code) / "sinoptik" / "__init__.py").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = re.search(r"""__version__\s*=\s*["']([^"']+)["']""", text)
    return m.group(1) if m else None


def folder_schema(code: Path) -> int | None:
    try:
        text = (Path(code) / "sinoptik" / "db.py").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = re.search(r"^SCHEMA_VERSION\s*=\s*(\d+)", text, re.M)
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------- manifest
@dataclass
class Release:
    version: str
    schema: int
    file: str
    sha256: str
    size: int


@dataclass
class Manifest:
    version: str
    schema: int
    file: str
    sha256: str
    size: int
    forced: bool = False
    back: bool = False                   # going back to an older version: every PC follows it down
    date: str = ""
    by: str = ""
    host: str = ""
    previous: Release | None = None
    extra: dict = field(default_factory=dict)

    def release(self) -> Release:
        return Release(self.version, self.schema, self.file, self.sha256, self.size)

    def to_json(self) -> str:
        d = asdict(self)
        d.pop("extra")
        d.update(self.extra)
        d["format"] = 1
        return json.dumps(d, ensure_ascii=False, indent=1)

    @classmethod
    def from_dict(cls, d: dict) -> Manifest:
        try:
            prev = d.get("previous")
            known = {"version", "schema", "file", "sha256", "size", "forced", "back", "date", "by", "host",
                     "previous", "format"}
            m = cls(str(d["version"]), int(d["schema"]), str(d["file"]), str(d["sha256"]).lower(), int(d["size"]),
                    bool(d.get("forced")), bool(d.get("back")), str(d.get("date", "")), str(d.get("by", "")),
                    str(d.get("host", "")),
                    Release(str(prev["version"]), int(prev["schema"]), str(prev["file"]), str(prev["sha256"]).lower(),
                            int(prev["size"])) if prev else None,
                    {k: v for k, v in d.items() if k not in known})
        except (KeyError, TypeError, ValueError) as e:
            raise UpdateError(f"Objava nove verzije nije ispravna ({e}).") from None
        vkey(m.version)
        if "/" in m.file or "\\" in m.file or not ZIP_RE.match(m.file):
            raise UpdateError(f"Objava nove verzije navodi neispravan fajl: {m.file!r}")
        return m


def update_folder(cfg) -> Path | None:
    """Where the published versions are: [azuriranje] folder in sinoptik.ini, else azuriranje beside the database
    (when the database was set up in sinoptik.ini or is on a share); None for a PC with only a local database."""
    from . import storage
    v = (storage.ini_value("azuriranje", "folder") or "").strip()
    if v:
        return Path(os.path.expandvars(v))
    if cfg is not None and (cfg.source is not None or cfg.shared):
        return Path(cfg.db_path).parent / DEFAULT_FOLDER
    return None


def read_manifest(folder: Path | None) -> Manifest | None:
    """None when nothing is published (or the folder cannot be seen); UpdateError when the file is unreadable."""
    if folder is None:
        return None
    p = Path(folder) / MANIFEST
    try:
        if not p.is_file():
            return None
        text = p.read_text(encoding="utf-8")
    except OSError as e:
        raise UpdateError(f"Objava nove verzije nije čitljiva: {e}") from None
    try:
        d = json.loads(text)
    except ValueError:
        raise UpdateError("Objava nove verzije nije cela (fajl se možda upravo menja).") from None
    if not isinstance(d, dict):
        raise UpdateError("Objava nove verzije nije ispravna.")
    return Manifest.from_dict(d)


def write_manifest(folder: Path, m: Manifest, host: str = "") -> None:
    tmp = Path(folder) / f"{MANIFEST}.{re.sub(r'[^A-Za-z0-9_-]', '_', host) or 'pc'}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(m.to_json())
        fh.flush()
        os.fsync(fh.fileno())
    replace_retry(tmp, Path(folder) / MANIFEST)


# ---------------------------------------------------------------- files
def sha256_file(path: Path, progress: Progress = _noop, what: str = "Provera") -> str:
    h = hashlib.sha256()
    total = Path(path).stat().st_size
    done = 0
    with open(path, "rb") as fh:
        while True:
            b = fh.read(CHUNK)
            if not b:
                break
            h.update(b)
            done += len(b)
            progress(done, total, what)
    return h.hexdigest()


def copy_file(src: Path, dst: Path, progress: Progress = _noop, what: str = "Kopiranje") -> None:
    total = Path(src).stat().st_size
    done = 0
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        while True:
            b = fi.read(CHUNK)
            if not b:
                break
            fo.write(b)
            done += len(b)
            progress(done, total, what)
        fo.flush()
        os.fsync(fo.fileno())


def replace_retry(src: Path, dst: Path, tries: int = 20, pause: float = 0.25) -> None:
    """os.replace that waits a moment while another PC has the file open (Windows refuses then)."""
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(pause)


def _remove(p: Path) -> None:
    try:
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p, ignore_errors=True)
        else:
            p.unlink(missing_ok=True)
    except OSError:
        pass


def _trash(d: Path) -> bool:
    """Renames a folder out of the way and deletes it; False when Windows holds a file in it (a running copy)."""
    target = d.with_name(f"{TRASH_PREFIX}{d.name}_{os.getpid()}_{int(time.time() * 1000)}")
    try:
        os.rename(d, target)
    except OSError:
        return False
    _remove(target)
    return True


# ---------------------------------------------------------------- zip of a version
@dataclass
class ZipInfo:
    version: str
    schema: int
    prefix: str                      # "BRPIS/", "Sinoptik/" (older zips) or "" – the folder inside the zip
    size: int


def _prefix(names: list[str]) -> str:
    cands = sorted((n[:-len("sinoptik/__init__.py")] for n in names if n.endswith("sinoptik/__init__.py")), key=len)
    for c in cands:
        if c + "main.py" in names:
            return c
    raise UpdateError("Ovo nije prenosiva verzija BRPIS-a (u zip-u nema main.py i sinoptik/).")


def inspect_zip(path: Path, full_check: bool = False) -> ZipInfo:
    """Version and schema read from inside the zip; full_check also reads every file (CRC) – a cut copy fails."""
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            prefix = _prefix(names)
            have = set(names)
            for r in REQUIRED:
                if prefix + r not in have and not any(n.startswith(prefix + r + "/") for n in names):
                    raise UpdateError(f"U zip-u nema {r} – to nije cela prenosiva verzija BRPIS-a.")
            init = z.read(prefix + "sinoptik/__init__.py").decode("utf-8", "replace")
            dbsrc = z.read(prefix + "sinoptik/db.py").decode("utf-8", "replace")
            if full_check:
                bad = z.testzip()
                if bad:
                    raise UpdateError(f"Zip je oštećen ({bad}).")
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, ValueError) as e:
        raise UpdateError(f"Zip nije ispravan ili nije ceo ({e}).") from None
    v = re.search(r"""__version__\s*=\s*["']([^"']+)["']""", init)
    s = re.search(r"^SCHEMA_VERSION\s*=\s*(\d+)", dbsrc, re.M)
    if not v or not s:
        raise UpdateError("U zip-u se ne vidi verzija programa ili šema baze.")
    vkey(v.group(1))
    return ZipInfo(v.group(1), int(s.group(1)), prefix, Path(path).stat().st_size)


def _safe_rel(rel: str) -> str:
    parts = rel.replace("\\", "/").split("/")
    if rel.startswith(("/", "\\")) or any(p == ".." for p in parts) or ":" in parts[0]:
        raise UpdateError(f"Zip sadrži nedozvoljenu putanju: {rel}")
    return "/".join(parts)


def _per_version(rel: str) -> bool:
    """Files that differ between two builds of the same runtime and are never shared: the .pyc files (Python
    rewrites them) and pip's RECORD lists (they hold the hash of a launcher the build deletes, new each build)."""
    return rel.endswith((".pyc", ".dist-info/RECORD")) or "/__pycache__/" in f"/{rel}"


def extract(zip_path: Path, prefix: str, dest: Path, progress: Progress = _noop,
            keep: Callable[[str], bool] | None = None) -> int:
    """Unpacks the version into dest (models, sinoptik.ini and the other local files are left out); keep(rel) picks
    the files (None = all). Returns the bytes written."""
    with zipfile.ZipFile(zip_path) as z:
        members = [i for i in z.infolist() if i.filename.startswith(prefix) and i.filename != prefix
                   and (keep is None or keep(i.filename[len(prefix):]))]
        total = sum(i.file_size for i in members)
        done = 0
        for info in members:
            rel = _safe_rel(info.filename[len(prefix):])
            if not rel or rel.split("/")[0] in SKIP_TOP:
                continue
            out = dest / rel
            if info.is_dir():
                out.mkdir(parents=True, exist_ok=True)
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as fi, open(out, "wb") as fo:
                while True:
                    b = fi.read(CHUNK)
                    if not b:
                        break
                    fo.write(b)
                    done += len(b)
                    progress(done, total, "Raspakivanje")
    return done


def pack_folder(code: Path, out_zip: Path, progress: Progress = _noop) -> ZipInfo:
    """Zip of the running version's own folder (for "Objavi ovu verziju"), as the build makes it: BRPIS/..."""
    code = Path(code)
    if not is_portable(code):
        raise UpdateError("Ova kopija programa nije prenosiva verzija (nema python\\ pored main.py) – izaberite zip.")
    files = []
    for top in sorted(code.iterdir()):
        if top.name in SKIP_TOP or top.name.startswith((".", TRASH_PREFIX)) or top.name.lower().endswith(PART):
            continue
        files += [top] if top.is_file() else sorted(f for f in top.rglob("*") if f.is_file())
    total = sum(f.stat().st_size for f in files)
    part = out_zip.with_name(out_zip.name + PART)
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    done = 0
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in files:
            z.write(f, ZIP_FOLDER + f.relative_to(code).as_posix())
            done += f.stat().st_size
            progress(done, total, "Pakovanje")
    os.replace(part, out_zip)
    return inspect_zip(out_zip)


# ---------------------------------------------------------------- publishing (Administrator)
def _prune_published(folder: Path, keep: set[str]) -> None:
    try:
        entries = list(Path(folder).iterdir())
    except OSError:
        return
    for p in entries:
        name = p.name
        if ZIP_RE.match(name) and name not in keep:
            _remove(p)                    # a PC still copying it keeps it open: Windows refuses, next time then
        elif name.endswith(PART) and ZIP_RE.match(name[:-len(PART)]) and name[:-len(PART)] not in keep:
            try:
                if time.time() - p.stat().st_mtime > 3600:
                    _remove(p)
            except OSError:
                pass


def publish(src_zip: Path, folder: Path, *, by: str = "", host: str = "", forced: bool = False,
            db_schema: int | None = None, allow_older: bool = False, progress: Progress = _noop) -> Manifest:
    """Puts a version into the update folder and replaces the manifest. Newer versions only, unless allow_older
    (going back); a version that does not know the database's schema is refused."""
    folder = Path(folder)
    info = inspect_zip(src_zip, full_check=True)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise UpdateError(f"Folder za ažuriranje {folder} nije dostupan: {e}") from None
    cur = read_manifest(folder)
    back = False
    if cur is not None:
        if vkey(info.version) < vkey(cur.version):
            if not allow_older:
                raise UpdateError(f"Objavljena je novija verzija {cur.version}. Za povratak na stariju koristite "
                                  "„Vrati prethodnu verziju”.")
            back = True
        elif vkey(info.version) == vkey(cur.version):
            back = cur.back
    if db_schema is not None and info.schema < db_schema:
        raise UpdateError(f"Verzija {info.version} zna bazu do šeme {info.schema}, a baza je već na šemi {db_schema}: "
                          "ta verzija ne bi mogla da otvori bazu.")
    name = ZIP_NAME.format(v=info.version)
    sha = sha256_file(src_zip, progress, "Kontrolni zbir")
    target = folder / name
    try:
        same = target.is_file() and target.stat().st_size == info.size and sha256_file(target) == sha
        if not same:
            part = folder / (name + PART)
            copy_file(src_zip, part, progress, "Kopiranje na server")
            if sha256_file(part, progress, "Provera kopije na serveru") != sha:
                _remove(part)
                raise UpdateError("Kopija na serveru se ne slaže sa originalom (mreža?) – pokušajte ponovo.")
            os.replace(part, target)
    except OSError as e:
        raise UpdateError(f"Kopiranje u folder za ažuriranje nije uspelo: {e}") from None
    if cur is None:
        previous = None
    elif cur.version != info.version:
        previous = cur.release()
    else:
        previous = cur.previous
    m = Manifest(info.version, info.schema, name, sha, info.size, forced=forced, back=back,
                 date=datetime.now().isoformat(timespec="seconds"), by=by, host=host, previous=previous)
    try:
        write_manifest(folder, m, host)
    except OSError as e:
        raise UpdateError(f"Objava nije upisana: {e}") from None
    _prune_published(folder, {name} | ({previous.file} if previous else set()))
    return m


def go_back(folder: Path, *, by: str = "", host: str = "", db_schema: int | None = None) -> Manifest:
    """Republishes the previous version (forced: every PC goes back to it)."""
    folder = Path(folder)
    cur = read_manifest(folder)
    if cur is None or cur.previous is None:
        raise UpdateError("Nema prethodne objavljene verzije.")
    prev = cur.previous
    if db_schema is not None and prev.schema < db_schema:
        raise UpdateError(f"Baza je već nadograđena (šema {db_schema}); verzija {prev.version} zna samo do šeme "
                          f"{prev.schema}, pa povratak više nije moguć.")
    p = folder / prev.file
    try:
        ok = p.is_file() and p.stat().st_size == prev.size and sha256_file(p) == prev.sha256
    except OSError:
        ok = False
    if not ok:
        raise UpdateError(f"Zip prethodne verzije ({prev.file}) nije u folderu za ažuriranje ili nije ceo.")
    m = Manifest(prev.version, prev.schema, prev.file, prev.sha256, prev.size, forced=True, back=True,
                 date=datetime.now().isoformat(timespec="seconds"), by=by, host=host, previous=cur.release())
    write_manifest(folder, m, host)
    return m


def can_go_back(m: Manifest | None, db_schema: int | None) -> bool:
    return bool(m and m.previous and (db_schema is None or m.previous.schema >= db_schema))


# ---------------------------------------------------------------- the shared runtime (python\, tesseract\)
def _runtime_file(rel: str) -> bool:
    """A file that lives once in verzije\\_runtime\\<key>\\ and is hard-linked into each version (not the .pyc and
    RECORD files)."""
    return rel.split("/", 1)[0] in RUNTIME_TOPS and not _per_version(rel)


def runtime_files(zip_path: Path, prefix: str) -> dict[str, tuple[int, int]]:
    """{relative name: (CRC, size)} of the runtime files of a version's zip, from the zip's directory only."""
    out = {}
    try:
        with zipfile.ZipFile(zip_path) as z:
            for i in z.infolist():
                if i.is_dir() or not i.filename.startswith(prefix):
                    continue
                rel = _safe_rel(i.filename[len(prefix):])
                if _runtime_file(rel):
                    out[rel] = (i.CRC, i.file_size)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, ValueError) as e:
        raise UpdateError(f"Zip nije ispravan ili nije ceo ({e}).") from None
    return out


def runtime_key(files: dict[str, tuple[int, int]]) -> str | None:
    """Changes exactly when a runtime file changes (name, CRC or size); None for a zip without python\\."""
    if not any(r.startswith("python/") for r in files):
        return None
    text = "\n".join(f"{r}\0{c:08x}\0{n}" for r, (c, n) in sorted(files.items()))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]


def runtime_dir(root: Path, key: str) -> Path:
    return versions_dir(root) / RUNTIME_DIR / key


def runtime_ok(rdir: Path, key: str | None = None) -> bool:
    """The completion marker is there and every file it lists is there with its size (a cut unpacking, a deleted
    or a changed file fails)."""
    try:
        d = json.loads((Path(rdir) / RUNTIME_MARK).read_text(encoding="utf-8"))
        files = d["files"]
        if (key is not None and d.get("key") != key) or not files or d.get("count") != len(files):
            return False
        return all(os.stat(Path(rdir) / rel).st_size == size for rel, size in files.items())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def install_runtime(zip_path: Path, prefix: str, files: dict[str, tuple[int, int]], key: str, root: Path,
                    progress: Progress = _noop) -> tuple[Path, int]:
    """The checked runtime for key: reused when it passes runtime_ok, otherwise (missing, cut, changed) unpacked
    again under a temporary name and renamed when complete. Returns (folder, bytes written)."""
    base = versions_dir(root) / RUNTIME_DIR
    rdir = base / key
    if runtime_ok(rdir, key):
        return rdir, 0
    base.mkdir(parents=True, exist_ok=True)
    if rdir.exists() and not _trash(rdir):
        raise UpdateError(f"Zajednički deo programa {rdir} nije ispravan, a zauzet je.")
    tmp = base / (key + PART)
    _remove(tmp)
    try:
        written = extract(zip_path, prefix, tmp, progress, keep=_runtime_file)
        sizes = {rel: n for rel, (_c, n) in files.items()}
        for rel, n in sizes.items():
            if os.stat(tmp / rel).st_size != n:
                raise UpdateError(f"Posle raspakivanja {rel} nije cel.")
        (tmp / RUNTIME_MARK).write_text(json.dumps({"key": key, "count": len(sizes), "bytes": sum(sizes.values()),
                                                    "date": datetime.now().isoformat(timespec="seconds"),
                                                    "files": sizes}), encoding="utf-8")
        os.replace(tmp, rdir)
    except BaseException:
        _remove(tmp)
        raise
    return rdir, written


def link_runtime(rdir: Path, dest: Path, rels, link=None) -> int:
    """Hard links of the runtime files into a version folder; OSError when this disk cannot link (not NTFS, the
    1023-link limit, another volume)."""
    link = link or os.link
    made: set[Path] = set()
    n = 0
    for rel in rels:
        out = Path(dest) / rel
        if out.parent not in made:
            out.parent.mkdir(parents=True, exist_ok=True)
            made.add(out.parent)
        link(Path(rdir) / rel, out)
        n += 1
    return n


def _check_linked(rdir: Path, dest: Path, rels: list[str]) -> None:
    """The version really starts from the links: python.exe, pythonw.exe and a Tesseract file are the runtime's own
    files, and every file is there with its size."""
    probe = [r for r in ("python/python.exe", "python/pythonw.exe", "tesseract/tesseract.exe") if r in rels]
    probe += [r for r in rels if r.startswith("tesseract/")][:1]
    for rel in probe:
        if not os.path.samefile(Path(dest) / rel, Path(rdir) / rel):
            raise UpdateError(f"{rel} u verziji nije veza na zajednički deo.")
    for rel in rels:
        if os.stat(Path(dest) / rel).st_size != os.stat(Path(rdir) / rel).st_size:
            raise UpdateError(f"{rel} u verziji nije ceo.")


def _install_linked(zip_path: Path, prefix: str, root: Path, tmp: Path, progress: Progress,
                    log: Callable[[str], None]) -> tuple[str | None, int]:
    """The version folder tmp from the shared runtime: the program and the .pyc files unpacked, the runtime linked.
    (None, 0) when the zip has no runtime or this PC cannot link (tmp is then empty: unpack in full)."""
    files = runtime_files(zip_path, prefix)
    key = runtime_key(files)
    if key is None:
        return None, 0
    try:
        rdir, written = install_runtime(zip_path, prefix, files, key, root, progress)
        written += extract(zip_path, prefix, tmp, progress, keep=lambda rel: not _runtime_file(rel))
        rels = sorted(files)
        link_runtime(rdir, tmp, rels)
        _check_linked(rdir, tmp, rels)
        return key, written
    except UpdateCancelled:
        raise
    except (OSError, UpdateError) as e:
        log(f"Ažuriranje: zajednički deo programa se ne može koristiti ({e}); verzija se raspakuje cela.")
        _remove(tmp)
        return None, 0


def runtimes_in_use(root: Path) -> set[str]:
    """Keys of the runtimes that a version folder on this PC uses (its marker says so, or its python.exe is a link
    to that runtime's file)."""
    vd = versions_dir(root)
    rbase = vd / RUNTIME_DIR
    try:
        keys = [p.name for p in rbase.iterdir() if p.is_dir() and not p.name.endswith(PART)
                and not p.name.startswith(TRASH_PREFIX)]
        dirs = [p for p in vd.iterdir() if p.is_dir() and p.name not in (RUNTIME_DIR, DOWNLOAD_DIR)
                and not p.name.startswith(TRASH_PREFIX)]
    except OSError:
        return set()
    used = set()
    for d in dirs:
        try:
            k = json.loads((d / MARK).read_text(encoding="utf-8")).get("runtime")
        except (OSError, ValueError, AttributeError):
            k = None
        if k:
            used.add(k)
        for k2 in keys:
            if k2 in used:
                continue
            for rel in ("python/python.exe", "python/pythonw.exe"):
                try:
                    if os.path.samefile(d / rel, rbase / k2 / rel):
                        used.add(k2)
                        break
                except OSError:
                    pass
    return used


def prune_runtimes(root: Path) -> list[str]:
    """Removes the runtimes that no version on this PC uses; nothing while an installation runs."""
    rbase = versions_dir(root) / RUNTIME_DIR
    if not rbase.is_dir():
        return []
    gone = []
    try:
        with InstallLock(root):
            used = runtimes_in_use(root)
            for p in list(rbase.iterdir()):
                if p.is_dir() and p.name not in used and not p.name.endswith(PART) \
                        and not p.name.startswith(TRASH_PREFIX) and _trash(p):
                    gone.append(p.name)
    except (UpdateError, OSError):
        pass
    return gone


# ---------------------------------------------------------------- this PC
def versions_dir(root: Path) -> Path:
    return Path(root) / VERSIONS_DIR


def read_pointer(root: Path, name: str = POINTER) -> str | None:
    try:
        v = (versions_dir(root) / name).read_text(encoding="utf-8").strip()
        vkey(v)
        return v
    except (OSError, UpdateError):
        return None


def write_pointer(root: Path, version: str, name: str = POINTER) -> None:
    d = versions_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{name}.{os.getpid()}.tmp"
    tmp.write_text(version + "\n", encoding="utf-8")
    replace_retry(tmp, d / name)


def installed(root: Path, version: str) -> Path | None:
    d = versions_dir(root) / version
    return d if (d / MARK).is_file() and (d / "main.py").is_file() and (d / "python" / "pythonw.exe").is_file() \
        and folder_version(d) == version else None


def locate(root: Path, version: str | None) -> Path | None:
    """The folder holding a complete copy of version on this PC: verzije\\<v>\\ or the base folder itself."""
    if not version:
        return None
    hit = installed(root, version)
    if hit:
        return hit
    return Path(root) if folder_version(root) == version and is_portable(root) else None


@dataclass
class Plan:
    action: str                       # "run" (this version), "switch" (an installed one), "install"
    version: str
    target: Path | None = None
    manifest: Manifest | None = None
    note: str = ""


def plan(root: Path, running: str, m: Manifest | None) -> Plan:
    """Which version this PC starts. The published one when it is newer (or the Administrator went back);
    without a manifest (share unreachable) the last one switched to on this PC."""
    root = Path(root)
    pointed = read_pointer(root)
    pointed_at = locate(root, pointed) if pointed else None
    if m is not None:
        if m.back:
            want = m.version
        else:
            cands = [running, m.version] + ([pointed] if pointed_at else [])
            want = max(cands, key=vkey)
    else:
        want = pointed if pointed_at else running
    if want == running:
        return Plan("run", running, manifest=m)
    hit = locate(root, want)
    if hit:
        return Plan("switch", want, hit, m)
    if m is not None and want == m.version:
        return Plan("install", want, manifest=m)
    return Plan("run", running, manifest=m)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenProcess.restype = ctypes.c_void_p
            k.OpenProcess.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
            k.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong))
            k.CloseHandle.argtypes = (ctypes.c_void_p,)
            h = k.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return ctypes.get_last_error() == 5        # ERROR_ACCESS_DENIED: it exists
            try:
                code = ctypes.c_ulong()
                return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259    # STILL_ACTIVE
            finally:
                k.CloseHandle(h)
        except Exception:  # noqa: BLE001 - unknown: count it as running (the age decides)
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _this_pc() -> str:
    return re.sub(r"\s+", "_", os.environ.get("COMPUTERNAME") or socket.gethostname() or "?").lower()


def lock_active(root: Path) -> bool:
    """An installation runs in this program folder: the lock is younger than LOCK_STALE_S and, when it was taken on
    this PC, the program that took it still runs (a program that ended or restarted in the middle leaves a lock
    nobody holds). A lock from another PC (program folder on a share) or from an older version, which wrote no PC
    name, keeps the 15-minute rule: its process number means nothing here."""
    p = versions_dir(root) / LOCK
    try:
        age = time.time() - p.stat().st_mtime
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    if age >= LOCK_STALE_S:
        return False
    parts = text.split()
    if len(parts) < 4 or not parts[0].isdigit() or parts[3].lower() != _this_pc():
        return True
    pid = int(parts[0])
    return pid == os.getpid() or _pid_alive(pid)


class InstallLock:
    """One installation at a time in a program folder (Sinoptik started twice, or with the nightly task)."""

    def __init__(self, root: Path):
        self.path = versions_dir(root) / LOCK
        self.fd: int | None = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self.fd, f"{os.getpid()} {datetime.now():%Y-%m-%d %H:%M:%S} {_this_pc()}".encode())
                return self
            except FileExistsError:
                if lock_active(self.path.parent.parent):
                    raise UpdateError("Nova verzija se već instalira na ovom računaru – sačekajte minut.") from None
                _remove(self.path)              # left by a program that was switched off in the middle
        raise UpdateError("Instalacija nije mogla da počne (zaključavanje).")

    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)
        _remove(self.path)
        return False


def cleanup(root: Path, held: bool = False) -> None:
    """Throws away what an interrupted installation left (.part folders, folders marked for deletion), also in the
    shared runtime folder; nothing while another installation runs (held = this caller holds the lock)."""
    d = versions_dir(root)
    if not d.is_dir() or (not held and lock_active(root)):
        return
    for base in (d, d / RUNTIME_DIR):
        try:
            entries = list(base.iterdir())
        except OSError:
            continue
        for p in entries:
            if p.name.startswith(TRASH_PREFIX) or (p.is_dir() and p.name.endswith(PART)):
                _remove(p)


def install(m: Manifest, folder: Path, root: Path, progress: Progress = _noop,
            cancel: Callable[[], bool] | None = None, log: Callable[[str], None] = _noop) -> Path:
    """Copies, checks and unpacks the published version into verzije\\<v>\\ (the runtime shared and linked where
    this PC can, see the top of this file); the pointer is not changed here. cancel() true stops it (UpdateCancelled)
    and leaves only .part names, which the next start throws away."""
    root, folder = Path(root), Path(folder)

    def prog(done: int, total: int, what: str) -> None:
        if cancel is not None and cancel():
            raise UpdateCancelled("Instalacija je prekinuta.")
        progress(done, total, what)

    vd = versions_dir(root)
    try:
        vd.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise UpdateError(f"U folder programa {root} se ne može upisivati ({e}). Program treba da bude u folderu "
                          "korisnika (npr. Radna površina), ne u Program Files.") from None
    with InstallLock(root):
        hit = installed(root, m.version)
        if hit:
            return hit
        cleanup(root, held=True)
        dl = vd / DOWNLOAD_DIR
        dl.mkdir(exist_ok=True)
        local = dl / m.file
        tmp = vd / (m.version + PART)
        try:
            if not (local.is_file() and local.stat().st_size == m.size and sha256_file(local, prog) == m.sha256):
                part = dl / (m.file + PART)
                try:
                    copy_file(folder / m.file, part, prog, "Kopiranje sa servera")
                except OSError as e:
                    _remove(part)
                    raise UpdateError(f"Kopiranje nove verzije sa servera nije uspelo ({e}).") from None
                if part.stat().st_size != m.size:
                    _remove(part)
                    raise UpdateError("Kopija nove verzije nije cela (prekid mreže?) – pokušaće se ponovo.")
                if sha256_file(part, prog, "Provera kopije") != m.sha256:
                    _remove(part)
                    raise UpdateError("Kontrolni zbir kopije se ne slaže sa objavom – pokušaće se ponovo.")
                os.replace(part, local)
            info = inspect_zip(local)
            if info.version != m.version:
                raise UpdateError(f"Zip sadrži verziju {info.version}, a objavljena je {m.version}.")
            _remove(tmp)
            key, written = _install_linked(local, info.prefix, root, tmp, prog, log)
            if key is None:
                written = extract(local, info.prefix, tmp, prog)
            for r in REQUIRED:
                if not (tmp / r).exists():
                    raise UpdateError(f"Posle raspakivanja nedostaje {r}.")
            if folder_version(tmp) != m.version:
                raise UpdateError("Raspakovana verzija se ne slaže sa objavom.")
            (tmp / MARK).write_text(json.dumps({"version": m.version, "sha256": m.sha256,
                                                "date": datetime.now().isoformat(timespec="seconds"),
                                                "runtime": key, "written": written}),
                                    encoding="utf-8")
            target = vd / m.version
            if target.exists() and not _trash(target):
                raise UpdateError(f"Stari nepotpuni folder {target} je zauzet – zatvorite BRPIS i pokušajte ponovo.")
            os.replace(tmp, target)
        except OSError as e:
            raise UpdateError(f"Instalacija nove verzije nije uspela ({e}).") from None
        _remove(local)
        return target


def switch(root: Path, version: str, previous: str | None) -> None:
    if previous and previous != version:
        write_pointer(root, previous, PREVIOUS)
    write_pointer(root, version)


def prune(root: Path, keep: set[str]) -> list[str]:
    """Removes installed versions other than keep (and the current and previous one); a folder Windows holds
    (a program still running from it) stays until a later start. Returns the removed versions."""
    d = versions_dir(root)
    keep = set(keep) | {v for v in (read_pointer(root), read_pointer(root, PREVIOUS)) if v}
    gone = []
    if not d.is_dir():
        return gone
    for p in d.iterdir():
        if not p.is_dir() or p.name in keep or p.name == DOWNLOAD_DIR or p.name.endswith(PART) \
                or p.name.startswith(TRASH_PREFIX):
            continue
        try:
            vkey(p.name)
        except UpdateError:
            continue
        if _trash(p):
            gone.append(p.name)
    prune_runtimes(root)
    return gone


def settle(root: Path, running: str, code: Path) -> None:
    """The running version is the right one: the pointer names it (once there is a verzije folder at all)."""
    try:
        if versions_dir(root).is_dir() and read_pointer(root) != running:
            write_pointer(root, running)
        cleanup(root)
    except OSError:
        pass


def launch_command(target: Path, args: list[str], console: bool = False) -> list[str]:
    exe = Path(target) / "python" / ("python.exe" if console else "pythonw.exe")
    return [str(exe), str(Path(target) / "main.py"), *args]


def spawn(target: Path, args: list[str], console: bool = False, wait: bool = False,
          popen=subprocess.Popen) -> int | None:
    """Starts version target with the same arguments; wait=True returns its exit code (scheduled tasks)."""
    env = dict(os.environ)
    env[NO_HOP] = folder_version(target) or "?"
    cmd = launch_command(target, args, console)
    kw = {"cwd": str(target), "env": env}
    if os.name == "nt" and not wait:
        kw["creationflags"] = 0x00000008 | 0x00000200        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        kw["close_fds"] = True
    p = popen(cmd, **kw)
    return p.wait() if wait else None


def restart_command(code: Path, args: list[str]) -> tuple[list[str], dict]:
    """A fresh start of this program through its starter (after a forced update), without the hop guard."""
    env = {k: v for k, v in os.environ.items() if k != NO_HOP}
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    if os.name == "nt" and pyw.is_file():
        exe = pyw
    return [str(exe), str(Path(code) / "main.py"), *args], env


def hop_guard() -> str | None:
    """Set when this program was started by a starter: it runs as it is (no second hop). Removed from the
    environment, so a later restart of this program goes through the starter again."""
    return os.environ.pop(NO_HOP, None)


@dataclass
class Notice:
    version: str | None
    forced: bool
    reason: str


def check(folder: Path | None, running: str, running_schema: int, db_schema: int | None = None,
          m: Manifest | None = None) -> Notice | None:
    """For a running program (every live refresh): is a different version to be started?"""
    if db_schema is not None and db_schema > running_schema:
        return Notice(m.version if m else None, True,
                      f"Baza je nadograđena novijom verzijom programa (šema {db_schema}).")
    if m is None:
        try:
            m = read_manifest(folder)
        except UpdateError:
            return None
    if m is None or m.version == running:
        return None
    if not (newer(m.version, running) or m.back):
        return None
    if m.schema != running_schema:
        return Notice(m.version, True, "Nova verzija menja bazu, pa svi računari prelaze odmah.")
    if m.back:
        return Notice(m.version, True, f"Administrator je vratio verziju {m.version}.")
    return Notice(m.version, bool(m.forced), "Administrator je zatražio da svi računari pređu odmah."
                  if m.forced else "Nova verzija se instalira pri sledećem pokretanju.")


_last_cfg = None      # the settings the starter of this process used (headless), for outdated() without cfg


def outdated(cfg=None, running: str | None = None, code: Path | None = None) -> bool:
    """For long-running processes without a window (e.g. indexing): True when another version is installed or
    published for this PC, so the process should finish its pass and exit; its next start runs the new one.
    Without cfg it uses the settings of this process's starter (headless); without those only the pointer."""
    from . import __version__
    cfg = cfg if cfg is not None else _last_cfg
    running = running or __version__
    code = Path(code) if code else code_dir()
    root = install_root(code)
    p = read_pointer(root)
    if p and p != running and locate(root, p):
        return True
    if cfg is None:
        return False
    try:
        m = read_manifest(update_folder(cfg))
    except UpdateError:
        return False
    return bool(m and m.version != running and (newer(m.version, running) or m.back))


def install_ahead(folder: Path | None, running: str, running_schema: int, code: Path | None = None,
                  m: Manifest | None = None, cancel: Callable[[], bool] | None = None,
                  log: Callable[[str], None] = print) -> Path | None:
    """For a running program: a newly published version that is not forced (same database schema, newer, not a
    step back) is installed now, never switched to, so the next start only switches. None when there is nothing to
    do or it did not work (logged only; the next start installs it the usual way)."""
    code = Path(code) if code else code_dir()
    if folder is None or not is_portable(code):
        return None
    try:
        m = m if m is not None else read_manifest(folder)
    except UpdateError:
        return None
    if m is None or m.back or m.forced or m.schema != running_schema or not newer(m.version, running):
        return None
    root = install_root(code)
    if installed(root, m.version):
        return None
    try:
        target = install(m, folder, root, cancel=cancel, log=log)
    except UpdateCancelled:
        log(f"Ažuriranje unapred na {m.version}: prekinuto (program se zatvara).")
        return None
    except UpdateError as e:
        log(f"Ažuriranje unapred na {m.version} nije uspelo: {e}")
        return None
    except Exception as e:  # noqa: BLE001 - never in the way of the running program
        log(f"Ažuriranje unapred na {m.version} nije uspelo: {e!r}")
        return None
    log(f"Ažuriranje: verzija {m.version} je unapred instalirana (pokreće se pri sledećem pokretanju)")
    return target


# ---------------------------------------------------------------- the starter
@dataclass
class Prepared:
    target: Path | None = None        # folder of the version to start instead of this one; None = go on here
    version: str | None = None
    installing: bool = False
    error: str | None = None


def prepare(cfg, running: str, code: Path, progress: Progress = _noop, log: Callable[[str], None] = print,
            manifest_reader=read_manifest, on_install: Callable[[str], None] | None = None) -> Prepared:
    """Decides, installs if needed and switches. Never raises: a problem is logged, reported in .error, and the
    local version runs."""
    code = Path(code)
    res = Prepared()
    if not is_portable(code):
        return res
    root = install_root(code)
    folder = update_folder(cfg)
    try:
        m = manifest_reader(folder)
    except UpdateError as e:
        log(f"Ažuriranje: {e}")
        m = None
    p = plan(root, running, m)
    res.version = p.version
    if p.action == "run":
        settle(root, running, code)
        prune(root, {running})
        return res
    target = p.target
    if p.action == "install":
        res.installing = True
        if on_install:
            on_install(p.version)
        try:
            target = install(p.manifest, folder, root, progress, log=log)
        except UpdateError as e:
            res.error = str(e)
            log(f"Ažuriranje na {p.version} nije uspelo: {e}")
            return res
        log(f"Ažuriranje: instalirana verzija {p.version}")
    try:
        switch(root, p.version, running)
    except OSError as e:
        res.error = f"Prelazak na verziju {p.version} nije upisan ({e})."
        log(f"Ažuriranje: {res.error}")
        return res
    prune(root, {p.version, running})
    res.target = target
    return res


def headless(cfg, args: list[str], log: Callable[[str], None] = print, running: str | None = None,
             code: Path | None = None, popen=subprocess.Popen, wait: bool = True) -> int | None:
    """The starter for runs without a window (--backup at night on the database PC, --provera, --indeksiranje):
    installs and switches like the window does, then runs the right version and returns its exit code (wait) or
    0 once it is started (wait=False, long runs such as indexing); None = go on here."""
    global _last_cfg
    from . import __version__
    _last_cfg = cfg
    if hop_guard():
        return None
    res = prepare(cfg, running or __version__, Path(code) if code else code_dir(), log=log)
    if res.target is None:
        return None
    log(f"Ažuriranje: pokreće se verzija {res.version}")
    rc = spawn(res.target, args, console=wait, wait=wait, popen=popen)
    return rc if wait else 0
