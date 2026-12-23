"""Nastavna zbirka: the department's teaching collection (Bojan's list of 10 Dec 2026, coordinator's design).

- A pathologist or the Administrator marks an interesting case („Dodaj u nastavnu zbirku…” on the open, saved
  case): a title, the diagnosis (prefilled from the saved report's diagnosis line, editable), the organ system (the
  template's category), free tags, a teaching note, and the grossing photos and scanned slides of the case to
  include. A case may be in the collection more than once (different teaching points).
- The window „Nastavna zbirka…” (pathologists, residents, the Administrator) searches by diagnosis text, organ
  system and tag; an entry opens read only with its note, its photos and its slides.
- Anonymity: viewers never see the PH number, the hospital patient ID or any date. The link back to the source case
  is shown only to the person who added the entry and to the Administrator (sees_source). The title, diagnosis,
  tags and note are refused when they contain the case's PH number or hospital patient ID (check_anonymous).
  Slides are shown in the collection without their label (the label carries the case number; ui/teaching.py);
  grossing photos are not edited, so the person who adds them is warned to pick photos without a readable tag.
- Pictures are referenced where they already are (teach_items.ref, nothing is copied, nothing leaves the hospital
  network). A picture that is gone is reported as not available instead of failing (item_available).
- Edit and remove: the person who added the entry and the Administrator. Residents only look.

The tables are made at every start with CREATE TABLE IF NOT EXISTS (no schema number of their own); live.py counts
their changes in the area „teaching”. Adding, changing and removing write a row of the source case's audit log.
No Qt here: the windows are in sinoptik/ui/teaching.py.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from pathlib import Path

from . import audit_store, storage

TITLE = "Nastavna zbirka"
ADD = "Dodaj u nastavnu zbirku…"
WINDOW = "Nastavna zbirka…"
HIDE = "Sakrij dijagnozu"
SHOW = "Prikaži dijagnozu"
PHOTO_WARNING = ("Birajte fotografije na kojima se ne čita pločica sa brojem slučaja – BRPIS ne menja slike, "
                 "pa se broj sa pločice vidi u zbirci.")
VIEWER_NOTE = "SlideViewer prikazuje i nalepnicu preparata sa brojem slučaja."
NO_VIEWER_NOTE = ("Puna rezolucija u SlideViewer-u nije ponuđena u nastavnoj zbirci: SlideViewer prikazuje "
                  "nalepnicu preparata sa brojem slučaja.")
NOT_AVAILABLE = "nije više dostupno"
VIEW_PERM = "teaching"              # auth.PERMISSIONS: admin, pathologist, resident (look)
ADD_PERM = "teaching_add"           # admin, pathologist (add; edit and remove their own)
PHOTO, SLIDE = "photo", "slide"
MAX_TITLE = 120
MAX_DIAGNOSIS = 300
MAX_ORGAN = 60
MAX_TAGS = 300
MAX_NOTE = 4000
MAX_ITEMS = 60                      # photos and slides of one entry, together

SCHEMA = """
CREATE TABLE IF NOT EXISTS teach_entries (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL,           -- the source case: shown only to the adder and the Administrator
    title       TEXT NOT NULL,
    diagnosis   TEXT NOT NULL,
    organ       TEXT NOT NULL DEFAULT '',   -- organ system (the template's category)
    tags        TEXT NOT NULL DEFAULT '',   -- 'tag1, tag2'
    note        TEXT NOT NULL DEFAULT '',
    added_by    TEXT,
    added_name  TEXT,                       -- the name as it was then
    added_at    TEXT NOT NULL,
    updated_by  TEXT,
    updated_at  TEXT,
    host        TEXT
);
CREATE INDEX IF NOT EXISTS idx_teach_case ON teach_entries(case_id);
CREATE TABLE IF NOT EXISTS teach_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id    INTEGER NOT NULL,
    kind        TEXT NOT NULL,              -- photo | slide
    ref         TEXT NOT NULL,              -- photo: its full path; slide: its index key ('3:slide-…' or folder)
    path        TEXT,                       -- slide: its full path when it was added (the key's folder may move)
    caption     TEXT NOT NULL DEFAULT '',   -- 'Deo 1 · 02 · presek', 'Kalup 2': never a number or a date
    turned      INTEGER NOT NULL DEFAULT 0, -- slide: pictures shown turned by 180° (slides.shown_turned)
    position    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_teach_items ON teach_items(entry_id);
"""


class TeachingError(ValueError):
    """What the window must tell the user as it is."""


def create(conn) -> None:
    """The two tables (CaseDB.upgrade, at every start, before live.create)."""
    conn.executescript(SCHEMA)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _one_line(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def _text(text, limit: int) -> str:
    lines = [ln.rstrip() for ln in str(text or "").replace("\r\n", "\n").split("\n")]
    return "\n".join(lines).strip()[:limit]


def fold(text) -> str:
    """For searching: lower case without diacritics (č, ć, š, ž, đ -> c, c, s, z, dj)."""
    t = str(text or "").casefold().replace("đ", "dj")
    return "".join(ch for ch in unicodedata.normalize("NFKD", t) if not unicodedata.combining(ch))


def split_tags(text) -> list[str]:
    """'dojka; retko,  Dojka , ' -> ['dojka', 'retko'] (order kept, the same tag once)."""
    out, seen = [], set()
    for t in re.split(r"[,;\n]", str(text or "")):
        t = _one_line(t, MAX_TAGS)
        if t and fold(t) not in seen:
            seen.add(fold(t))
            out.append(t)
    return out


# ---------------------------------------------------------------- who may
def may_view(user) -> bool:
    return user is None or user.can(VIEW_PERM)


def may_add(user) -> bool:
    return user is None or user.can(ADD_PERM)


def _is_admin(user) -> bool:
    return user is None or user.can("manage")


def may_edit(entry: dict | None, user) -> bool:
    """The person who added the entry and the Administrator."""
    if entry is None:
        return False
    return _is_admin(user) or (may_add(user) and entry.get("added_by") == user.username)


def sees_source(entry: dict | None, user) -> bool:
    """Who sees the link back to the source case: the same as who may edit."""
    return may_edit(entry, user)


def _need(ok: bool, what: str) -> None:
    if not ok:
        raise TeachingError(what)


def _audit(conn, case_id: int, action: str, text: str, user) -> None:
    conn.execute("INSERT INTO audit (case_id, at, action, snapshot, user) VALUES (?,?,?,?,?)",
                 (case_id, _now(), action, audit_store.pack(text), user.username if user else None))


# ---------------------------------------------------------------- anonymity
def _number_forms(case_number: str) -> list[str]:
    """'160/26' -> ['160/26', '160-26', '160 26', '160/2026', …]; a range '110-114/26' gives its first part too."""
    n = _one_line(case_number, 40)
    if not n:
        return []
    forms = {n}
    m = re.match(r"^\s*0*(\d+)(?:\s*-\s*\d+)?\s*/\s*(\d{2,4})\s*$", n)
    if m:
        num, yy = m.group(1), m.group(2)[-2:]
        for sep in ("/", "-", " ", "_", "."):
            forms.add(f"{num}{sep}{yy}")
            forms.add(f"{num}{sep}20{yy}")
    return sorted(forms, key=len, reverse=True)


def check_anonymous(fields: dict, case_number: str, patient_id: str) -> None:
    """Refuses a title, diagnosis, tags or note that contains the case's PH number or hospital patient ID."""
    names = {"title": "naslov", "diagnosis": "dijagnoza", "tags": "oznake", "note": "napomena"}
    pid = _one_line(patient_id, 60)
    for key, label in names.items():
        text = str(fields.get(key) or "")
        low = fold(text)
        for form in _number_forms(case_number):
            if re.search(r"(?<!\d)" + re.escape(fold(form)) + r"(?!\d)", low):
                raise TeachingError(f"Polje „{label}” sadrži broj slučaja ({form}). Zbirka je anonimna: uklonite ga.")
        if len(pid) >= 3 and re.search(r"(?<![0-9a-z])" + re.escape(fold(pid)) + r"(?![0-9a-z])", low):
            raise TeachingError(f"Polje „{label}” sadrži ID pacijenta. Zbirka je anonimna: uklonite ga.")


def safe_caption(caption: str, case_number: str, patient_id: str, fallback: str) -> str:
    """A picture's caption as the collection shows it: `fallback` when it would show the PH number, the patient ID
    or a date (a photo not named by the rule is captioned with its file name, which may hold the number)."""
    c = _one_line(caption, 120)
    try:
        check_anonymous({"title": c}, case_number, patient_id)
    except TeachingError:
        return fallback
    if not c or re.search(r"\d{1,2}\.\d{1,2}\.\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,6}\s*/\s*\d{2}(?!\d)", c):
        return fallback
    return c


# ---------------------------------------------------------------- what is saved of the source case
def case_defaults(conn, protocols: dict, case_id: int) -> dict:
    """Prefills of the dialog from the saved case: diagnosis (the report's diagnosis line), organ system (the
    template's category) and the title (the template's name)."""
    from . import konzilijum
    r = conn.execute("SELECT protocol_id, answers FROM cases WHERE id=?", (case_id,)).fetchone()
    if r is None:
        return {"diagnosis": "", "organ": "", "title": ""}
    p = protocols.get(r["protocol_id"])
    answers = konzilijum._answers(r["answers"])
    dx = konzilijum.diagnosis(p, answers) if p is not None else ""
    return {"diagnosis": _one_line(dx, MAX_DIAGNOSIS),
            "organ": _one_line(getattr(p, "category", "") if p is not None else "", MAX_ORGAN),
            "title": _one_line(konzilijum.organ(p) if p is not None else "", MAX_TITLE)}


def _case(conn, case_id: int) -> dict | None:
    r = conn.execute("SELECT id, case_number, patient_id FROM cases WHERE id=?", (case_id,)).fetchone()
    return dict(r) if r else None


def _clean(fields: dict) -> dict:
    out = {"title": _one_line(fields.get("title"), MAX_TITLE + 1),
           "diagnosis": _one_line(fields.get("diagnosis"), MAX_DIAGNOSIS + 1),
           "organ": _one_line(fields.get("organ"), MAX_ORGAN),
           "tags": ", ".join(split_tags(fields.get("tags")))[:MAX_TAGS],
           "note": _text(fields.get("note"), MAX_NOTE + 1)}
    if not out["title"]:
        raise TeachingError("Upišite naslov.")
    if len(out["title"]) > MAX_TITLE:
        raise TeachingError(f"Naslov može imati najviše {MAX_TITLE} znakova.")
    if not out["diagnosis"]:
        raise TeachingError("Upišite dijagnozu.")
    if len(out["diagnosis"]) > MAX_DIAGNOSIS:
        raise TeachingError(f"Dijagnoza može imati najviše {MAX_DIAGNOSIS} znakova.")
    if len(out["note"]) > MAX_NOTE:
        raise TeachingError(f"Napomena može imati najviše {MAX_NOTE} znakova.")
    return out


def _clean_items(items) -> list[dict]:
    """[{'kind', 'ref', 'path', 'caption', 'turned'}] in the order given, each picture once."""
    out, seen = [], set()
    for it in items or ():
        kind, ref = it.get("kind"), str(it.get("ref") or "").strip()
        if kind not in (PHOTO, SLIDE) or not ref or (kind, ref) in seen:
            continue
        seen.add((kind, ref))
        out.append({"kind": kind, "ref": ref, "path": str(it.get("path") or "") or None,
                    "caption": _one_line(it.get("caption"), 120), "turned": int(bool(it.get("turned")))})
    if len(out) > MAX_ITEMS:
        raise TeachingError(f"Unos može imati najviše {MAX_ITEMS} fotografija i preparata zajedno.")
    return out


def _write_items(conn, entry_id: int, items: list[dict]) -> None:
    conn.execute("DELETE FROM teach_items WHERE entry_id=?", (entry_id,))
    conn.executemany("INSERT INTO teach_items (entry_id, kind, ref, path, caption, turned, position)"
                     " VALUES (?,?,?,?,?,?,?)",
                     [(entry_id, it["kind"], it["ref"], it["path"], it["caption"], it["turned"], i)
                      for i, it in enumerate(items)])


def _count_line(items: list[dict]) -> str:
    n_ph = sum(1 for it in items if it["kind"] == PHOTO)
    return f"{n_ph} fotografija, {len(items) - n_ph} preparata"


# ---------------------------------------------------------------- add, change, remove
def add(conn, case_id: int, fields: dict, items=(), user=None, host: str | None = None) -> int:
    """A new entry from a saved case; returns its id."""
    _need(may_add(user), "U nastavnu zbirku dodaje patolog ili administrator.")
    case = _case(conn, case_id)
    if case is None:
        raise TeachingError("Slučaj ne postoji. Sačuvajte slučaj pre dodavanja u nastavnu zbirku.")
    f = _clean(fields)
    check_anonymous(f, case["case_number"], case["patient_id"])
    its = _clean_items(items)
    with conn:
        cur = conn.execute(
            "INSERT INTO teach_entries (case_id, title, diagnosis, organ, tags, note, added_by, added_name, added_at,"
            " host) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (case_id, f["title"], f["diagnosis"], f["organ"], f["tags"], f["note"],
             user.username if user else None, user.display if user else None, _now(),
             host if host is not None else storage.hostname()))
        eid = cur.lastrowid
        _write_items(conn, eid, its)
        _audit(conn, case_id, "nastavna zbirka: dodat", f"„{f['title']}” ({_count_line(its)})", user)
    return eid


def update(conn, entry_id: int, fields: dict, items=None, user=None) -> None:
    """Changes the texts; with `items` also the chosen pictures (None: they stay)."""
    e = entry(conn, entry_id)
    if e is None:
        raise TeachingError("Unos više ne postoji u nastavnoj zbirci.")
    _need(may_edit(e, user), "Unos menja patolog koji ga je dodao ili administrator.")
    f = _clean(fields)
    case = _case(conn, e["case_id"])
    if case is not None:
        check_anonymous(f, case["case_number"], case["patient_id"])
    its = _clean_items(items) if items is not None else None
    with conn:
        conn.execute("UPDATE teach_entries SET title=?, diagnosis=?, organ=?, tags=?, note=?, updated_by=?,"
                     " updated_at=? WHERE id=?",
                     (f["title"], f["diagnosis"], f["organ"], f["tags"], f["note"],
                      user.username if user else None, _now(), entry_id))
        if its is not None:
            _write_items(conn, entry_id, its)
        if case is not None:
            _audit(conn, e["case_id"], "nastavna zbirka: izmenjen",
                   f"„{f['title']}”" + (f" ({_count_line(its)})" if its is not None else ""), user)


def remove(conn, entry_id: int, user=None) -> None:
    e = entry(conn, entry_id)
    if e is None:
        return
    _need(may_edit(e, user), "Unos uklanja patolog koji ga je dodao ili administrator.")
    with conn:
        conn.execute("DELETE FROM teach_items WHERE entry_id=?", (entry_id,))
        conn.execute("DELETE FROM teach_entries WHERE id=?", (entry_id,))
        if _case(conn, e["case_id"]) is not None:
            _audit(conn, e["case_id"], "nastavna zbirka: uklonjen", f"„{e['title']}”", user)


# ---------------------------------------------------------------- reading
def entry(conn, entry_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM teach_entries WHERE id=?", (entry_id,)).fetchone()
    return dict(r) if r else None


def items(conn, entry_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM teach_items WHERE entry_id=? ORDER BY position, id",
                                          (entry_id,))]


def case_entries(conn, case_id: int | None) -> list[dict]:
    if case_id is None:
        return []
    return [dict(r) for r in conn.execute("SELECT * FROM teach_entries WHERE case_id=? ORDER BY id", (case_id,))]


def search(conn, text: str = "", organ: str = "", tag: str = "") -> list[dict]:
    """The entries whose diagnosis or title holds every word of `text` (no matter the case or diacritics), of the
    organ system and with the tag (both '' = any); newest first. Each row has n_photos and n_slides."""
    words = fold(text).split()
    want_organ, want_tag = fold(_one_line(organ, MAX_ORGAN)), fold(_one_line(tag, MAX_TAGS))
    counts = {}
    for eid, kind, n in conn.execute("SELECT entry_id, kind, COUNT(*) FROM teach_items GROUP BY entry_id, kind"):
        counts.setdefault(eid, {})[kind] = n
    out = []
    for r in conn.execute("SELECT * FROM teach_entries ORDER BY id DESC"):
        e = dict(r)
        hay = fold(f"{e['diagnosis']} {e['title']}")
        if any(w not in hay for w in words):
            continue
        if want_organ and fold(e["organ"]) != want_organ:
            continue
        if want_tag and want_tag not in {fold(t) for t in split_tags(e["tags"])}:
            continue
        c = counts.get(e["id"], {})
        e["n_photos"], e["n_slides"] = c.get(PHOTO, 0), c.get(SLIDE, 0)
        out.append(e)
    return out


def organs(conn) -> list[str]:
    return sorted({r[0] for r in conn.execute("SELECT organ FROM teach_entries") if r[0]}, key=fold)


def all_tags(conn) -> list[str]:
    seen: dict[str, str] = {}
    for (t,) in conn.execute("SELECT tags FROM teach_entries"):
        for tag in split_tags(t):
            seen.setdefault(fold(tag), tag)
    return sorted(seen.values(), key=fold)


def source_info(conn, e: dict, user) -> tuple[str, bool]:
    """(the line about the source case, whether that case still exists). The line is '' for anyone who does not see
    the source; the window decides on the flag, never on the words of the line (TE3)."""
    if not sees_source(e, user):
        return "", False
    case = _case(conn, e["case_id"])
    who = f" · dodao {e['added_name']}" if e.get("added_name") else ""
    if case is None:
        return f"Izvorni slučaj više ne postoji{who}", False
    return f"Izvorni slučaj: {case['case_number']}{who}", True


def source_line(conn, e: dict, user) -> str:
    """'Izvorni slučaj: 160/26 · dodao dr X' for the adder and the Administrator, '' for anyone else."""
    return source_info(conn, e, user)[0]


def may_open_viewer(entry: dict | None, user) -> bool:
    """TE3 (code review of v0.152.1): SlideViewer shows the slide's label with the PH number, and BRPIS cannot hide
    it there, so the anonymous collection offers SlideViewer only to those who already see the source case (the
    person who added the entry and the Administrator); everyone else sees BRPIS's tissue-only picture."""
    return sees_source(entry, user)


def item_path(it: dict) -> Path | None:
    """Where the picture is now: a photo at its path; a slide through its source folder's key, else where it was."""
    if it["kind"] == PHOTO:
        return Path(it["ref"])
    from . import slides
    try:
        p = slides.slide_path(None, it["ref"])
    except Exception:                                   # noqa: BLE001 - the source folder list cannot be read
        p = None
    if p is not None:
        return p
    return Path(it["path"]) if it.get("path") else None


def item_available(it: dict) -> bool:
    p = item_path(it)
    if p is None:
        return False
    try:
        return p.is_file() if it["kind"] == PHOTO else p.exists()
    except OSError:
        return False
