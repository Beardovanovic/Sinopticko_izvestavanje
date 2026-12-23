"""Biblioteka fraza – the shared phrase library (research item P18, no schema bump).

A phrase is a short named text a doctor inserts into Makroskopski opis or Mikroskopski opis, the two free-text
fields where „✎ Predlog…” (wording.py, v0.50) works; the phrases appear in that same dialog, on its tab „Fraze”.
Every phrase has a scope:
  own    „Moje”          private to its author
  organ  „Grupa organa”  shared with everyone, offered in the protocols of one organ group
  dept   „Odeljenje”     shared with everyone, offered everywhere
and optionally a field (gross | micro) and a protocol; empty means every field / every protocol of the scope.

Who does what (coordinator's design, 4 Dec 2026): a pathologist or resident saves his own phrases („Sačuvaj kao
frazu…”) and proposes one for sharing („Predloži za grupu organa” / „Predloži za odeljenje”). Only the
Administrator approves (the phrase changes its scope in place, the author stays), rejects (the author sees
„Odbijeno”), edits, retires (hidden, never deleted) and orders the shared phrases, and imports/exports them as
Excel. The Administrator's approval is the guard that a shared phrase holds no patient data; saving shows a
warning (never a refusal) when the text looks like it holds a case number or a date (patient_warnings).

Organ groups come from data/organ_groups.json (the groups of the organ check) with data/fraze_grupe.json on top,
which gives the biopsies and the cytology templates (left out there) their group. „ostalo” is no organ group.

Stored in the shared database (created by CaseDB.upgrade; the live area „phrases” counts its changes):
  phrases  one row per phrase (see SCHEMA); a proposal is an own phrase with proposed_scope set

No Qt in this module.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from . import xlsx_out

OWN, ORGAN, DEPT = "own", "organ", "dept"
SCOPES = (OWN, ORGAN, DEPT)
SHARED = (ORGAN, DEPT)
SCOPE_LABELS = {OWN: "Moje", ORGAN: "Grupa organa", DEPT: "Odeljenje"}
FIELDS = ("gross", "micro")
FIELD_LABELS = {"gross": "Makroskopski opis", "micro": "Mikroskopski opis"}
MAX_NAME = 80
MAX_TEXT = 4000
EXTRA_FILE = Path(__file__).resolve().parent / "data" / "fraze_grupe.json"

ADMIN_ONLY = "Zajedničke fraze odobrava, menja i povlači administrator."
SAVE_REFUSED = "Svoje fraze čuvaju patolog i lekar na specijalizaciji."
NO_PATIENT_DATA = ("Fraza ne sme da sadrži podatke o pacijentu: ime, matični broj, broj protokola ni datume. "
                   "Zajedničku frazu pre objave pregleda i odobrava administrator.")

SCHEMA = """
CREATE TABLE IF NOT EXISTS phrases (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    scope          TEXT NOT NULL,             -- own | organ | dept
    organ_group    TEXT,                      -- organ: the group; own: the group a proposal is for
    protocol_id    TEXT,                      -- NULL = every protocol of the scope
    field          TEXT,                      -- gross | micro | NULL = both fields
    name           TEXT NOT NULL,
    text           TEXT NOT NULL,
    owner          TEXT,                      -- the author (username); NULL = made by the Administrator's import
    proposed_scope TEXT,                      -- organ | dept while a proposal of an own phrase is open
    proposed_at    TEXT,
    rejected_at    TEXT,                      -- the Administrator rejected the last proposal
    approved_by    TEXT,
    approved_at    TEXT,
    retired        INTEGER NOT NULL DEFAULT 0,
    sort_order     INTEGER NOT NULL DEFAULT 0,
    uses           INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL,
    updated_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_phrases_scope ON phrases(scope, organ_group);
CREATE INDEX IF NOT EXISTS idx_phrases_owner ON phrases(owner);
"""
# the columns whose change other PCs must see (the live trigger); „uses” is left out on purpose
LIVE_COLUMNS = ("scope", "organ_group", "protocol_id", "field", "name", "text", "proposed_scope", "rejected_at",
                "retired", "sort_order")


def create(conn) -> None:
    conn.executescript(SCHEMA)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------- organ groups
@dataclass(frozen=True)
class OrganGroups:
    order: tuple                    # group keys, as shown
    labels: dict                    # key -> label
    by_protocol: dict               # protocol id -> key
    prefixes: tuple                 # ((prefix, key), ...)

    def of(self, protocol_id: str | None) -> str | None:
        if not protocol_id:
            return None
        key = self.by_protocol.get(protocol_id)
        if key is None:
            key = next((k for p, k in self.prefixes if protocol_id.startswith(p)), None)
        return key

    def label(self, key: str | None) -> str:
        return self.labels.get(key, key or "")

    def key_for(self, text: str | None) -> str | None:
        """A group from what a person typed in Excel: its key or its label (any case)."""
        t = (text or "").strip().lower()
        if not t:
            return None
        for k in self.order:
            if t in (k.lower(), self.labels[k].lower()):
                return k
        return None


@lru_cache(maxsize=1)
def groups() -> OrganGroups:
    from .organ_check import OTHER, load_groups
    base = load_groups()
    extra = json.loads(EXTRA_FILE.read_text(encoding="utf-8"))
    order = [k for k in base.order if k != OTHER]
    labels = {k: base.label(k) for k in order}
    for g in extra.get("extra_groups", ()):
        if g["key"] not in labels:
            order.append(g["key"])
        labels[g["key"]] = g["label"]
    by = {p: k for p, k in base.by_protocol.items() if k in labels}
    by.update({p: k for p, k in extra.get("protocols", {}).items() if k in labels})
    prefixes = tuple((p, k) for p, k in extra.get("prefixes", {}).items() if k in labels)
    return OrganGroups(tuple(order), labels, by, prefixes)


def organ_group_of(protocol_id: str | None) -> str | None:
    return groups().of(protocol_id)


# ---------------------------------------------------------------- who may
def may_save(user) -> bool:
    """Own phrases and proposals: pathologist, resident (and the Administrator). user None = no accounts (tests)."""
    return user is None or user.can("edit")


def may_admin(user) -> bool:
    return user is None or user.can("manage")


def _need_save(user) -> None:
    if not may_save(user):
        from .auth import AuthError
        raise AuthError(SAVE_REFUSED)


def _need_admin(user) -> None:
    if not may_admin(user):
        from .auth import AuthError
        raise AuthError(ADMIN_ONLY)


def _who(user) -> str | None:
    return user.username if user is not None else None


# ---------------------------------------------------------------- the phrase
@dataclass
class Phrase:
    id: int
    scope: str
    organ_group: str | None
    protocol_id: str | None
    field: str | None
    name: str
    text: str
    owner: str | None
    proposed_scope: str | None
    proposed_at: str | None
    rejected_at: str | None
    approved_by: str | None
    approved_at: str | None
    retired: bool
    sort_order: int
    uses: int
    created_at: str
    updated_at: str | None

    @property
    def status(self) -> str:
        """What the author reads next to his own phrase."""
        if self.retired:
            return "povučena"
        if self.scope != OWN:
            return "odobrena"
        if self.proposed_scope:
            where = SCOPE_LABELS[self.proposed_scope].lower()
            return f"predloženo za {where}"
        if self.rejected_at:
            return "odbijeno"
        return ""


_COLS = ("id, scope, organ_group, protocol_id, field, name, text, owner, proposed_scope, proposed_at, rejected_at, "
         "approved_by, approved_at, retired, sort_order, uses, created_at, updated_at")


def _row(r) -> Phrase:
    p = Phrase(*tuple(r))
    p.retired = bool(p.retired)
    return p


def get(conn, pid: int) -> Phrase | None:
    r = conn.execute(f"SELECT {_COLS} FROM phrases WHERE id=?", (pid,)).fetchone()
    return _row(r) if r else None


def _clean(name: str, text: str) -> tuple[str, str]:
    name = " ".join((name or "").split())
    text = (text or "").replace("\r\n", "\n").replace(" ", "\n").strip()
    if not name:
        raise ValueError("Upišite kratak naziv fraze.")
    if len(name) > MAX_NAME:
        raise ValueError(f"Naziv je duži od {MAX_NAME} znakova.")
    if not text:
        raise ValueError("Fraza nema teksta.")
    if len(text) > MAX_TEXT:
        raise ValueError(f"Fraza je duža od {MAX_TEXT} znakova.")
    return name, text


def _check_field(field: str | None) -> str | None:
    if field in (None, ""):
        return None
    if field not in FIELDS:
        raise ValueError(f"Nepoznato polje: {field}")
    return field


def _check_scope(scope: str, organ_group: str | None, protocol_id: str | None = None) -> str | None:
    """The organ group a shared phrase of the scope gets (organ: required; dept: none)."""
    if scope not in SHARED:
        raise ValueError(f"Nepoznat opseg: {scope}")
    if scope == DEPT:
        return None
    key = organ_group or organ_group_of(protocol_id)
    if key not in groups().labels:
        raise ValueError("Za frazu grupe organa izaberite grupu organa (protokol ovog slučaja nema grupu).")
    return key


# ---------------------------------------------------------------- patient data (a warning, never a refusal)
_CASE_RE = re.compile(r"\b\d{1,5}\s*(?:-\s*\d{1,5}\s*)?/\s*\d{2,4}\b")
_DATE_RE = re.compile(r"\b\d{1,2}\.\s?\d{1,2}\.\s?(?:\d{4}|\d{2})\b|\b\d{4}-\d{2}-\d{2}\b")
_JMBG_RE = re.compile(r"\b\d{13}\b")
_LONG_NUMBER_RE = re.compile(r"\b\d{6,12}\b")


def patient_warnings(text: str) -> list[str]:
    """What in the text may be a patient's data. The save dialog shows it; the Administrator decides."""
    t = text or ""
    out = []
    if _JMBG_RE.search(t):
        out.append("broj od 13 cifara (matični broj?)")
    elif _LONG_NUMBER_RE.search(t):
        out.append("dug broj (broj istorije bolesti?)")
    if _CASE_RE.search(t):
        out.append("broj protokola (nnnnn/gg)")
    if _DATE_RE.search(t):
        out.append("datum")
    return out


# ---------------------------------------------------------------- own phrases (author)
def add_own(conn, user, name: str, text: str, field: str | None = None, protocol_id: str | None = None) -> int:
    _need_save(user)
    name, text = _clean(name, text)
    with conn:
        cur = conn.execute("INSERT INTO phrases (scope, protocol_id, field, name, text, owner, created_at) "
                           "VALUES (?,?,?,?,?,?,?)", (OWN, protocol_id or None, _check_field(field), name, text,
                                                      _who(user), _now()))
    return cur.lastrowid


def _own_of(conn, user, pid: int) -> Phrase:
    p = get(conn, pid)
    if p is None:
        raise ValueError("Fraza više ne postoji.")
    if p.scope != OWN or (user is not None and p.owner != user.username):
        from .auth import AuthError
        raise AuthError("Menjati se može samo sopstvena fraza koja još nije zajednička.")
    return p


def update_own(conn, user, pid: int, name: str, text: str, field: str | None = None,
               protocol_id: str | None = None) -> None:
    _need_save(user)
    _own_of(conn, user, pid)
    name, text = _clean(name, text)
    with conn:
        conn.execute("UPDATE phrases SET name=?, text=?, field=?, protocol_id=?, updated_at=? WHERE id=?",
                     (name, text, _check_field(field), protocol_id or None, _now(), pid))


def delete_own(conn, user, pid: int) -> None:
    """An own phrase may be deleted by its author (a shared one is only retired, by the Administrator)."""
    _need_save(user)
    _own_of(conn, user, pid)
    with conn:
        conn.execute("DELETE FROM phrases WHERE id=? AND scope=?", (pid, OWN))


def propose(conn, user, pid: int, scope: str, organ_group: str | None = None,
            protocol_id: str | None = None) -> None:
    """„Predloži za grupu organa / za odeljenje”: the phrase stays private until the Administrator approves it.
    organ_group defaults to the group of the phrase's protocol, else of protocol_id (the open case's)."""
    _need_save(user)
    p = _own_of(conn, user, pid)
    key = _check_scope(scope, organ_group, p.protocol_id or protocol_id)
    with conn:
        conn.execute("UPDATE phrases SET proposed_scope=?, organ_group=?, proposed_at=?, rejected_at=NULL "
                     "WHERE id=?", (scope, key, _now(), pid))


def withdraw(conn, user, pid: int) -> None:
    _need_save(user)
    _own_of(conn, user, pid)
    with conn:
        conn.execute("UPDATE phrases SET proposed_scope=NULL, proposed_at=NULL WHERE id=?", (pid,))


def note_use(conn, pid: int) -> None:
    """A phrase was inserted (orders „Moje” by use). Not a live change."""
    with conn:
        conn.execute("UPDATE phrases SET uses = uses + 1 WHERE id=?", (pid,))


# ---------------------------------------------------------------- the Administrator
def proposals(conn) -> list[Phrase]:
    return [_row(r) for r in conn.execute(
        f"SELECT {_COLS} FROM phrases WHERE scope=? AND proposed_scope IS NOT NULL ORDER BY proposed_at, id",
        (OWN,))]


def _next_order(conn, scope: str, organ_group: str | None) -> int:
    r = conn.execute("SELECT MAX(sort_order) FROM phrases WHERE scope=? AND IFNULL(organ_group,'')=IFNULL(?,'')",
                     (scope, organ_group)).fetchone()
    return (r[0] or 0) + 1


def approve(conn, user, pid: int, *, name: str | None = None, text: str | None = None, scope: str | None = None,
            organ_group: str | None = None, protocol_id: str | None = "", field: str | None = "") -> None:
    """The proposal becomes a shared phrase in place (author kept). The Administrator may correct it on the way
    (name, text, scope, group, protocol, field; "" = keep as proposed)."""
    _need_admin(user)
    p = get(conn, pid)
    if p is None or p.scope != OWN or not p.proposed_scope:
        raise ValueError("Ovaj predlog više nije otvoren.")
    scope = scope or p.proposed_scope
    protocol_id = p.protocol_id if protocol_id == "" else (protocol_id or None)
    field = p.field if field == "" else _check_field(field)
    key = _check_scope(scope, organ_group or (p.organ_group if scope == ORGAN else None), protocol_id)
    name, text = _clean(p.name if name is None else name, p.text if text is None else text)
    with conn:
        conn.execute("UPDATE phrases SET scope=?, organ_group=?, protocol_id=?, field=?, name=?, text=?, "
                     "proposed_scope=NULL, rejected_at=NULL, approved_by=?, approved_at=?, sort_order=?, "
                     "updated_at=? WHERE id=?",
                     (scope, key, protocol_id, field, name, text, _who(user), _now(), _next_order(conn, scope, key),
                      _now(), pid))


def reject(conn, user, pid: int) -> None:
    _need_admin(user)
    p = get(conn, pid)
    if p is None or p.scope != OWN or not p.proposed_scope:
        raise ValueError("Ovaj predlog više nije otvoren.")
    with conn:
        conn.execute("UPDATE phrases SET proposed_scope=NULL, rejected_at=? WHERE id=?", (_now(), pid))


def add_shared(conn, user, scope: str, name: str, text: str, organ_group: str | None = None,
               protocol_id: str | None = None, field: str | None = None) -> int:
    _need_admin(user)
    key = _check_scope(scope, organ_group, protocol_id)
    name, text = _clean(name, text)
    now = _now()
    with conn:
        cur = conn.execute(
            "INSERT INTO phrases (scope, organ_group, protocol_id, field, name, text, owner, approved_by, "
            "approved_at, sort_order, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (scope, key, protocol_id or None, _check_field(field), name, text, _who(user), _who(user), now,
             _next_order(conn, scope, key), now))
    return cur.lastrowid


def _shared(conn, pid: int) -> Phrase:
    p = get(conn, pid)
    if p is None or p.scope not in SHARED:
        raise ValueError("Ovo nije zajednička fraza.")
    return p


def edit_shared(conn, user, pid: int, *, scope: str, name: str, text: str, organ_group: str | None = None,
                protocol_id: str | None = None, field: str | None = None) -> None:
    _need_admin(user)
    p = _shared(conn, pid)
    key = _check_scope(scope, organ_group, protocol_id)
    name, text = _clean(name, text)
    order = p.sort_order if (scope, key) == (p.scope, p.organ_group) else _next_order(conn, scope, key)
    with conn:
        conn.execute("UPDATE phrases SET scope=?, organ_group=?, protocol_id=?, field=?, name=?, text=?, "
                     "sort_order=?, updated_at=? WHERE id=?",
                     (scope, key, protocol_id or None, _check_field(field), name, text, order, _now(), pid))


def retire(conn, user, pid: int, retired: bool = True) -> None:
    """Hidden from everyone, never deleted; „Vrati” brings it back."""
    _need_admin(user)
    _shared(conn, pid)
    with conn:
        conn.execute("UPDATE phrases SET retired=?, updated_at=? WHERE id=?", (1 if retired else 0, _now(), pid))


def move(conn, user, pid: int, delta: int) -> bool:
    """One place up (-1) or down (+1) among the shared phrases of the same scope and group."""
    _need_admin(user)
    p = _shared(conn, pid)
    rows = [r[0] for r in conn.execute(
        "SELECT id FROM phrases WHERE scope=? AND IFNULL(organ_group,'')=IFNULL(?,'') ORDER BY sort_order, id",
        (p.scope, p.organ_group))]
    i = rows.index(pid)
    j = i + (1 if delta > 0 else -1)
    if not 0 <= j < len(rows):
        return False
    rows[i], rows[j] = rows[j], rows[i]
    with conn:
        conn.executemany("UPDATE phrases SET sort_order=? WHERE id=?", [(n + 1, r) for n, r in enumerate(rows)])
    return True


def shared(conn, include_retired: bool = True) -> list[Phrase]:
    """Every shared phrase in the Administrator's order: Odeljenje first, then the groups in their order."""
    gorder = {k: i for i, k in enumerate(groups().order)}
    rows = [_row(r) for r in conn.execute(f"SELECT {_COLS} FROM phrases WHERE scope IN (?,?)"
                                          + ("" if include_retired else " AND retired=0"), SHARED)]
    return sorted(rows, key=lambda p: (p.scope != DEPT, gorder.get(p.organ_group, 999), p.sort_order, p.id))


def own(conn, user) -> list[Phrase]:
    return [_row(r) for r in conn.execute(f"SELECT {_COLS} FROM phrases WHERE scope=? AND owner IS ? "
                                          "ORDER BY uses DESC, name COLLATE NOCASE", (OWN, _who(user)))]


# ---------------------------------------------------------------- offered in a field of the open case
def fold(s: str) -> str:
    """Lower case without diacritics (đ → dj), for the search box."""
    s = (s or "").lower().replace("đ", "dj")
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def _fits(p: Phrase, fld: str | None, protocol_id: str | None) -> bool:
    return (p.field in (None, fld) or fld is None) and (p.protocol_id in (None, protocol_id))


def available(conn, user, fld: str | None, protocol_id: str | None, query: str = "") -> dict[str, list[Phrase]]:
    """The phrases offered in a field of a case of the protocol, grouped {own, organ, dept}; retired ones never.
    „Moje” only for a level that saves phrases; „Grupa organa” only the group of the case's protocol."""
    q = fold(query).split()
    key = organ_group_of(protocol_id)

    def keep(p: Phrase) -> bool:
        if not _fits(p, fld, protocol_id):
            return False
        hay = fold(p.name + " " + p.text)
        return all(w in hay for w in q)
    out = {OWN: [], ORGAN: [], DEPT: []}
    if user is None or may_save(user):
        out[OWN] = [p for p in own(conn, user) if keep(p)]
    for p in shared(conn, include_retired=False):
        if p.scope == ORGAN and p.organ_group != key:
            continue
        if keep(p):
            out[p.scope].append(p)
    return out


def insert_text(current: str, position: int, phrase: str) -> tuple[str, int]:
    """The field's text with the phrase put in at the cursor (nothing is overwritten) and the new cursor position.
    A space is added where the phrase would otherwise stick to a word."""
    position = max(0, min(len(current), position))
    before, after = current[:position], current[position:]
    lead = " " if before and not before[-1].isspace() else ""
    trail = " " if after and not after[0].isspace() and not phrase.endswith((" ", "\n")) else ""
    text = before + lead + phrase + trail + after
    return text, len(before) + len(lead) + len(phrase)


# ---------------------------------------------------------------- Excel (Administrator)
HEADER = ("ID", "Opseg", "Grupa organa", "Protokol", "Polje", "Naziv", "Tekst", "Redosled", "Povučena")
_YES = {"da", "yes", "1", "x", "true", "povučena", "povucena"}


def export_xlsx(conn, path, user=None) -> int:
    _need_admin(user)
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    wb = Workbook()
    ws = wb.active
    ws.title = "Fraze"
    xlsx_out.append(ws, HEADER)
    for c in ws[1]:
        c.font = Font(bold=True)
    g = groups()
    rows = shared(conn)
    for p in rows:
        xlsx_out.append(ws, [p.id, SCOPE_LABELS[p.scope], g.label(p.organ_group) if p.scope == ORGAN else "",
                             p.protocol_id or "", FIELD_LABELS.get(p.field, ""), p.name, p.text, p.sort_order,
                             "da" if p.retired else ""])
    for col, width in zip("ABCDEFGHI", (7, 14, 22, 26, 20, 30, 80, 10, 10)):
        ws.column_dimensions[col].width = width
    for row in ws.iter_rows(min_row=2, min_col=7, max_col=7):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    xlsx_out.save(wb, path)
    return len(rows)


def _scope_from(text) -> str | None:
    t = fold(str(text or "")).strip()
    for k in SHARED:
        if t in (k, fold(SCOPE_LABELS[k])):
            return k
    return None


def _field_from(text) -> str | None:
    t = fold(str(text or "")).strip()
    if not t or t in ("oba", "oba polja", "sva"):
        return None
    for k in FIELDS:
        if t in (k, fold(FIELD_LABELS[k]), fold(FIELD_LABELS[k].split()[0])):
            return k
    raise ValueError(f"nepoznato polje „{text}”")


def import_xlsx(conn, path, user=None, protocol_ids=None) -> dict:
    """Shared phrases from an Excel sheet with the columns of export_xlsx. A row whose ID is a shared phrase
    updates it; any other row adds a new shared phrase (approved by the importing Administrator). Rows with an
    error are skipped and reported: {"added", "updated", "errors": [(row, why)]}."""
    _need_admin(user)
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb.worksheets[0]
    it = ws.iter_rows(values_only=True)
    head = [fold(str(h or "")).strip() for h in next(it, ())]
    want = [fold(h) for h in HEADER]
    missing = [HEADER[i] for i, h in enumerate(want) if h not in head and HEADER[i] not in ("ID", "Redosled",
                                                                                           "Povučena")]
    if missing:
        wb.close()
        raise ValueError("U tabeli nedostaju kolone: " + ", ".join(missing))
    col = {h: head.index(h) for h in want if h in head}
    g = groups()
    added = updated = 0
    errors = []

    def cell(row, name):
        i = col.get(fold(name))
        return row[i] if i is not None and i < len(row) else None
    for n, row in enumerate(it, start=2):
        if not any(v not in (None, "") for v in row):
            continue
        try:
            scope = _scope_from(cell(row, "Opseg"))
            if scope is None:
                raise ValueError(f"opseg mora biti „Odeljenje” ili „Grupa organa”, a ne „{cell(row, 'Opseg')}”")
            key = None
            if scope == ORGAN:
                key = g.key_for(cell(row, "Grupa organa"))
                if key is None:
                    raise ValueError(f"nepoznata grupa organa „{cell(row, 'Grupa organa')}”")
            proto = str(cell(row, "Protokol") or "").strip() or None
            if proto and protocol_ids is not None and proto not in protocol_ids:
                raise ValueError(f"nepoznat protokol „{proto}”")
            fld = _field_from(cell(row, "Polje"))
            name, text = str(cell(row, "Naziv") or ""), str(cell(row, "Tekst") or "")
            retired = fold(str(cell(row, "Povučena") or "")).strip() in _YES
            pid = cell(row, "ID")
            try:
                pid = int(pid) if pid not in (None, "") else None
            except (TypeError, ValueError):
                pid = None
            old = get(conn, pid) if pid else None
            if old is not None and old.scope in SHARED:
                edit_shared(conn, user, pid, scope=scope, name=name, text=text, organ_group=key, protocol_id=proto,
                            field=fld)
                updated += 1
            else:
                pid = add_shared(conn, user, scope, name, text, organ_group=key, protocol_id=proto, field=fld)
                added += 1
            order = cell(row, "Redosled")
            if isinstance(order, (int, float)) or (isinstance(order, str) and order.strip().isdigit()):
                with conn:
                    conn.execute("UPDATE phrases SET sort_order=? WHERE id=?", (int(order), pid))
            if retired != bool(get(conn, pid).retired):
                retire(conn, user, pid, retired)
        except ValueError as e:
            errors.append((n, str(e)))
    wb.close()
    return {"added": added, "updated": updated, "errors": errors}
