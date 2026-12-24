"""Offline spell check of the report's free text (P16, coordinator's design of 4 Dec 2026).

Nothing leaves the PC. A word is correct when any of these knows it:
- the Serbian Latin dictionary (LibreOffice sr-Latn, Milutin Smiljanić, taken under MPL-2.0) or the English one
  (en_US, SCOWL), both Hunspell files in sinoptik/data/spell/, read by spylls 0.1.7 (pure Python, MPL-2.0, carried
  unmodified in sinoptik/vendor/spylls);
- our own word lists (no GPL lists): the words of the loaded templates (labels, options, notes, in Serbian and
  English), the Latin/medical list sinoptik/data/spell/medicinski.txt, the dictation terms and the words of
  diktiranje_recnik.txt next to the program (read only);
- the department's word list in the database (spell_words, „Dodaj u rečnik”), reread on every PC when it changes;
- the words this user chose to ignore in this session („Zanemari”).

Numbers, words with digits (pT2, HER2), abbreviations in capitals (ER, HE, CK7), mixed case (pTNM) and Cyrillic are
never flagged. The dictionaries load once per program run in a background thread (Checker.start): until then nothing
is underlined, so start-up and typing never wait. The windows only read answers that are known already (cached); a
word not seen before is looked up by the engine in a second background thread (request), which then calls
on_checked so that the window underlines it. Suggestions run in a worker thread with a time
limit (SUGGEST_SECONDS) because the engine can be slow on a rare word; quick suggestions from the department's list
and our own lists (edit distance, quick_suggest) come first and need no engine.

The department list is made at every start with CREATE TABLE IF NOT EXISTS (no schema number of its own). No Qt here.
"""
from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime
from pathlib import Path
from . import xlsx_out

SCHEMA = """
CREATE TABLE IF NOT EXISTS spell_words (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    word     TEXT NOT NULL,                 -- as typed
    folded   TEXT NOT NULL UNIQUE,          -- lower case: the key
    added_by TEXT,
    added_at TEXT NOT NULL,
    source   TEXT                           -- „rečnik” (Dodaj u rečnik) | „uvoz” (Excel) | „administrator”
);
"""

DATA_DIR = Path(__file__).resolve().parent / "data" / "spell"
DICTIONARIES = ("sr-Latn", "en_US")
MEDICAL_FILE = "medicinski.txt"
ENABLED_KEY = "spell_check_enabled"          # Administrator's master switch (settings table), on by default
USER_KEY = "spell_check"                     # QSettings, per user and computer, on by default
SUGGEST_SECONDS = 4.0                        # the engine's suggestions: the menu shows them when they come, up to this
QUICK_DISTANCE = 2                           # edit distance of the quick suggestions from our own lists
MAX_SUGGESTIONS = 7
MAX_WORD = 60
TITLE = "Rečnik odeljenja"

_WORD = re.compile(r"\w+(?:['’]\w+)*", re.UNICODE)
_TOKEN = re.compile(r"\w+(?:[-‐'’]\w+)*", re.UNICODE)
_CYRILLIC = re.compile(r"[Ѐ-ӿ]")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def create(conn) -> None:
    """The department's word list (CaseDB.upgrade, at every start)."""
    conn.executescript(SCHEMA)


# ---------------------------------------------------------------- words in a text
def words(text: str):
    """(start, length, word) of every word of a text that is to be checked. A word joined to digits by a hyphen
    (Ki-67, CD-20) is skipped whole; the parts of other hyphenated words are checked one by one."""
    for m in _TOKEN.finditer(text or ""):
        token = m.group(0)
        if any(c.isdigit() for c in token):
            continue
        for part in _WORD.finditer(token):
            w = part.group(0)
            if checkable(w):
                yield m.start() + part.start(), len(w), w


def checkable(w: str) -> bool:
    """False for what is never flagged: one letter, digits, capitals (abbreviations), mixed case, Cyrillic."""
    if len(w) < 2 or len(w) > MAX_WORD or "_" in w:
        return False
    if any(c.isdigit() for c in w):
        return False
    if w.isupper():
        return False                                   # ER, HE, CK, PDL, HER
    if any(c.isupper() for c in w[1:]):
        return False                                   # pTNM, cTNM, McKee
    if _CYRILLIC.search(w):
        return False
    return True


def fold(w: str) -> str:
    return w.replace("’", "'").lower()


# ---------------------------------------------------------------- our own word lists
def template_words(protocols: dict) -> set[str]:
    """Every word of the loaded templates (titles, items, options, notes), folded."""
    out: set[str] = set()

    def add(text):
        if text:
            out.update(fold(m.group(0)) for m in _WORD.finditer(str(text)))
    for p in (protocols or {}).values():
        for t in (p.title, p.report_title, p.source, p.staging):
            add(t)
        for n in (p.notes or {}).values():
            if isinstance(n, dict):
                add(n.get("title"))
                add(n.get("text"))
        for s in p.sections:
            add(s.title)
            for it in s.items:
                for t in (it.label, it.label_en, it.hint, it.report_label, it.unit):
                    add(t)
                for o in it.options:
                    for t in (o.label, o.label_en, o.define, o.define_en, o.unit):
                        add(t)
    return out


def file_words(path: Path) -> set[str]:
    """Words of a word list file: one or more per line, „#” starts a comment."""
    out: set[str] = set()
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.split("#", 1)[0]
        out.update(fold(m.group(0)) for m in _WORD.finditer(line))
    return out


def dictation_words() -> set[str]:
    """The dictation terms and the words of diktiranje_recnik.txt next to the program (read only)."""
    out: set[str] = set()
    try:
        from . import dictation
        for t in dictation.TERMS:
            out.update(fold(m.group(0)) for m in _WORD.finditer(t))
        from .storage import app_dir
        out |= file_words(app_dir() / dictation.WORDLIST_FILE)
    except Exception:  # noqa: BLE001 - a missing optional part never stops the spell check
        pass
    return out


# ---------------------------------------------------------------- the department's list
def dept_words(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM spell_words ORDER BY folded")]


def state(conn) -> tuple[bool, tuple[int, int]]:
    """SL3: the master switch and the department list's stamp in one read (the minute refresh of every PC)."""
    r = conn.execute("SELECT (SELECT value FROM settings WHERE key=?), COALESCE(MAX(id), 0), COUNT(*)"
                     " FROM spell_words", (ENABLED_KEY,)).fetchone()
    return (r[0] is None or r[0] != "0"), (r[1], r[2])


def dept_stamp(conn) -> tuple[int, int]:
    """Changes whenever a word is added or removed (COUNT with MAX: a removal changes the count)."""
    r = conn.execute("SELECT COALESCE(MAX(id), 0), COUNT(*) FROM spell_words").fetchone()
    return (r[0], r[1])


def clean_word(word: str) -> str:
    w = (word or "").strip().strip(".,;:!?()[]{}\"„”“«»")
    if not w or len(w) > MAX_WORD or not _WORD.fullmatch(w):
        raise ValueError(f"„{word}” nije reč za rečnik.")
    return w


def add_word(conn, word: str, user=None, source: str = "rečnik") -> bool:
    """„Dodaj u rečnik”: the word becomes correct for the whole department. False when it was there already."""
    w = clean_word(word)
    with conn:
        cur = conn.execute("INSERT OR IGNORE INTO spell_words (word, folded, added_by, added_at, source)"
                           " VALUES (?,?,?,?,?)", (w, fold(w), getattr(user, "username", None), _now(), source))
    return cur.rowcount > 0


def remove_words(conn, folded: list[str]) -> int:
    """The Administrator removes words from the department's list."""
    with conn:
        return conn.executemany("DELETE FROM spell_words WHERE folded=?", [(f,) for f in folded]).rowcount


def import_words(conn, items, user=None) -> tuple[int, int]:
    """Words from Excel (first column; a header „Reč” is skipped): (added, already there or not a word)."""
    added = skipped = 0
    for raw in items:
        text = str(raw or "").strip()
        if not text or text.lower() in ("reč", "rec", "reči"):
            continue
        try:
            if add_word(conn, text, user, "uvoz"):
                added += 1
            else:
                skipped += 1
        except ValueError:
            skipped += 1
    return added, skipped


EXCEL_HEADER = ["Reč", "Dodao/la", "Dodato", "Izvor"]


def to_xlsx(path, conn) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = TITLE
    xlsx_out.append(ws, EXCEL_HEADER)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in dept_words(conn):
        at = r["added_at"] or ""
        xlsx_out.append(ws, [r["word"], r["added_by"] or "", f"{at[8:10]}.{at[5:7]}.{at[:4]}." if len(at) >= 10 else at,
                             r["source"] or ""])
    ws.column_dimensions["A"].width = 30
    ws.freeze_panes = "A2"
    xlsx_out.save(wb, path)


def read_xlsx(path) -> list[str]:
    """The first column of the first sheet."""
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        return [row[0] for row in wb.worksheets[0].iter_rows(values_only=True) if row and row[0] is not None]
    finally:
        wb.close()


def enabled(conn) -> bool:
    """The Administrator's master switch (on unless turned off)."""
    try:
        r = conn.execute("SELECT value FROM settings WHERE key=?", (ENABLED_KEY,)).fetchone()
    except Exception:  # noqa: BLE001 - a database away for a moment: keep checking
        return True
    return r is None or r[0] != "0"


def set_enabled(conn, on: bool) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (ENABLED_KEY, "1" if on else "0"))


# ---------------------------------------------------------------- the checker
STOP_SECONDS = 5.0           # GC1: how long the end of the program waits for the loading thread
VENDOR_DIR = Path(__file__).resolve().parent / "vendor"     # spylls 0.1.7, unmodified (vendor/README.txt)


def _engine():
    """spylls from sinoptik/vendor (its wheel would put a package named „tests” into site-packages)."""
    import sys
    if str(VENDOR_DIR) not in sys.path:
        sys.path.insert(0, str(VENDOR_DIR))
    from spylls.hunspell import Dictionary
    return Dictionary


def _load_dictionary(stem: str):
    """A Hunspell dictionary read by spylls, or None when the engine or the files are missing."""
    try:
        Dictionary = _engine()  # noqa: N806
    except ImportError:
        return None
    path = DATA_DIR / stem
    if not (path.with_suffix(".aff").is_file() and path.with_suffix(".dic").is_file()):
        return None
    return Dictionary.from_files(str(path))


class Checker:
    """One per program run (checker()). start() loads in the background; known() answers None until ready."""

    def __init__(self, loader=_load_dictionary, dictionaries=DICTIONARIES):
        self._loader, self._names = loader, dictionaries
        self.dicts: list = []
        self.own: set[str] = set()                # template, medical and dictation words (folded)
        self.dept: set[str] = set()               # the department's list (folded)
        self.ignored: set[str] = set()            # „Zanemari” in this session (folded)
        self._cache: dict[str, bool] = {}
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="spell-suggest")
        self._busy = None                         # the suggestion still running (a slow word)
        self._pending: dict[str, None] = {}       # words waiting for the engine (request), in order
        self._wake = threading.Event()
        self._worker: threading.Thread | None = None
        self.on_checked = None                    # called from the lookup thread when new answers are in
        self._index: dict[int, list] = {}         # quick_suggest: words by length
        self._index_key = None
        self.error: str | None = None
        self.load_seconds: float | None = None
        self._dept_stamp = None
        self._stop = threading.Event()            # GC1: the program is closing – the threads end

    # ------------------------------------------------------------ loading
    def start(self, protocols: dict | None = None) -> None:
        """Loads dictionaries and word lists in a background thread (once)."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._load, args=(protocols,), name="spell-load", daemon=True)
        self._thread.start()

    def _load(self, protocols) -> None:
        import time
        t = time.perf_counter()
        own = template_words(protocols or {}) | file_words(DATA_DIR / MEDICAL_FILE) | dictation_words()
        dicts = []
        for name in self._names:
            if self._stop.is_set():               # GC1: the program closes while the dictionaries load
                return
            try:
                d = self._loader(name)
            except Exception as e:  # noqa: BLE001 - a broken dictionary leaves the others working
                self.error = f"{name}: {e}"
                d = None
            if d is not None:
                dicts.append(d)
        with self._lock:
            self.own |= own
            self.dicts = dicts
            self._cache.clear()
        self._quick_index()                       # ready before the first right-click
        self.load_seconds = time.perf_counter() - t
        self._ready.set()

    def wait(self, timeout: float | None = None) -> bool:
        return self._ready.wait(timeout)

    def stop(self, timeout: float = STOP_SECONDS) -> bool:
        """GC1 (code review of v0.157.0): at the end of the program the loading and lookup threads stop – the
        loading after the dictionary it reads now, the lookups at once – and the loading thread is waited for, at
        most `timeout` seconds, so it does not build its word lists while Qt takes the windows down. True when no
        thread of the checker is still running."""
        self._stop.set()
        self._wake.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
        for t in (self._thread, self._worker):
            if t is not None and t.is_alive():
                t.join(timeout)
        return not any(t is not None and t.is_alive() for t in (self._thread, self._worker))

    @property
    def ready(self) -> bool:
        return self._ready.is_set()

    @property
    def active(self) -> bool:
        """Ready and has at least one dictionary: without one every word would look wrong."""
        return self.ready and bool(self.dicts)

    def refresh_department(self, conn, stamp: tuple | None = None) -> bool:
        """Rereads the department's list when it changed. True when it did. stamp: already read (state())."""
        try:
            stamp = dept_stamp(conn) if stamp is None else tuple(stamp)
            if stamp == self._dept_stamp:
                return False
            folded = {r[0] for r in conn.execute("SELECT folded FROM spell_words")}
        except Exception:  # noqa: BLE001 - the share is away for a moment
            return False
        with self._lock:
            self.dept = folded                    # the lists are asked before the cache: no cache to clear
            self._dept_stamp = stamp
        return True

    def ignore(self, word: str) -> None:
        with self._lock:
            self.ignored.add(fold(word))

    def learned(self, word: str) -> None:
        """„Dodaj u rečnik” on this PC: correct at once, before the next reread of the list."""
        with self._lock:
            self.dept.add(fold(word))

    # ------------------------------------------------------------ checking
    def cached(self, word: str) -> bool | None:
        """The answer if it is known without asking the engine (word lists, then cache), else None."""
        if not checkable(word):
            return True
        f = fold(word)
        if f in self.own or f in self.dept or f in self.ignored:
            return True
        return self._cache.get(word)

    def known(self, word: str) -> bool | None:
        """True / False, or None while the dictionaries are not loaded yet."""
        if not checkable(word):
            return True
        hit = self.cached(word)
        if hit is not None:
            return hit
        if not self.ready:
            return None
        ok = any(self._lookup(d, w) for d in self.dicts for w in self._forms(word))
        with self._lock:
            self._cache[word] = ok
        return ok

    @staticmethod
    def _forms(word: str):
        yield word
        if word[:1].isupper():
            yield word.lower()                    # a word at the start of a sentence

    @staticmethod
    def _lookup(d, word: str) -> bool:
        try:
            return bool(d.lookup(word))
        except Exception:  # noqa: BLE001 - an engine error never marks a word as wrong
            return True

    def request(self, ask) -> None:
        """Looks words up in the background (after the dictionaries are loaded); on_checked() follows."""
        with self._lock:
            new = [w for w in ask if w not in self._cache and w not in self._pending]
            self._pending.update(dict.fromkeys(new))
            if not new:
                return
            if self._worker is None:
                self._worker = threading.Thread(target=self._work, name="spell-lookup", daemon=True)
                self._worker.start()
        self._wake.set()

    def pending(self) -> int:
        return len(self._pending)

    def _work(self) -> None:
        while not self._ready.wait(0.2):
            if self._stop.is_set():
                return
        while not self._stop.is_set():
            self._wake.wait()
            self._wake.clear()
            while not self._stop.is_set():
                with self._lock:
                    batch = list(self._pending)[:200]
                if not batch:
                    break
                for w in batch:
                    self.known(w)
                with self._lock:
                    for w in batch:
                        self._pending.pop(w, None)
                callback = self.on_checked
                if callback is not None:
                    try:
                        callback()
                    except Exception:  # noqa: BLE001 - a closed window never stops the lookups
                        pass

    def misspelled(self, text: str) -> list[tuple[int, int, str]]:
        """(start, length, word) of the wrong words of a text (only the answers known now; see known)."""
        return [(s, n, w) for s, n, w in words(text) if self.known(w) is False]

    def quick_suggest(self, word: str, limit: int = MAX_SUGGESTIONS) -> list[str]:
        """Words of the department's list and our own lists within QUICK_DISTANCE edits (fast, no engine)."""
        f = fold(word)
        letters = set(f)
        buckets = self._quick_index()
        found = []
        for n in range(len(f) - QUICK_DISTANCE, len(f) + QUICK_DISTANCE + 1):
            for cand, chars in buckets.get(n, ()):
                # each edit changes at most two kinds of letter: a cheap test before the real distance
                if len(letters ^ chars) <= 2 * QUICK_DISTANCE and cand != f:
                    d = distance(f, cand, QUICK_DISTANCE)
                    if d <= QUICK_DISTANCE:
                        found.append((d, cand))
        found.sort()
        return [_like(word, c) for _, c in found[:limit]]

    def _quick_index(self) -> dict[int, list]:
        """Our own and the department's words by length, with their letters (made again when the lists change)."""
        key = (len(self.own), len(self.dept), self._dept_stamp)
        if self._index_key != key:
            with self._lock:
                pool = self.dept | self.own
            index: dict[int, list] = {}
            for w in pool:
                if checkable(w):
                    index.setdefault(len(w), []).append((w, frozenset(w)))
            self._index, self._index_key = index, key
        return self._index

    def suggest_async(self, word: str, callback) -> None:
        """The engine's suggestions in its worker thread; callback(list) is called from there when they are in
        (the window decides how long to wait)."""
        if not self.active:
            callback([])
            return

        def run():
            try:
                out = self._suggest(word)
            except Exception:  # noqa: BLE001
                out = []
            callback(out)
        self._pool.submit(run)

    def suggest(self, word: str, timeout: float = SUGGEST_SECONDS) -> list[str]:
        """Up to MAX_SUGGESTIONS corrections, or [] when there are none in time (the engine keeps working in its own
        thread and the next word waits until it is done)."""
        if not self.active:
            return []
        if self._busy is not None and not self._busy.done():
            return []
        self._busy = self._pool.submit(self._suggest, word)
        try:
            return self._busy.result(timeout=timeout)
        except FutureTimeout:
            return []
        except Exception:  # noqa: BLE001
            return []

    def _suggest(self, word: str) -> list[str]:
        out: list[str] = []
        for d in self.dicts:
            try:
                for s in d.suggest(word):
                    if s not in out:
                        out.append(s)
                    if len(out) >= MAX_SUGGESTIONS:
                        return out
            except Exception:  # noqa: BLE001
                continue
        return out


def distance(a: str, b: str, limit: int = QUICK_DISTANCE) -> int:
    """Edit distance with transpositions (optimal string alignment); stops early above limit (returns limit + 1)."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev2 = None
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = a[i - 1] != b[j - 1]
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if prev2 is not None and i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        if min(cur) > limit:
            return limit + 1
        prev2, prev = prev, cur
    return prev[-1]


def _like(word: str, cand: str) -> str:
    """A suggestion with the capital of the word it replaces."""
    return cand[:1].upper() + cand[1:] if word[:1].isupper() else cand


_CHECKER: Checker | None = None


def shutdown() -> None:
    """GC1: the end of the program (QApplication.aboutToQuit): the checker's threads stop."""
    if _CHECKER is not None:
        _CHECKER.stop()


def checker() -> Checker:
    """The checker of this program run."""
    global _CHECKER
    if _CHECKER is None:
        _CHECKER = Checker()
    return _CHECKER
