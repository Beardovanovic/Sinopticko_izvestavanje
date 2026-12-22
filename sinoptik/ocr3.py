"""The third reading of slide labels: GLM-OCR, a small offline vision-language OCR model (v0.60).

Bojan, 29 Nov 2026: "Always make slide label reading go through Rapid than Tesseract than GLM" and "Make both be
able to index it" (the Storage PC and the strong PC). Every label is read by RapidOCR and Tesseract as before
(ocr.py), the slide is filed at once when they agree, and then GLM-OCR reads every label once more in the
background. slides.decide() files a number only when at least two of the three engines read it; when the two fast
engines agreed and GLM-OCR read another valid number the slide stays on its case but is marked "za proveru".

Where it runs: any computer that has the model (folder modeli\\ocr\\: llama.cpp's llama-server with its DLLs,
GLM-OCR-*.gguf and mmproj-GLM-OCR-*.gguf, downloaded once with "Preuzmi model za nalepnice.bat", never in the zip)
and is switched on for it (Administrator; by default the Storage PC and the strong PC). The work is a queue in the
department database (table ocr3_queue, made when first needed, like the shared slide_index of v0.53): the
computer that indexes the slides puts every label read by the two fast engines into it, any computer with the
model takes a few at a time (its name and the time, a claim older than CLAIM_MINUTES is free again, so a computer
that was switched off holds nothing up), reads the label from the shared slide folder and writes the reading back;
the indexing computer takes the readings into its index and publishes it. With the CUDA build of llama.cpp the
model runs on the graphics card (-ngl 99), otherwise on the processor, at low priority.

v0.76 (Bojan, 2 Dec 2026): GLM-OCR reads every slide label twice, the original and its black-and-white picture
(ocr.bw_label_jpeg), and the six readings of the three engines decide (slides.consensus). The worker does both in
one claim, after the two fast engines, under the same settings of where and when it runs.

Nothing leaves the hospital network: the model runs on 127.0.0.1 of the computer that reads.
"""
from __future__ import annotations

import atexit
import base64
import http.client
import json
import os
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import storage

LOCAL_DIR = "ocr"                         # modeli\\ocr\\ next to modeli\\predlog\\ (wording) and the Whisper models
SERVER_EXE = "llama-server.exe" if os.name == "nt" else "llama-server"
ENGINE_NAME = "GLM-OCR"
PROMPT = "Text Recognition:"              # the model's own prompt for plain text
MAX_SIDE = 640                            # px: reads as well as 1200 px and takes half the time (measured 29 Nov 2026)
BATCH = 4                                 # labels one computer takes at a time
CLAIM_MINUTES = 10                        # a claim older than this is free again
HEARTBEAT_KEY = "ocr3_worker_{}"          # shared setting per computer: JSON {at, device, done, model}
PCS_KEY = "ocr3_pcs"                      # shared setting: JSON {host: true/false}, set by an Administrator
ACTIVE_MINUTES = 15                       # a worker heard of within this time is shown as working
DEFAULT_ROLES = ("storage", "strong")     # workplaces (v0.52) that read by default

QUEUE = """
CREATE TABLE IF NOT EXISTS ocr3_queue (
    kind        TEXT NOT NULL,             -- what is read: 'slide' (slide label, item = slide folder under the
                                           -- scanner folder) or another registered kind (register())
    item        TEXT NOT NULL,
    queued_at   TEXT NOT NULL,             -- when it was asked for (UTC ISO)
    priority    INTEGER NOT NULL DEFAULT 1,-- 0 first (slides: the fast engines did not agree), 1 = a check
    claimed_by  TEXT,
    claimed_at  TEXT,
    read_at     TEXT,                      -- NULL = waiting
    read_by     TEXT,
    device      TEXT,                      -- GPU | CPU
    case_c      TEXT,
    code_c      TEXT,
    text_c      TEXT,
    error       TEXT,
    angle       INTEGER NOT NULL DEFAULT 0,-- the turn that makes the picture upright (orient.py), done before reading
    case_c_bw   TEXT,                      -- v0.76: the reading of the black-and-white picture (kinds with one)
    code_c_bw   TEXT,
    text_c_bw   TEXT,                      -- NULL = not read (an older version read the item)
    PRIMARY KEY (kind, item)
);
CREATE INDEX IF NOT EXISTS ocr3_queue_waiting ON ocr3_queue (read_at, priority, queued_at);
"""
SLIDE = "slide"
_BW_COLS = ("case_c_bw", "code_c_bw", "text_c_bw")    # v0.76: added to a queue made by an older version


class ModelError(Exception):
    pass


class ModelDown(ModelError):
    """The model program could not be started on this computer (nothing to do with the label being read)."""


class PictureError(ValueError):
    """C55: the label picture itself cannot be opened or prepared – a fault of that one item, not of the model."""


MAX_ITEM_FAILURES = 3     # C55: an item on which the model failed this many times is finished with the error


def _utc(dt: datetime | None = None) -> str:
    return (dt or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")


def hostname() -> str:
    from .storage import hostname as h
    return h()


# ---------------------------------------------------------------- the model on this computer

def model_root() -> Path:
    from .dictation import model_root as root
    return root() / LOCAL_DIR


def local_files(root: Path | None = None) -> tuple[Path | None, Path | None, Path | None]:
    """(llama-server, model .gguf, mmproj .gguf) in modeli\\ocr\\, None where missing."""
    root = Path(root) if root else model_root()
    if not root.is_dir():
        return None, None, None
    exe = root / SERVER_EXE
    ggufs = [p for p in root.glob("*.gguf")]
    proj = sorted((p for p in ggufs if p.name.lower().startswith("mmproj")), key=lambda p: p.name)
    model = sorted((p for p in ggufs if not p.name.lower().startswith("mmproj")),
                   key=lambda p: p.stat().st_size, reverse=True)
    return (exe if exe.is_file() else None), (model[0] if model else None), (proj[0] if proj else None)


def device(root: Path | None = None) -> str:
    """GPU when the CUDA build of llama.cpp is in the folder (ggml-cuda.dll), else CPU."""
    root = Path(root) if root else model_root()
    try:
        return "GPU" if any(root.glob("ggml-cuda*")) or any(root.glob("libggml-cuda*")) else "CPU"
    except OSError:
        return "CPU"


def installed(root: Path | None = None) -> tuple[bool, str]:
    exe, model, proj = local_files(root)
    if exe is None or model is None or proj is None:
        missing = [n for n, p in (("llama-server", exe), ("model GLM-OCR .gguf", model), ("mmproj .gguf", proj))
                   if p is None]
        return False, f"U folderu {root or model_root()} nema: {', '.join(missing)}."
    return True, f"{ENGINE_NAME} ({model.name}, {device(root)})"


class LocalServer:
    """llama-server with GLM-OCR on 127.0.0.1 and a free port, started once and stopped when the program ends."""

    def __init__(self, root: Path | None = None, low_priority: bool = True, threads: int | None = None):
        self.root = Path(root) if root else model_root()
        self.low_priority, self.threads = low_priority, threads
        self._proc: subprocess.Popen | None = None
        self._url: str | None = None
        self._lock = threading.Lock()

    def url(self, wait: float = 180.0) -> str:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._url:
                return self._url
            exe, model, proj = local_files(self.root)
            if exe is None or model is None or proj is None:
                raise ModelDown(installed(self.root)[1])
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            threads = self.threads or max(1, (os.cpu_count() or 2) // 2)   # half the processor: indexing stays quick
            args = [str(exe), "-m", str(model), "--mmproj", str(proj), "--host", "127.0.0.1", "--port", str(port),
                    "-c", "4096", "-t", str(threads), "-np", "1", "--no-webui"]
            if device(self.root) == "GPU":
                args += ["-ngl", "99"]
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if self.low_priority:
                flags |= getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
            self._proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                          creationflags=flags, cwd=str(exe.parent))
            if os.name != "nt" and self.low_priority:
                try:
                    os.setpriority(os.PRIO_PROCESS, self._proc.pid, 10)
                except (OSError, AttributeError):
                    pass
            self._url = f"http://127.0.0.1:{port}"
            atexit.register(self.stop)
            end = time.monotonic() + wait
            while time.monotonic() < end:
                if self._proc.poll() is not None:
                    raise ModelDown("Program modela za nalepnice se zatvorio odmah po pokretanju (proverite "
                                     "antivirus i datoteke u modeli\\ocr).")
                try:
                    if _get(self._url + "/health", 2).get("status") == "ok":
                        return self._url
                except (OSError, ValueError, ModelError):
                    pass
                time.sleep(0.5)
            raise ModelDown("Model za nalepnice se nije učitao za tri minuta.")

    def stop(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
        self._proc = None

    def read_lines(self, jpeg: bytes, upside_down: bool = False, timeout: float = 300) -> list[str]:
        """The text lines GLM-OCR reads on a label image (JPEG), top to bottom."""
        img = _small_jpeg(jpeg, upside_down)
        body = {"messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(img).decode()}},
            {"type": "text", "text": PROMPT}]}], "temperature": 0, "max_tokens": 48}
        out = _post(self.url() + "/v1/chat/completions", body, timeout)
        try:
            text = out["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise ModelError("Model za nalepnice je vratio neočekivan odgovor.") from None
        return clean_lines(text)


def clean_lines(text: str) -> list[str]:
    """Model text -> label lines: markdown marks and empty lines dropped."""
    for mark in ("```", "**", "$$"):
        text = text.replace(mark, "")
    return [t.strip() for t in text.splitlines() if t.strip()]


def _small_jpeg(jpeg: bytes, upside_down: bool = False) -> bytes:
    """The label turned upright if asked and made at most MAX_SIDE px (fewer image tokens, same reading)."""
    import cv2
    import numpy as np
    try:
        img = cv2.imdecode(np.frombuffer(jpeg or b"", np.uint8), cv2.IMREAD_COLOR)
    except Exception:                       # noqa: BLE001 - cv2.error on an empty or broken buffer
        img = None
    if img is None:
        raise PictureError("Slika nalepnice ne može da se otvori.")
    if upside_down:
        img = cv2.rotate(img, cv2.ROTATE_180)
    h, w = img.shape[:2]
    if max(h, w) > MAX_SIDE:
        f = MAX_SIDE / max(h, w)
        img = cv2.resize(img, (max(1, int(w * f)), max(1, int(h * f))), interpolation=cv2.INTER_AREA)
    ok, enc = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 95])
    if not ok:
        raise PictureError("Slika nalepnice ne može da se pripremi.")
    return enc.tobytes()


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))    # 127.0.0.1, never through a proxy


# C55: a timeout, a dropped connection or a broken answer of the local model is a ModelError like an unreachable
# model (it used to end the reading thread without a line in the log)
_TRANSPORT = (OSError, http.client.HTTPException, ValueError)      # URLError and timeouts are OSError


def _why(e: BaseException) -> str:
    return str(getattr(e, "reason", None) or e) or type(e).__name__


def _get(url: str, timeout: float) -> dict:
    try:
        with _OPENER.open(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except _TRANSPORT as e:
        raise ModelError(f"Model za nalepnice nije dostupan ({_why(e)}).") from e


def _post(url: str, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except _TRANSPORT as e:
        raise ModelError(f"Model za nalepnice nije odgovorio ({_why(e)}).") from e


# ---------------------------------------------------------------- who reads (shared settings)

def _setting(conn, key: str) -> str | None:
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    except storage.Errors:
        return None
    return row[0] if row else None


def _set_setting(conn, key: str, value: str | None) -> None:
    with conn:
        if value is None:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        else:
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))


def chosen_pcs(conn) -> dict[str, bool]:
    try:
        data = json.loads(_setting(conn, PCS_KEY) or "{}")
    except ValueError:
        return {}
    return {str(k).lower(): bool(v) for k, v in data.items()} if isinstance(data, dict) else {}


def enabled_here(conn, host: str | None = None, role: str | None = None) -> bool:
    """This computer takes labels from the queue: the Administrator's choice for it, otherwise its workplace
    (Storage PC and strong PC read by default)."""
    host = (host or hostname()).lower()
    choice = chosen_pcs(conn).get(host)
    if choice is not None:
        return choice
    if role is None:
        try:
            from . import workplace
            role = workplace.role_of(conn, host)
        except Exception:
            role = None
    return role in DEFAULT_ROLES


def set_enabled(conn, host: str, on: bool | None) -> None:
    """Administrator: switch a computer on or off for the third reading (None = as its workplace says)."""
    pcs = chosen_pcs(conn)
    if on is None:
        pcs.pop(host.lower(), None)
    else:
        pcs[host.lower()] = bool(on)
    _set_setting(conn, PCS_KEY, json.dumps(pcs, sort_keys=True) if pcs else None)


def beat(conn, host: str, dev: str, done: int, model: str = "") -> None:
    _set_setting(conn, HEARTBEAT_KEY.format(host.lower()),
                 json.dumps({"at": _utc(), "device": dev, "done": done, "model": model, "host": host}))


def workers(conn, now: datetime | None = None) -> list[dict]:
    """Computers that read labels with the model within the last ACTIVE_MINUTES."""
    now = now or datetime.now(timezone.utc)
    out = []
    try:
        rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE 'ocr3_worker_%'").fetchall()
    except storage.Errors:
        return []
    for _, value in rows:
        try:
            d = json.loads(value)
            at = datetime.strptime(d["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except (ValueError, KeyError, TypeError):
            continue
        if now - at <= timedelta(minutes=ACTIVE_MINUTES):
            out.append(d)
    return sorted(out, key=lambda d: d.get("host", ""))


# ---------------------------------------------------------------- what can be read (kinds)

@dataclass(frozen=True)
class Kind:
    """One kind of image the queue carries. `load(root, item) -> JPEG bytes | None` (None: there is no picture;
    OSError when it cannot be reached now), `parse(lines) -> (case, code)` with the kind's own rules, `root(conn)
    -> folder the items are under on this computer | None`."""
    key: str
    load: object
    parse: object
    root: object
    missing: str = "nema slike"
    bw: object = None                    # v0.76: (upright JPEG) -> its black-and-white picture (JPEG) | None


KINDS: dict[str, Kind] = {}


def register(kind: Kind) -> None:
    """Adds a kind of image (for example tiles of grossing photos); slide labels are registered below."""
    KINDS[kind.key] = kind


def _slide_load(root, item):
    from . import slides as S
    try:
        return S.read_image(Path(root) / item, "LABEL")
    except S.SlideFormatError as e:
        raise ValueError(str(e)) from e


def _slide_parse(lines):
    from . import slides as S
    return S.parse_label_text(lines)[:2]


def _slide_root(conn):
    from . import indexshare
    return indexshare.local_path(_setting(conn, "slide_root"))


def _slide_bw(jpeg):
    from . import ocr
    return ocr.bw_label_jpeg(jpeg)


# v0.76 (Bojan, 2 Dec 2026): GLM-OCR reads every slide label twice – the original and its black-and-white picture
register(Kind(SLIDE, _slide_load, _slide_parse, _slide_root, "preparat nema sliku nalepnice", _slide_bw))


def _tile(name):
    def call(*a):
        from . import photo_ocr
        return getattr(photo_ocr, name)(*a)
    return call


# v0.63: pieces of grossing photos with a tag or a label in them (photo_ocr), read the same way
register(Kind("photo_tile", _tile("load"), _tile("parse"), _tile("root"), "fotografija nema deo sa tekstom"))


def read_text(jpeg: bytes, server: "LocalServer | None" = None) -> list[str]:
    """GLM-OCR's text lines on any image or crop of one (JPEG), on this computer. Raises ModelError."""
    return (server or shared_server()).read_lines(jpeg)


_SERVER: "LocalServer | None" = None


def shared_server() -> "LocalServer":
    """One model server per program (the worker and any other caller share it)."""
    global _SERVER
    if _SERVER is None:
        _SERVER = LocalServer()
    return _SERVER


# ---------------------------------------------------------------- the queue (department database)

def ensure_queue(conn) -> None:
    conn.executescript(QUEUE)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(ocr3_queue)")}
    missing = [c for c in _BW_COLS if c not in cols]
    if missing:
        with conn:
            for c in missing:
                storage.add_column(conn, "ocr3_queue", c, "TEXT")      # C3: PCs starting together


def enqueue(conn, items: list[tuple], now: str | None = None, kind: str = SLIDE) -> int:
    """(item, priority[, angle]) to be read: put in the queue; a reading done before is forgotten. `angle`: the
    clockwise turn that makes the picture upright (orient.py), the worker turns it before the model reads it."""
    if not items:
        return 0
    ensure_queue(conn)
    now = now or _utc()
    with conn:
        conn.executemany(
            "INSERT INTO ocr3_queue (kind, item, queued_at, priority, angle) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(kind, item) DO UPDATE SET queued_at = excluded.queued_at, priority = excluded.priority, "
            "angle = excluded.angle, claimed_by = NULL, claimed_at = NULL, read_at = NULL, read_by = NULL, "
            "device = NULL, case_c = NULL, code_c = NULL, text_c = NULL, error = NULL",
            [(kind, it[0], now, int(it[1]), int(it[2]) % 360 if len(it) > 2 and it[2] is not None else 0)
             for it in items])
    return len(items)


def queued(conn, kind: str = SLIDE) -> dict[str, tuple]:
    """item -> (queued_at, read_at) of everything of `kind` in the queue."""
    try:
        return {r[0]: (r[1], r[2]) for r in conn.execute(
            "SELECT item, queued_at, read_at FROM ocr3_queue WHERE kind = ?", (kind,))}
    except storage.Errors:
        return {}


def claim(conn, host: str, n: int = BATCH, now: datetime | None = None, kinds=None) -> list[tuple[str, str]]:
    """Takes up to `n` waiting (kind, item) for this computer, priority 0 first, then the newest."""
    ensure_queue(conn)
    kinds = list(kinds or KINDS)
    if not kinds:
        return []
    now = now or datetime.now(timezone.utc)
    stamp, stale = _utc(now), _utc(now - timedelta(minutes=CLAIM_MINUTES))
    marks = ",".join("?" * len(kinds))
    with conn:
        conn.execute(
            "UPDATE ocr3_queue SET claimed_by = ?, claimed_at = ? WHERE rowid IN (SELECT rowid FROM ocr3_queue "
            f"WHERE read_at IS NULL AND kind IN ({marks}) AND (claimed_by IS NULL OR claimed_at < ? OR "
            "claimed_by = ?) ORDER BY priority, queued_at DESC, item LIMIT ?)", (host, stamp, *kinds, stale, host, n))
        rows = conn.execute("SELECT kind, item, angle FROM ocr3_queue WHERE claimed_by = ? AND claimed_at = ? AND "
                            "read_at IS NULL ORDER BY priority, queued_at DESC, item", (host, stamp)).fetchall()
    return [Claimed(r[0], r[1], r[2] or 0) for r in rows]


class Claimed(tuple):
    """(kind, item) taken from the queue, with .angle: the turn to make the picture upright."""

    def __new__(cls, kind: str, item: str, angle: int = 0):
        t = super().__new__(cls, (kind, item))
        t.angle = angle
        return t


def finish(conn, item: str, host: str, dev: str, case: str | None, code: str | None, text: str,
           error: str | None = None, kind: str = SLIDE, bw: tuple | None = None) -> None:
    """The reading, written once: only by the computer that holds the claim. `bw` (case, code, text): v0.76, the
    reading of the black-and-white picture."""
    bw = tuple(bw) if bw is not None else (None, None, None)
    with conn:
        conn.execute("UPDATE ocr3_queue SET read_at = ?, read_by = ?, device = ?, case_c = ?, code_c = ?, "
                     "text_c = ?, error = ?, claimed_by = NULL, claimed_at = NULL, case_c_bw = ?, code_c_bw = ?, "
                     "text_c_bw = ? WHERE kind = ? AND item = ? AND claimed_by = ?",
                     (_utc(), host, dev, case, code, text, error, *bw, kind, item, host))


def release(conn, item: str, host: str, kind: str = SLIDE) -> None:
    """Gives an item back (its folder could not be reached from this computer, or the model failed)."""
    with conn:
        conn.execute("UPDATE ocr3_queue SET claimed_by = NULL, claimed_at = NULL "
                     "WHERE kind = ? AND item = ? AND claimed_by = ?", (kind, item, host))


def readings_since(conn, since: str = "", kind: str = SLIDE, bw: bool = False) -> list[tuple]:
    """(item, queued_at, read_at, read_by, device, case_c, code_c, text_c, error) read after `since`; with `bw`
    (v0.76) followed by case_c_bw, code_c_bw, text_c_bw."""
    extra = ", case_c_bw, code_c_bw, text_c_bw" if bw else ""
    try:
        if bw:
            ensure_queue(conn)
        return conn.execute("SELECT item, queued_at, read_at, read_by, device, case_c, code_c, text_c, error"
                            f"{extra} FROM ocr3_queue WHERE kind = ? AND read_at IS NOT NULL AND read_at >= ? "
                            "ORDER BY read_at", (kind, since)).fetchall()
    except storage.Errors:
        return []


def taken(conn, items: list[str], kind: str = SLIDE) -> None:
    """Readings the asking computer took into its own index: off the queue."""
    if items:
        with conn:
            conn.executemany("DELETE FROM ocr3_queue WHERE kind = ? AND item = ? AND read_at IS NOT NULL",
                             [(kind, i) for i in items])


def counts(conn, kind: str | None = None) -> dict:
    """How many items wait for the third reading, and how many of them a computer is reading now."""
    try:
        r = conn.execute("SELECT SUM(read_at IS NULL), SUM(read_at IS NULL AND claimed_by IS NOT NULL) "
                         "FROM ocr3_queue" + (" WHERE kind = ?" if kind else ""), (kind,) if kind else ()).fetchone()
    except storage.Errors:
        return {"waiting": 0, "reading": 0}
    return {"waiting": r[0] or 0, "reading": r[1] or 0}


# ---------------------------------------------------------------- the worker

class Worker:
    """Takes items from the queue and reads them with the model on this computer, until stopped. Used by the
    open program and by Sinoptik without a window (--indeksiranje); it opens its own connection to the
    department database (`connect()`), as it runs on its own thread. `roots(kind_key) -> folder | None`
    overrides where the items are (the slide folder set on this computer); else Kind.root(conn)."""

    def __init__(self, connect, roots=None, host: str | None = None, server: LocalServer | None = None,
                 log=print, read_lines=None):
        self.connect, self.roots = connect, roots
        self.host = host or hostname()
        self.server = server or shared_server()
        self.read_lines = read_lines or self.server.read_lines
        self.log = log
        self.done = 0
        self.last_error: str | None = None
        self.failures: dict[tuple, int] = {}            # C55: (kind, item) -> times the model failed on it
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _root(self, conn, kind: Kind):
        got = self.roots(kind.key) if self.roots is not None else None
        return got or kind.root(conn)

    @staticmethod
    def _folder_roots(conn, key: str) -> list[str]:
        """v0.66: the source folders (sources.py) whose items a kind carries, as this computer reaches them."""
        from . import sources
        from .indexshare import local_path
        kind = sources.SLIDES if key == SLIDE else sources.PHOTOS
        mem = sources.current(kind)
        items = mem or sources.folders(conn, kind)
        return [f.local or local_path(f.path) for f in items]

    def _where(self, conn, kind: Kind, item: str, cache: dict) -> tuple[str | None, str]:
        """(folder, item under that folder): v0.66 items are '<folder id>:<path>' (sources.gkey); an item without a
        folder id is under the kind's one folder of old."""
        from . import sources
        src, rest = sources.split(item)
        if src is None:
            if ("", kind.key) not in cache:
                cache[("", kind.key)] = self._root(conn, kind)
            return cache[("", kind.key)], item
        if src not in cache:
            f = sources.by_id(src) or sources.get(conn, src)
            if f is None or f.removed_at:
                cache[src] = None
            else:
                from .indexshare import local_path
                cache[src] = f.local or local_path(f.path)
        return cache[src], rest

    def step(self, conn) -> int:
        """One batch: claim, read, write. Returns how many items were read."""
        dev = device(self.server.root)
        model = (local_files(self.server.root)[1] or Path("")).name
        beat(conn, self.host, dev, self.done, model)
        n = 0
        roots: dict = {}
        kinds = []
        for key, kind in KINDS.items():                  # v0.63: a kind whose folder is away here is not taken
            if key != SLIDE:                             # (slides keep saying why below)
                places = [self._root(conn, kind)] + self._folder_roots(conn, key)
                if not any(p and Path(p).exists() for p in places):
                    continue
            kinds.append(key)
        for got in claim(conn, self.host, kinds=kinds):
            key, item = got
            kind = KINDS.get(key)
            if self._stop.is_set() or kind is None:
                release(conn, item, self.host, key)
                continue
            root, local_item = self._where(conn, kind, item, roots)
            if not root or not Path(root).exists():          # the share is away: give it back, try later
                release(conn, item, self.host, key)
                self.last_error = f"Folder {root or '(nije podešen)'} nije dostupan na ovom računaru."
                continue
            try:
                jpeg = kind.load(root, local_item)
            except Exception as e:                           # noqa: BLE001 - C55: a broken file of that item
                finish(conn, item, self.host, dev, None, None, "", f"slika ne može da se pročita ({e})", key)
                continue
            if not jpeg:
                finish(conn, item, self.host, dev, None, None, "", kind.missing, key)
                continue
            if got.angle:                                    # upright before reading (orient.py, v0.60)
                from .orient import turn_jpeg
                try:
                    jpeg = turn_jpeg(jpeg, got.angle) or jpeg
                except Exception:                            # noqa: BLE001 - read as it is
                    pass
            try:
                lines = self.read_lines(jpeg)
                bw = None
                if kind.bw is not None:                      # v0.76: then its black-and-white picture
                    try:
                        picture = kind.bw(jpeg)
                    except Exception:
                        picture = None
                    try:
                        got_bw = self.read_lines(picture) if picture else []
                    except PictureError:                     # only the black-and-white picture is unusable
                        got_bw = []
                    bw = (*kind.parse(got_bw), "\n".join(got_bw)) if got_bw else (None, None, "")
            except PictureError as e:                        # C55: finished with the error, the queue goes on
                finish(conn, item, self.host, dev, None, None, "", f"slika ne može da se pročita ({e})", key)
                continue
            except ModelDown as e:
                release(conn, item, self.host, key)
                self.last_error = str(e)
                raise
            except ModelError as e:                          # the model failed on this item: counted (C55)
                tries = self.failures.get((key, item), 0) + 1
                if tries >= MAX_ITEM_FAILURES:
                    self.failures.pop((key, item), None)
                    finish(conn, item, self.host, dev, None, None, "",
                           f"model nije uspeo da pročita ({tries} puta): {e}", key)
                    self.log(f"Treće čitanje ({ENGINE_NAME}): {item} preskočen posle {tries} neuspela pokušaja "
                             f"({e}).")
                    continue
                self.failures[(key, item)] = tries
                release(conn, item, self.host, key)
                self.last_error = str(e)
                raise
            self.failures.pop((key, item), None)
            case, code = kind.parse(lines)
            finish(conn, item, self.host, dev, case, code, "\n".join(lines), None, key, bw)
            n += 1
            self.done += 1
        if n:
            beat(conn, self.host, dev, self.done, model)
        return n

    def run(self, idle: float = 30.0) -> None:
        conn = None
        while not self._stop.is_set():
            n = 0
            try:
                if conn is None:
                    conn = self.connect()
                n = self.step(conn)
                if n:
                    self.last_error = None
            except ModelError as e:
                self.log(f"Treće čitanje ({ENGINE_NAME}): {e}")
                self._stop.wait(300)                          # the model would not start: try again in 5 minutes
                continue
            except storage.Errors as e:
                self.last_error = f"baza nije dostupna ({e})"
                try:
                    conn.close()
                except Exception:
                    pass
                conn = None
            except Exception as e:                            # noqa: BLE001 - C55: logged, the reader goes on
                from . import errorhook
                if errorhook.log_exception(e, f"treće čitanje ({ENGINE_NAME})"):
                    self.log(f"Treće čitanje ({ENGINE_NAME}): neočekivana greška {type(e).__name__}: {e}")
                self.last_error = f"{type(e).__name__}: {e}"
                try:                                          # a fresh connection next time
                    conn.close()
                except Exception:
                    pass
                conn = None
            if not n:
                self._stop.wait(idle)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        self.server.stop()

    def start(self) -> "Worker":
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self.run, name="ocr3", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()


__all__ = ["LocalServer", "Worker", "Kind", "register", "read_text", "installed", "enabled_here", "set_enabled",
           "enqueue", "claim", "finish", "release", "readings_since", "taken", "counts", "workers", "ModelError",
           "SLIDE"]
