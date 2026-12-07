"""Thumbnails of grossing photos kept on this computer (optimisation review, finding 3).

A camera JPEG from the grossing table is a few MB on the share. Before this cache every opening of a case and every
photo change anywhere read all of the case's photos again in full. Now a thumbnail is made once and kept on this
computer's own disk, as the slide thumbnails are (ui/slides.py slide_thumbnail): the key is the photo's path, size
and time, which the listing of the case folder already gives, so a hit reads nothing from the share. A photo
that is replaced or changed (other size or time) gets a new thumbnail by itself.

Nothing is written to the share and nothing leaves this computer; file names in the cache are hashes, never case
numbers. The cache does not grow without limit: once per program run thumbnails not used for MAX_AGE_DAYS are
deleted, and if the rest is still above MAX_BYTES the oldest go until it is under KEEP_BYTES. The full-size view of
a photo always reads the original file.
"""
from __future__ import annotations

import hashlib
import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt
from PySide6.QtGui import QImage, QImageReader

FOLDER = "fotografije"
VERSION = 1                                # part of the key: a change in how thumbnails are made starts afresh
MAX_AGE_DAYS = 90                          # not shown for this long: deleted at the next start
TOUCH_AFTER_DAYS = 30                      # a hit on an older thumbnail marks it as used again (one small write)
MAX_BYTES = 200 * 1024 * 1024              # above this the oldest thumbnails go …
KEEP_BYTES = 150 * 1024 * 1024             # … until this much is left
_DAY = 86400

_pruned: set[str] = set()                  # folders already cleaned in this program run
_prune_lock = threading.Lock()


def default_cache_dir() -> Path:
    """This computer's cache folder, next to the slide thumbnails (…\\cache\\fotografije). With
    SINOPTIK_INDEX_DIR set (tests, special setups) the cache goes there too, so it never mixes with the real one."""
    from .. import localindex
    if os.environ.get(localindex.ENV):
        return Path(os.environ[localindex.ENV]) / "kes-fotografija"
    base = QStandardPaths.writableLocation(QStandardPaths.CacheLocation) or str(Path.home() / ".sinoptik")
    return Path(base) / FOLDER


def cache_file(cache: Path, path: str | Path, size: int, mtime: float, side: int) -> Path:
    key = f"{VERSION}|{os.path.normcase(str(path))}|{int(size)}|{float(mtime):.6f}|{int(side)}"
    h = hashlib.sha1(key.encode("utf-8")).hexdigest()
    return cache / h[:2] / (h + ".jpg")


def read_scaled(path: str | Path, side: int) -> QImage:
    """The photo read from its file and scaled to fit side × side, turned as the camera's EXIF says."""
    r = QImageReader(str(path))
    r.setAutoTransform(True)                  # EXIF orientation from the camera
    sz = r.size()
    if sz.isValid():
        r.setScaledSize(sz.scaled(side, side, Qt.KeepAspectRatio))
    return r.read()


def thumbnail(path: str | Path, size: int, mtime: float, side: int, cache: Path | None) -> QImage:
    """Thumbnail of a grossing photo: from the cache on this computer when the photo's path, size and time match,
    otherwise read from the share once and kept. `size` and `mtime` come from the folder listing (Photo)."""
    cached = cache_file(cache, path, size, mtime, side) if cache is not None else None
    if cached is not None:
        try:
            st = cached.stat()
        except OSError:
            st = None
        if st is not None:
            img = QImage(str(cached))
            if not img.isNull():
                if time.time() - st.st_mtime > TOUCH_AFTER_DAYS * _DAY:
                    try:
                        os.utime(cached)          # still in use: kept by the clean-up
                    except OSError:
                        pass
                return img
    img = read_scaled(path, side)
    if cached is not None and not img.isNull():
        _store(img, cached)
    return img


def _store(img: QImage, cached: Path) -> None:
    """Written beside and then moved into place, so another reader never sees half a file."""
    tmp = cached.with_name(f"{cached.stem}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        cached.parent.mkdir(parents=True, exist_ok=True)
        if img.save(str(tmp), "JPG", 90):
            os.replace(tmp, cached)
    except OSError:
        pass
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def prune(cache: Path, now: float | None = None, max_age_days: int = MAX_AGE_DAYS,
          max_bytes: int = MAX_BYTES, keep_bytes: int = KEEP_BYTES) -> int:
    """Deletes thumbnails not used for `max_age_days` (and leftover .tmp files), then the oldest while the folder
    is above `max_bytes`, until `keep_bytes` is left. Returns how many files were deleted. Never raises."""
    now = time.time() if now is None else now
    files: list[tuple[float, int, str]] = []
    gone = 0
    try:
        subs = list(os.scandir(cache))
    except OSError:
        return 0
    for sub in subs:
        try:
            if not sub.is_dir():
                continue
            entries = list(os.scandir(sub.path))
        except OSError:
            continue
        for e in entries:
            try:
                st = e.stat()
                old = now - st.st_mtime > max_age_days * _DAY
                if (e.name.endswith(".tmp") and now - st.st_mtime > _DAY) or (e.name.endswith(".jpg") and old):
                    os.remove(e.path)
                    gone += 1
                elif e.name.endswith(".jpg"):
                    files.append((st.st_mtime, st.st_size, e.path))
            except OSError:
                continue
    total = sum(f[1] for f in files)
    if total > max_bytes:
        for _mtime, size, p in sorted(files):
            if total <= keep_bytes:
                break
            try:
                os.remove(p)
                total -= size
                gone += 1
            except OSError:
                continue
    return gone


def prune_once(cache: Path | None) -> None:
    """The clean-up, at most once per program run for each cache folder (called from the background job)."""
    if cache is None:
        return
    key = os.path.normcase(str(cache))
    with _prune_lock:
        if key in _pruned:
            return
        _pruned.add(key)
    prune(cache)
