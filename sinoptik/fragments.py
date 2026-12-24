"""Fragment count (I2): the pieces of tissue on a scanned slide against the number in the gross description.

Slide side (tissue.py): on the computer that indexes the slides, a counter in the background takes each newly
indexed slide, one at a time, reads its low-zoom scan (never the full resolution) and keeps the area of every piece
of tissue in the department database (table slide_fragments, one row per slide, keyed like slide_index: gkey).
Slides scanned before the feature first ran are counted only when the Administrator asks for it.

Gross side (described): the number of pieces of the slide's block, read from the case's Makroskopski opis:
  1. a count per cassette in „Ključ kaseta” – "1 – 3 fragmenta", "K2: 2 isečka", "kalup 1 – …", and A1 … An when
     every code has the same letter (A3 = Kalup 3); "A2–A4 po 1 fragment" gives 1 to each;
  2. the number's own total – „Broj delova tkiva”, or else exactly one count in the text („3 fragmenta”, „dva
     isečka”, „4 cilindra tkiva”) – but only when that number has one cassette.
A range case (11123-11128/26) uses the box of the slide's own number. Nothing is compared when the count cannot be
read with confidence: an ex tempore slide, a cassette the label readers were not sure of, two different counts,
„do 3”, „oko”, „više od”, „nekoliko”, „multipli / brojni / sitni fragmenti”.

Comparison (judge): serial sections put the same pieces on a slide several times, so a whole multiple of the
described number is fine. Fewer pieces than described is a warning (tissue may be lost); more is shown as
information, and is a warning only when the Administrator says so. It never blocks anything.
"""
from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime

from . import storage
from . import tissue

# ---------------------------------------------------------------- Administrator settings (department database)
ENABLED_KEY = "fragments_enabled"          # '0' = off; default on
MIN_AREA_KEY = "fragments_min_area_mm2"    # smallest piece that counts, mm²
WARN_MORE_KEY = "fragments_warn_more"      # '1' = more pieces than described (not a multiple) is a warning too
SINCE_KEY = "fragments_since"              # the day the counter first ran: older slides only on request
ALL_KEY = "fragments_all"                  # '1' = the Administrator asked for the older slides as well
MIN_AREA_DEFAULT = 0.05
MIN_AREA_RANGE = (0.005, 5.0)
PAUSE_SECONDS = 1.0                        # between two slides: the folder's computer is never kept busy
IDLE_SECONDS = 60.0                        # nothing to count: look again after this

SCHEMA = """
CREATE TABLE IF NOT EXISTS slide_fragments (
    slide       TEXT PRIMARY KEY,          -- the slide as in slide_index of the department database (gkey)
    areas       TEXT,                      -- JSON list of the pieces' areas in mm², largest first; NULL = not counted
    mpp         REAL,                      -- µm per pixel of the picture the count was made on
    version     INTEGER NOT NULL,          -- tissue.VERSION of the method
    error       TEXT,                      -- why the slide could not be counted
    counted_at  TEXT NOT NULL,
    counted_by  TEXT
);
"""
_LIVE_AREA = "slides"                      # live.SLIDES: every open program redraws its slide panel


def ensure(conn) -> None:
    """The table and its live-refresh triggers (as live.py makes them for the other tables)."""
    conn.executescript(SCHEMA)
    has_changes = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'changes'").fetchone()
    if has_changes:
        bump = f"UPDATE changes SET n = n + 1, at = datetime('now') WHERE area = '{_LIVE_AREA}';"
        for ev in ("INSERT", "UPDATE", "DELETE"):
            conn.execute(f"CREATE TRIGGER IF NOT EXISTS live_slide_fragments_{ev.lower()} AFTER {ev} ON "
                         f"slide_fragments BEGIN {bump} END")
    conn.commit()


def _setting(conn, key: str, default: str | None = None) -> str | None:
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    except storage.Errors:
        return default
    return row[0] if row and row[0] is not None else default


def _put(conn, key: str, value: str | None) -> None:
    with conn:
        if value is None:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        else:
            conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET "
                         "value = excluded.value", (key, value))


@dataclass
class Settings:
    enabled: bool = True
    min_area: float = MIN_AREA_DEFAULT
    warn_more: bool = False
    since: str | None = None
    all_slides: bool = False


def settings(conn) -> Settings:
    try:
        area = float(str(_setting(conn, MIN_AREA_KEY, "") or MIN_AREA_DEFAULT).replace(",", "."))
    except ValueError:
        area = MIN_AREA_DEFAULT
    area = min(max(area, MIN_AREA_RANGE[0]), MIN_AREA_RANGE[1])
    return Settings(enabled=_setting(conn, ENABLED_KEY, "1") != "0", min_area=area,
                    warn_more=_setting(conn, WARN_MORE_KEY, "0") == "1", since=_setting(conn, SINCE_KEY),
                    all_slides=_setting(conn, ALL_KEY, "0") == "1")


def _need_admin(user) -> None:
    from . import auth
    if user is not None and not user.can("settings"):
        raise auth.AuthError("Podešavanja broja fragmenata menja samo administrator.")


def save_settings(conn, user=None, *, enabled: bool | None = None, min_area: float | None = None,
                  warn_more: bool | None = None, all_slides: bool | None = None) -> Settings:
    _need_admin(user)
    if enabled is not None:
        _put(conn, ENABLED_KEY, "1" if enabled else "0")
    if min_area is not None:
        _put(conn, MIN_AREA_KEY, f"{min(max(float(min_area), MIN_AREA_RANGE[0]), MIN_AREA_RANGE[1]):g}")
    if warn_more is not None:
        _put(conn, WARN_MORE_KEY, "1" if warn_more else "0")
    if all_slides is not None:
        _put(conn, ALL_KEY, "1" if all_slides else "0")
    return settings(conn)


def count_again(conn, user=None) -> int:
    """Every slide is counted again (the Administrator, after the method or the slides changed)."""
    _need_admin(user)
    ensure(conn)
    with conn:
        return conn.execute("DELETE FROM slide_fragments").rowcount


# ---------------------------------------------------------------- results
def record(conn, slide: str, areas: list[float] | None, mpp: float | None = None, error: str | None = None,
           by: str | None = None) -> None:
    with conn:
        conn.execute(
            "INSERT INTO slide_fragments (slide, areas, mpp, version, error, counted_at, counted_by) "
            "VALUES (?,?,?,?,?,?,?) ON CONFLICT(slide) DO UPDATE SET areas = excluded.areas, mpp = excluded.mpp, "
            "version = excluded.version, error = excluded.error, counted_at = excluded.counted_at, "
            "counted_by = excluded.counted_by",
            (slide, json.dumps(areas) if areas is not None else None, mpp, tissue.VERSION, error,
             datetime.now().isoformat(timespec="seconds"), by))


def results(conn, slides: list[str]) -> dict[str, dict]:
    """slide -> {'areas': [...] or None, 'error': text or None} for the slides that were counted."""
    out: dict[str, dict] = {}
    if not slides:
        return out
    try:
        for i in range(0, len(slides), 500):
            part = slides[i:i + 500]
            for slide, areas, err in conn.execute(
                    f"SELECT slide, areas, error FROM slide_fragments WHERE slide IN ({','.join('?' * len(part))})",
                    part):
                try:
                    got = json.loads(areas) if areas else None
                except ValueError:
                    got = None
                out[slide] = {"areas": got, "error": err}
    except storage.Errors:
        pass
    return out


def counts(conn) -> dict:
    """How many slides were counted, and how many could not be."""
    try:
        r = conn.execute("SELECT COUNT(*), SUM(areas IS NULL) FROM slide_fragments").fetchone()
    except storage.Errors:
        return {"counted": 0, "failed": 0}
    return {"counted": (r[0] or 0) - (r[1] or 0), "failed": r[1] or 0}


# ---------------------------------------------------------------- the gross description
_WORDS = {"jedan": 1, "jedna": 1, "jedno": 1, "dva": 2, "dve": 2, "dvije": 2, "tri": 3, "cetiri": 4, "pet": 5,
          "sest": 6, "sedam": 7, "osam": 8, "devet": 9, "deset": 10, "jedanaest": 11, "dvanaest": 12}
# fragment(a/i/ata) but not fragmentovan/fragmentisan; isečak/isečka/isečaka/isečci; komad/komadić; cilindar/cilindra;
# uzorak/uzorka/uzoraka; bioptat; deo/dela/delova only with „tkiva” after it
_NOUN = (r"(?:fragment(?!ovan|isan|ira)\w*|ise[cč]a?k\w*|ise[cč]ci|komad\w*|cilinda?r\w*|uzora?k\w*|bioptat\w*"
         r"|(?:deo|dela|delova|dijela|dijelova)\s+tkiva)")
_UNITS = {"mm", "cm", "g", "ml", "x", "×", "do", "od", "i", "a", "sa", "u"}
_VAGUE = {"do", "oko", "preko", "najmanje", "nekoliko", "par", "desetak", "vise", "više", "manje", "bar",
          "barem", "multipli", "multiplih", "brojni", "brojnih", "mnogobrojni", "sitni", "sitnih",
          "sitnijih", "mnostvo", "mnoštvo", "veci", "veći", "vise-manje"}
_TOKEN = re.compile(r"[\w×]+(?:-[\w]+)?|[-–]")


def _fold(text: str) -> str:
    """Lower case without the Serbian marks (č ć š ž đ → c c s z dj)."""
    t = (text or "").lower().replace("đ", "dj")
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


def _number(tok: str) -> int | None:
    if tok.isdigit():
        n = int(tok)
        return n if 0 < n <= 99 else None
    return _WORDS.get(tok)


@dataclass
class Found:
    counts: list[int]              # every clear count found ("po N" counts are marked in `each`)
    vague: bool = False            # a quantity that is not a number („nekoliko”, „do 3”, „multipli”)
    each: bool = False             # „po N” – N for each of the cassettes named


def scan_text(text: str) -> Found:
    """Every count of pieces in a text: a numeral or number word, at most two describing words, then a noun for a
    piece of tissue. A noun with a vague word before it, or a number with „do/oko/više od” before it, is vague."""
    folded = _fold(text)
    out = Found([])
    for m in re.finditer(r"\b" + _NOUN, folded):
        lead = re.split(r"[.;:!?\n()](?:\s|$)", folded[max(0, m.start() - 80):m.start()])[-1]
        before = _TOKEN.findall(lead)
        n, skipped = None, 0
        for i in range(len(before) - 1, -1, -1):
            tok = before[i]
            num = _number(tok)
            if num is not None:
                prev = before[i - 1] if i else ""
                prev2 = before[i - 2] if i > 1 else ""
                if prev in _VAGUE or prev in ("-", "–", "x", "×") or (prev == "od" and prev2 in ("vise", "manje")):
                    out.vague = True
                elif prev == "po":
                    out.each = True
                    n = num
                else:
                    n = num
                break
            if tok in _VAGUE:
                out.vague = True
                break
            if any(ch.isdigit() for ch in tok) or tok in _UNITS or tok in ("-", "–") or skipped >= 2:
                break
            skipped += 1
        if n is not None:
            out.counts.append(n)
    return out


def text_count(text: str) -> int | None:
    """The one count of pieces in a text, or None (none, several different ones, or a vague one)."""
    f = scan_text(text)
    if f.vague or not f.counts or len(set(f.counts)) != 1:
        return None
    return f.counts[0]


_DESIGNATOR = re.compile(
    r"^\s*(?:(?:kalup|kaseta|kasetica|blok|k)\.?\s*(?:br\.?\s*)?)?([a-z]{0,2})\s*(\d{1,2})"
    r"(?:\s*[-–]\s*(?:([a-z]{0,2})\s*)?(\d{1,2}))?(?=\s*[-–:.)=,]|\s+\D|$)")


def cassette_counts(key: str) -> dict[int, int]:
    """Kalup number -> pieces, from a cassette key: one entry per segment (split at ';' and new lines) that starts
    with a cassette code and has one clear count. Letter codes count only when every code has the same letter
    (A3 = Kalup 3); a code range needs „po N”. {} when nothing can be read with confidence."""
    out: dict[int, int] = {}
    letters: set[str] = set()
    for seg in re.split(r"[;\n]+", _fold(key or "")):
        if not seg.strip():
            continue
        if re.match(r"^\s*\S+\s+" + _NOUN, seg) and _number(seg.split()[0]) is not None:
            continue                                 # "3 fragmenta …": a count, not a cassette code
        m = _DESIGNATOR.match(seg)
        if not m:
            continue
        letter, a = m.group(1) or "", int(m.group(2))
        b = int(m.group(4)) if m.group(4) and (m.group(3) or letter) == letter else a
        rest = seg[m.end():]
        if m.group(4) and re.match(r"\s*(?:[^\W\d]+,?\s+){0,2}" + _NOUN, rest):
            b, rest = a, seg[m.start(4):]            # "1 – 3 fragmenta": cassette 1, three pieces
        letters.add(letter)
        f = scan_text(rest)
        if f.vague or not f.counts or len(set(f.counts)) != 1:
            continue
        if b > a and not f.each:
            continue                                 # "A2–A4 – 3 fragmenta": not known per cassette
        for k in range(a, max(a, b) + 1):
            if k in out and out[k] != f.counts[0]:
                out[k] = -1                          # named twice with different counts
            else:
                out[k] = f.counts[0]
    if len({x for x in letters if x}) > 1 or ("" in letters and len(letters) > 1):
        return {}                                    # A1, B1 …: which is Kalup 1 is not known
    return {k: v for k, v in out.items() if v > 0}


def _int(v) -> int | None:
    try:
        n = int(float(str(v).replace(",", "."))) if v not in (None, "") else None
    except ValueError:
        return None
    return n if n and n > 0 else None


def box_total(box: dict) -> int | None:
    """The number of pieces of one number's Makroskopski opis: „Broj delova tkiva”, else one clear count in the
    description (or in the container label line)."""
    n = _int((box or {}).get("gross_pieces"))
    if n:
        return n
    texts = [str((box or {}).get(k) or "") for k in ("gross_description", "gross_label")]
    found = [text_count(t) for t in texts if t.strip()]
    vague = any(scan_text(t).vague for t in texts)
    found = [x for x in found if x]
    if vague or not found or len(set(found)) != 1:
        return None
    return found[0]


def _code_no(code: str | None) -> int | None:
    """Kalup number of a label code ('000003' -> 3); 0 for 00000 (a reading error); None for EXT or nothing."""
    from .slides import clean_code
    c = clean_code(code)
    if not c or "EXT" in c.upper():
        return None
    return int(c) if c.isdigit() else None


def described(box: dict | None, code: str | None, codes_of_number: list[str | None]) -> int | None:
    """Pieces the gross description gives for the slide of cassette `code` of this number (None: not known).
    `codes_of_number` are the cassette codes of every slide of the same number (to tell a one-cassette number)."""
    if not box:
        return None
    k = _code_no(code)
    if k is None:
        return None
    from .wording import count_cassettes
    key = str(box.get("gross_cassettes") or "")
    per = cassette_counts(key)
    if k and k in per:
        return per[k]
    n_key = count_cassettes(key) if key.strip() else None
    seen = {c for c in (_code_no(x) for x in codes_of_number) if c}
    one = n_key == 1 if n_key else len(seen) <= 1
    if not one or (k and seen and k not in seen):
        return None
    if n_key == 1 and per:
        return next(iter(per.values()))
    return box_total(box)


# ---------------------------------------------------------------- the badge
@dataclass
class Badge:
    text: str                  # shown under the slide ('' = nothing to show)
    warn: bool = False         # in the warning colour
    tip: str = ""              # one line for the tooltip
    described: int | None = None
    pieces: int | None = None


def judge(desc: int | None, pieces: int | None, warn_more: bool = False) -> Badge:
    if pieces is None:
        return Badge("")
    if desc is None:
        return Badge("", tip=f"Fragmenti na preparatu: {pieces} (broj u makroskopskom opisu nije pročitan)",
                     pieces=pieces)
    text = f"Fragmenti: opis {desc}, preparat {pieces}"
    if pieces == desc:
        return Badge(text, tip=f"{text} – slaže se", described=desc, pieces=pieces)
    if pieces > desc and pieces % desc == 0:
        k = pieces // desc
        return Badge(f"{text} ({k} preseka)", tip=f"{text} – verovatno {k} preseka istih fragmenata",
                     described=desc, pieces=pieces)
    if pieces < desc:
        return Badge(text, True, f"{text} – na preparatu je MANJE fragmenata nego u opisu (tkivo je možda "
                                 "izgubljeno ili se fragmenti dodiruju); proverite preparat", desc, pieces)
    return Badge(text, warn_more, f"{text} – na preparatu je više fragmenata nego u opisu (fragment se možda "
                                  "raspao na preparatu)", desc, pieces)


def badges(conn, slides: list, answers: dict | None, case_number: str) -> dict[str, Badge]:
    """folder -> Badge for the slides of an open case (slides.Slide with .folder, .case_number, .code,
    .code_unsure). `answers` are the case's answers (Makroskopski opis of every number of a range)."""
    from . import casenum, gross
    from .slides import normalise_case
    try:
        st = settings(conn)
    except Exception:
        return {}
    if not st.enabled or not slides:
        return {}
    got = results(conn, [sl.folder for sl in slides])
    if not got:
        return {}
    nums = [normalise_case(n) for n in casenum.case_numbers(case_number or "", saved=True)] or [normalise_case(case_number)]
    boxes: dict[str | None, dict] = {}
    for pos, num, box in gross.boxes(answers or {}):
        key = normalise_case(num) if num else (nums[pos - 1] if pos - 1 < len(nums) else None)
        boxes[key] = box
    codes: dict[str | None, list] = {}
    for sl in slides:
        codes.setdefault(sl.case_number, []).append(sl.code)
    out = {}
    for sl in slides:
        r = got.get(sl.folder)
        if r is None:
            continue
        if r["areas"] is None:
            out[sl.folder] = Badge("", tip=f"Fragmenti nisu prebrojani: {r['error'] or 'nepoznat razlog'}")
            continue
        pieces = tissue.count(r["areas"], st.min_area)
        box = boxes.get(sl.case_number) if len(boxes) > 1 else next(iter(boxes.values()), None)
        desc = None if sl.code_unsure else described(box, sl.code, codes.get(sl.case_number, []))
        out[sl.folder] = judge(desc, pieces, st.warn_more)
    return out


# ---------------------------------------------------------------- the counter (computer that indexes the slides)
def _today() -> str:
    return date.today().isoformat()


def _counted(shared) -> set[str]:
    try:
        return {r[0] for r in shared.execute("SELECT slide FROM slide_fragments WHERE version = ?", (tissue.VERSION,))}
    except storage.Errors:                           # no table yet: nothing counted
        return set()


def todo(shared, local, src: int | None, st: Settings, limit: int = 20) -> list[tuple[str, str]]:
    """(slide key in the department database, folder under the source folder) of slides still to be counted,
    newest first: indexed and present, scanned on or after the day the counter started (today when it has not
    counted anything yet) or every slide when the Administrator asked for the older ones, not counted yet by this
    version of the method."""
    from .sources import gkey
    done = _counted(shared)
    where, args = "state != 'missing'", []
    if not st.all_slides:
        since = st.since or _today()
        where += " AND (scanned >= ? OR (scanned IS NULL AND mtime >= ?))"
        args += [since, datetime.fromisoformat(since).timestamp()]
    out = []
    for (folder,) in local.execute(f"SELECT folder FROM slide_index WHERE {where} ORDER BY scanned DESC, folder",
                                   args):
        key = gkey(src, folder) if src is not None else folder
        if key not in done:
            out.append((key, folder))
            if len(out) >= limit:
                break
    return out


def count_one(shared, key: str, path, by: str | None = None) -> list[float] | None:
    """Counts one slide and keeps the result (an error is kept too, so the slide is not tried again and again)."""
    try:
        areas, mpp = tissue.slide_areas(path)
    except tissue.TissueError as e:
        record(shared, key, None, error=str(e), by=by)
        return None
    except Exception as e:                           # a broken file: noted, never in the way of the rest
        record(shared, key, None, error=f"{type(e).__name__}: {e}", by=by)
        return None
    record(shared, key, areas, mpp, by=by)
    return areas


def step(shared, targets, by: str | None = None, connect_local=None, stop=None) -> int:
    """One slide counted (the newest waiting one of the first folder that has one). targets: [(src, root)] of the
    slide folders this computer indexes. Returns 1, or 0 when there is nothing to do. Nothing is written to the
    department database unless a slide is counted: the first count notes the day the counter started (SINCE_KEY)."""
    from pathlib import Path
    from . import localindex
    st = settings(shared)
    if not st.enabled:
        return 0
    for src, root in targets:
        if stop is not None and stop():
            return 0
        if not root or not Path(root).is_dir():
            continue                                 # the folder is away: its slides wait, nothing is marked
        name = localindex.file_name("slides", src)
        try:
            local = connect_local(name) if connect_local else localindex.connect(name)
        except Exception:
            continue
        try:
            waiting = todo(shared, local, src, st, limit=1)
        except storage.Errors:
            waiting = []
        finally:
            local.close()
        if waiting:
            ensure(shared)
            if not st.since:
                _put(shared, SINCE_KEY, _today())
            key, folder = waiting[0]
            count_one(shared, key, Path(root) / folder, by)
            return 1
    return 0


class Counter:
    """The counter in its own thread with its own connection to the department database; tick() from the indexing
    loop (with or without a window) says which slide folders this computer indexes. One slide at a time, a pause
    between slides, nothing when switched off."""

    def __init__(self, connect, who: str | None = None, log=None):
        self._connect, self.who, self.log = connect, who, log or (lambda text: None)
        self.targets: list[tuple] = []
        self.done = 0
        self.last_error = ""
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def tick(self, targets) -> None:
        self.targets = [t for t in targets if t[1]]
        if not self.targets:
            self.stop()
            return
        if not self.running:
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="brpis-fragmenti", daemon=True)
            self._thread.start()
        else:
            self._wake.set()

    def _run(self) -> None:
        conn = None
        while not self._stop.is_set():
            try:
                if conn is None:
                    conn = self._connect()
                n = step(conn, list(self.targets), self.who, stop=self._stop.is_set)
                self.done += n
                if self.last_error:
                    try:
                        self.log("Broj fragmenata: brojanje ponovo radi.")
                    except Exception:
                        pass
                self.last_error = ""
                if not n:                            # nothing to count: the database is not held while idle
                    conn.close()
                    conn = None
            except Exception as e:
                n = 0
                error = f"{type(e).__name__}: {e}"
                if error != self.last_error:         # C58: into the log once, not every minute
                    try:
                        self.log(f"Broj fragmenata: brojanje ne radi – {error}")
                    except Exception:
                        pass
                self.last_error = error
                try:
                    if conn is not None:
                        conn.close()
                except Exception:
                    pass
                conn = None
            self._wake.wait(PAUSE_SECONDS if n else IDLE_SECONDS)
            self._wake.clear()
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=5)
        self._thread = None
