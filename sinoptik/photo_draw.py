"""Drawing on grossing photos (P13, coordinator's design of 4 Dec 2026): lines, arrows, freehand, rectangles,
ellipses, text, numbered cassette markers and rulers in mm, drawn over a photo and kept as vector data. The photo
file is never touched: the drawing lives in the department database and is drawn over the photo whenever BRPIS shows
it; „Sačuvaj kopiju sa crtežom” writes a flattened copy only where the user picks (never into a photo folder).

    photo_drawings      one row per photo: photo_key (the key BRPIS already gives a photo – sources.gkey,
                        '<folder id>:<path under the folder>'; a photo outside every photo folder: its full path),
                        case_number, the file's name and size (to notice a replaced file), the shapes as JSON, the
                        photo's scale px_per_mm (None until the user sets it), who saved last and when, rev.
    photo_drawings_log  append-only: every save with its shapes, who and when (UPDATE/DELETE refused by triggers).

A shape is a dict:  t  kind (KINDS)        c  colour token of ui/theme.py (COLOURS)
                    p  points [[x, y], …] in pixels of the photo as shown (EXIF orientation applied)
                    s  text (text label, cassette marker)     w  line width in photo pixels
Two points for line, arrow, rect, ellipse and ruler; one for text and marker; many for freehand.

Who draws: whoever may give photos to cases today (auth UI option "photo_assign"); everyone else who sees the photo
sees the drawing. Lengths are in mm (v0.57). No Qt here: the window is sinoptik/ui/photo_draw.py.
"""
from __future__ import annotations

import json
import math
import os
import re
import socket
from datetime import datetime
from pathlib import Path

KINDS = {"line": "Linija", "arrow": "Strelica", "free": "Slobodno", "rect": "Pravougaonik", "ellipse": "Elipsa",
         "text": "Tekst", "marker": "Oznaka kalupa", "ruler": "Lenjir (mm)"}
TWO_POINTS = ("line", "arrow", "rect", "ellipse", "ruler")
ONE_POINT = ("text", "marker")
COLOURS = {"draw_red": "Crvena", "draw_yellow": "Žuta", "draw_green": "Zelena", "draw_blue": "Plava",
           "draw_white": "Bela"}
DEFAULT_COLOUR = "draw_yellow"
MAX_SHAPES = 500
MAX_POINTS = 4000                  # of one freehand stroke
MAX_TEXT = 80
MIN_MM, MAX_MM = 0.1, 2000.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS photo_drawings (
    photo_key   TEXT PRIMARY KEY,
    case_number TEXT,
    file_name   TEXT,
    file_size   INTEGER,
    shapes      TEXT NOT NULL DEFAULT '[]',
    px_per_mm   REAL,
    by_user     TEXT,
    by_name     TEXT,
    at          TEXT NOT NULL,
    rev         INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_photo_drawings_case ON photo_drawings(case_number);
CREATE TABLE IF NOT EXISTS photo_drawings_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    photo_key  TEXT NOT NULL,
    case_number TEXT,
    shapes     TEXT NOT NULL,
    px_per_mm  REAL,
    by_user    TEXT,
    by_name    TEXT,
    at         TEXT NOT NULL,
    host       TEXT
);
CREATE INDEX IF NOT EXISTS idx_photo_drawings_log_key ON photo_drawings_log(photo_key);
CREATE TRIGGER IF NOT EXISTS photo_drawings_log_no_update BEFORE UPDATE ON photo_drawings_log
    BEGIN SELECT RAISE(ABORT, 'photo_drawings_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS photo_drawings_log_no_delete BEFORE DELETE ON photo_drawings_log
    BEGIN SELECT RAISE(ABORT, 'photo_drawings_log is append-only'); END;
"""


class DrawError(Exception):
    """What the window must tell the user."""


class Conflict(DrawError):
    """Someone saved the drawing of this photo on another computer since it was opened here."""

    def __init__(self, who: str, at: str):
        super().__init__(f"Crtež ove fotografije je u međuvremenu sačuvao/la {who or 'neko drugi'} "
                         f"({at[8:10]}.{at[5:7]}. u {at[11:16]}).")
        self.who, self.at = who, at


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _host() -> str:
    try:
        return socket.gethostname()
    except OSError:
        return ""


def create(conn) -> None:
    """The two tables (CaseDB.upgrade, at every start, before live.create)."""
    conn.executescript(SCHEMA)


def may_draw(user) -> bool:
    """Whoever may give photos to cases (auth.UI_OPTIONS "photo_assign", on this PC's workplace)."""
    from .auth import ui_visible
    return ui_visible(user, "photo_assign")


# ---------------------------------------------------------------- the photo's key
def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(p)))


def photo_key(path: str | Path, folders=None) -> str:
    """The key of a photo file: sources.gkey of the photo folder that holds it (the key photo_assign uses), else its
    full path."""
    from . import sources
    folders = sources.current(sources.PHOTOS) if folders is None else folders
    full = _norm(str(path))
    best = None
    for f in folders:
        root = _norm(f.where)
        if full.startswith(root.rstrip(os.sep) + os.sep) and (best is None or len(root) > len(best[1])):
            best = (f, root)
    if best is None:
        return str(Path(path))
    rel = os.path.relpath(os.path.abspath(str(path)), os.path.abspath(best[0].where)).replace(os.sep, "/")
    return best[0].gkey(rel)


def in_photo_folder(path: str | Path, folders=None) -> bool:
    """A copy must never be written into a photo folder: the index would take it for a new photo of the case."""
    from . import sources
    folders = sources.current(sources.PHOTOS) if folders is None else folders
    full = _norm(str(path))
    return any(full.startswith(_norm(f.where).rstrip(os.sep) + os.sep) for f in folders)


# ---------------------------------------------------------------- shapes
def _num(v) -> float:
    x = float(v)
    if not math.isfinite(x):
        raise ValueError("not finite")
    return round(x, 1)


def clean_shape(s: dict) -> dict:
    """A shape as it is stored (unknown keys dropped); ValueError for one that cannot be drawn."""
    t = s.get("t")
    if t not in KINDS:
        raise ValueError(f"unknown kind {t!r}")
    pts = [[_num(x), _num(y)] for x, y in (s.get("p") or [])][:MAX_POINTS]
    need = 2 if t in TWO_POINTS else 1
    if len(pts) < need:
        raise ValueError(f"{t}: too few points")
    if t in TWO_POINTS:
        pts = pts[:2]
    elif t in ONE_POINT:
        pts = pts[:1]
    out = {"t": t, "c": s.get("c") if s.get("c") in COLOURS else DEFAULT_COLOUR, "p": pts}
    if t in ONE_POINT:
        text = " ".join(str(s.get("s") or "").split())[:MAX_TEXT]
        if not text:
            raise ValueError(f"{t}: no text")
        out["s"] = text
    if s.get("w"):
        out["w"] = max(1.0, min(200.0, _num(s["w"])))
    return out


def clean_shapes(shapes) -> list[dict]:
    out = []
    for s in list(shapes or [])[:MAX_SHAPES]:
        try:
            out.append(clean_shape(s))
        except (TypeError, ValueError, AttributeError):
            continue
    return out


def length_px(shape: dict) -> float:
    (x1, y1), (x2, y2) = shape["p"][:2]
    return math.hypot(x2 - x1, y2 - y1)


def length_mm(shape: dict, px_per_mm: float | None) -> float | None:
    if not px_per_mm:
        return None
    return length_px(shape) / px_per_mm


def mm_text(mm: float | None) -> str:
    """12.34 -> '12,3 mm'; 125.6 -> '126 mm'; None -> '? mm'."""
    if mm is None:
        return "? mm"
    return (f"{mm:.1f}" if mm < 100 else f"{mm:.0f}").replace(".", ",") + " mm"


def scale_from(length_pixels: float, mm: float) -> float:
    """px_per_mm from a line drawn over a known length."""
    if not (MIN_MM <= mm <= MAX_MM):
        raise DrawError(f"Dužina mora biti između {MIN_MM:g} i {MAX_MM:g} mm.".replace(".", ","))
    if length_pixels < 5:
        raise DrawError("Linija za razmeru je prekratka – povucite je preko cele poznate dužine.")
    return length_pixels / mm


def cassette_keys(text: str) -> list[str]:
    """The cassette keys of a „Ključ kaseta” text: 'A1 – tumor; A2-A3 margina; B1 limfni čvor' -> ['A1', 'A2',
    'A3', 'B1'] (order kept, no repeats)."""
    out: list[str] = []
    for line in re.split(r"[;\n]+", text or ""):
        line = line.strip()
        m = re.match(r"^([A-Za-z]{1,2})\s?(\d{1,3})(?:\s*[-–]\s*(?:[A-Za-z]{1,2})?\s?(\d{1,3})\b)?", line)
        if not m:
            continue
        letters, a, b = m.group(1).upper(), int(m.group(2)), int(m.group(3) or m.group(2))
        if b < a or b - a > 50:
            b = a
        for i in range(a, b + 1):
            k = f"{letters}{i}"
            if k not in out:
                out.append(k)
    return out


def next_marker(shapes: list[dict], keys: list[str]) -> str:
    """The first cassette key not yet marked on this photo; without keys, the next number."""
    used = {s.get("s") for s in shapes if s.get("t") == "marker"}
    for k in keys:
        if k not in used:
            return k
    n = 1
    while str(n) in used:
        n += 1
    return str(n)


# ---------------------------------------------------------------- the record
def get(conn, key: str) -> dict | None:
    r = conn.execute("SELECT * FROM photo_drawings WHERE photo_key=?", (key,)).fetchone()
    if r is None:
        return None
    d = dict(r)
    try:
        d["shapes"] = clean_shapes(json.loads(d["shapes"] or "[]"))
    except ValueError:
        d["shapes"] = []
    return d


def save(conn, user, key: str, shapes, px_per_mm: float | None = None, case_number: str | None = None,
         file_name: str | None = None, file_size: int | None = None, expected_rev: int | None = None) -> int:
    """Stores the drawing of a photo and a row of the log; returns the new rev. expected_rev: the rev the window
    loaded (0 or None = there was none) – another computer's save in the meantime raises Conflict."""
    if not may_draw(user):
        raise DrawError("Crta ko sme da dodeljuje fotografije slučajevima.")
    shapes = clean_shapes(shapes)
    if px_per_mm is not None and not (px_per_mm > 0 and math.isfinite(px_per_mm)):
        raise DrawError("Razmera nije ispravna.")
    username = getattr(user, "username", None)
    name = getattr(user, "display", None)
    data = json.dumps(shapes, ensure_ascii=False, separators=(",", ":"))
    now = _now()
    with conn:
        old = conn.execute("SELECT rev, by_name, by_user, at FROM photo_drawings WHERE photo_key=?",
                           (key,)).fetchone()
        if old is not None and expected_rev is not None and old["rev"] != expected_rev:
            raise Conflict(old["by_name"] or old["by_user"] or "", old["at"])
        if old is None and expected_rev:
            raise DrawError("Crtež ove fotografije je obrisan na drugom računaru.")
        rev = (old["rev"] + 1) if old is not None else 1
        conn.execute("INSERT OR REPLACE INTO photo_drawings (photo_key, case_number, file_name, file_size, shapes, "
                     "px_per_mm, by_user, by_name, at, rev) VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (key, case_number, file_name, file_size, data, px_per_mm, username, name, now, rev))
        conn.execute("INSERT INTO photo_drawings_log (photo_key, case_number, shapes, px_per_mm, by_user, by_name, "
                     "at, host) VALUES (?,?,?,?,?,?,?,?)",
                     (key, case_number, data, px_per_mm, username, name, now, _host()))
    return rev


def log(conn, key: str) -> list[dict]:
    rows = conn.execute("SELECT id, photo_key, by_user, by_name, at, px_per_mm, shapes FROM photo_drawings_log "
                        "WHERE photo_key=? ORDER BY id", (key,))
    return [dict(r) for r in rows]


def drawn_keys(conn, keys) -> set[str]:
    """Which of the keys have a drawing with at least one shape (the photo list marks them)."""
    keys = list(keys)
    out: set[str] = set()
    for i in range(0, len(keys), 400):
        part = keys[i:i + 400]
        rows = conn.execute(f"SELECT photo_key FROM photo_drawings WHERE shapes<>'[]' AND photo_key IN "
                            f"({','.join('?' * len(part))})", part)
        out |= {r[0] for r in rows}
    return out


def replaced(record: dict | None, path: str | Path) -> bool:
    """True when the file is not the one the drawing was made on (another size): the window warns."""
    if not record or record.get("file_size") is None:
        return False
    try:
        return os.path.getsize(path) != record["file_size"]
    except OSError:
        return False
