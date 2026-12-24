"""Konzilijum: the tumour board list (coordinator's design of 10 Dec 2026).

- Boards (`konz_boards`): the Administrator's list of the department's konzilijumi (dojka, digestivni, ginekološki …),
  free text, none built in. A board is renamed or retired, never deleted: a retired board takes no new cases and its
  old meetings keep its name.
- A case goes to a board for a meeting date (`konz_entries`, one row per case, board and date) with an optional
  question. A case may go to several boards and several meetings. A pathologist or the Administrator puts it there
  („Za konzilijum…” on the case, „Dodaj slučaj…” in the window), removes it and changes the order of the meeting.
- After the meeting the pathologist or the Administrator writes „Zaključak konzilijuma” on the case's row of that
  meeting. It is shown on the case and in the meeting list. It is never part of the report: the signed report is not
  reopened or changed and the conclusion is not printed on it. A row with a conclusion is not removed from its
  meeting (the conclusion is cleared first).
- A meeting lists every case put on it, whoever reports it (a board is the department's); opening a case keeps the
  usual rule of who may open it.
- „Lista za konzilijum” (print_html): per case the PH number, hospital patient ID, organ, diagnosis, pTNM / stage and
  the key markers, only from what is saved (the report's synoptic answers, its biomarker addenda and its IHC rows);
  a template without such a field leaves the cell empty. An unsigned case is marked „nije potpisano”.
- Residents see the boards and the conclusions but change nothing; other levels see nothing (may_view / may_edit).
- No patient names or admission numbers anywhere: the PH number and the hospital patient ID only.

The tables are made at every start with CREATE TABLE IF NOT EXISTS (no schema number of their own, as
communications.py); live.py counts their changes in the area „cases”. Adding, removing, the question and the
conclusion write a row of the case's audit log. No Qt here: the windows are in sinoptik/ui/konzilijum.py.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from html import escape

from . import audit_store, numbering, storage

TITLE = "Konzilijum"
FOR_CASE = "Za konzilijum…"
WINDOW = "Konzilijum…"
BOARDS = "Konzilijumi…"
CONCLUSION = "Zaključak konzilijuma"
LIST_TITLE = "Lista za konzilijum"
UNSIGNED = "nije potpisano"
VIEW_PERM = "konzilijum"            # auth.PERMISSIONS: admin, pathologist, resident (look)
EDIT_PERM = "konzilijum_edit"       # admin, pathologist (put cases, order, conclusion)
MAX_NAME = 60
MAX_QUESTION = 500
MAX_CONCLUSION = 2000
CELL_MAX = 300                      # one value in the list and the print

SCHEMA = """
CREATE TABLE IF NOT EXISTS konz_boards (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    retired     INTEGER NOT NULL DEFAULT 0,
    created_by  TEXT,
    created_at  TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_konz_board_name ON konz_boards(name COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS konz_entries (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id         INTEGER NOT NULL,
    board_id        INTEGER NOT NULL,
    meeting_date    TEXT NOT NULL,              -- YYYY-MM-DD
    position        INTEGER NOT NULL DEFAULT 0, -- order within the meeting
    question        TEXT,
    added_by        TEXT,
    added_name      TEXT,                       -- the name as it was then
    added_at        TEXT NOT NULL,
    conclusion      TEXT,
    concluded_by    TEXT,
    concluded_name  TEXT,
    concluded_at    TEXT,
    host            TEXT,
    UNIQUE (case_id, board_id, meeting_date)
);
CREATE INDEX IF NOT EXISTS idx_konz_meeting ON konz_entries(board_id, meeting_date);
CREATE INDEX IF NOT EXISTS idx_konz_case ON konz_entries(case_id);
"""


class KonzError(ValueError):
    """What the window must tell the user as it is."""


def create(conn) -> None:
    """The two tables (CaseDB.upgrade, at every start, before live.create)."""
    conn.executescript(SCHEMA)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def fmt_date(iso: str | None) -> str:
    """'2026-12-12' -> '12.12.2026.'"""
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}." if iso and len(iso) >= 10 else (iso or "")


def _one_line(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def _text(text, limit: int | None = None) -> str:
    """A free text kept with its line breaks (trailing blanks off); cut at `limit` only where a caller asks for it."""
    lines = [ln.rstrip() for ln in str(text or "").replace("\r\n", "\n").split("\n")]
    t = "\n".join(lines).strip()
    return t[:limit] if limit is not None else t


def _limited(text, limit: int, what: str) -> str:
    """TE3 (code review of v0.152.1): a question or conclusion over its limit is refused with a message, never cut
    silently (the window shows a counter and refuses before it gets here)."""
    t = _text(text)
    if len(t) > limit:
        raise KonzError(f"{what} može imati najviše {limit} znakova (sada {len(t)}). Skratite tekst; ništa nije "
                        "sačuvano.")
    return t


class KonzConflict(KonzError):
    """TE3: someone else changed the conclusion after this user opened it. `fresh` is the conclusion as it is now
    (the window shows it), `by` who wrote it."""

    def __init__(self, message: str, fresh: str, by: str = ""):
        super().__init__(message)
        self.fresh, self.by = fresh, by


# ---------------------------------------------------------------- who may
def may_view(user) -> bool:
    return user is None or user.can(VIEW_PERM)


def may_edit(user) -> bool:
    return user is None or user.can(EDIT_PERM)


def may_manage(user) -> bool:
    return user is None or user.can("manage")


def _need(ok: bool, what: str) -> None:
    if not ok:
        raise KonzError(what)


def _audit(conn, case_id: int, action: str, text: str, user) -> None:
    conn.execute("INSERT INTO audit (case_id, at, action, snapshot, user) VALUES (?,?,?,?,?)",
                 (case_id, _now(), action, audit_store.pack(text), user.username if user else None))


# ---------------------------------------------------------------- boards (the Administrator)
def boards(conn, include_retired: bool = False) -> list[dict]:
    """The boards by name; the retired ones only when asked for."""
    sql = "SELECT * FROM konz_boards" + ("" if include_retired else " WHERE retired=0") + " ORDER BY name COLLATE NOCASE"
    return [dict(r) for r in conn.execute(sql)]


def board(conn, board_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM konz_boards WHERE id=?", (board_id,)).fetchone()
    return dict(r) if r else None


def _clean_name(conn, name, exclude: int | None = None) -> str:
    name = _one_line(name, MAX_NAME + 1)
    if not name:
        raise KonzError("Upišite naziv konzilijuma.")
    if len(name) > MAX_NAME:
        raise KonzError(f"Naziv konzilijuma može imati najviše {MAX_NAME} znakova.")
    r = conn.execute("SELECT id FROM konz_boards WHERE name=? COLLATE NOCASE AND id IS NOT ?", (name, exclude)).fetchone()
    if r is not None:
        raise KonzError(f"Konzilijum „{name}” već postoji.")
    return name


def add_board(conn, name: str, user=None) -> int:
    _need(may_manage(user), "Konzilijume unosi administrator.")
    with conn:
        name = _clean_name(conn, name)
        cur = conn.execute("INSERT INTO konz_boards (name, created_by, created_at) VALUES (?,?,?)",
                           (name, user.username if user else None, _now()))
    return cur.lastrowid


def rename_board(conn, board_id: int, name: str, user=None) -> None:
    _need(may_manage(user), "Konzilijume menja administrator.")
    with conn:
        if board(conn, board_id) is None:
            raise KonzError("Konzilijum ne postoji.")
        conn.execute("UPDATE konz_boards SET name=? WHERE id=?", (_clean_name(conn, name, board_id), board_id))


def set_retired(conn, board_id: int, retired: bool, user=None) -> None:
    """Retires a board (it takes no new cases, its meetings stay) or brings it back."""
    _need(may_manage(user), "Konzilijume menja administrator.")
    with conn:
        if board(conn, board_id) is None:
            raise KonzError("Konzilijum ne postoji.")
        conn.execute("UPDATE konz_boards SET retired=? WHERE id=?", (int(bool(retired)), board_id))


# ---------------------------------------------------------------- cases on a meeting
def _check_date(meeting_date) -> str:
    d = str(meeting_date or "")[:10]
    try:
        date.fromisoformat(d)
    except ValueError:
        raise KonzError("Datum konzilijuma nije ispravan.") from None
    return d


def entry(conn, entry_id: int) -> dict | None:
    r = conn.execute("SELECT e.*, b.name AS board_name FROM konz_entries e LEFT JOIN konz_boards b ON b.id = e.board_id"
                     " WHERE e.id=?", (entry_id,)).fetchone()
    return dict(r) if r else None


def _where(e: dict) -> str:
    return f"{e.get('board_name') or ''}, {fmt_date(e.get('meeting_date'))}"


def add_case(conn, case_id: int, board_id: int, meeting_date, question: str = "", user=None,
             host: str | None = None) -> int:
    """Puts a saved case on a board's meeting (at the end of its list); returns the row id."""
    _need(may_edit(user), "Slučaj za konzilijum prijavljuje patolog ili administrator.")
    meeting_date = _check_date(meeting_date)
    question = _limited(question, MAX_QUESTION, "Pitanje za konzilijum")
    with numbering.write_lock(conn):           # fix group 7: the check and the position under the write lock
        if case_id is None or conn.execute("SELECT 1 FROM cases WHERE id=?", (case_id,)).fetchone() is None:
            raise KonzError("Slučaj ne postoji (sačuvajte ga pre prijave za konzilijum).")
        b = board(conn, board_id) if board_id is not None else None
        if b is None:
            raise KonzError("Izaberite konzilijum.")
        if b["retired"]:
            raise KonzError(f"Konzilijum „{b['name']}” je ukinut i ne prima nove slučajeve.")
        if conn.execute("SELECT 1 FROM konz_entries WHERE case_id=? AND board_id=? AND meeting_date=?",
                        (case_id, board_id, meeting_date)).fetchone():
            raise KonzError(f"Slučaj je već na konzilijumu „{b['name']}” {fmt_date(meeting_date)}")
        pos = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM konz_entries WHERE board_id=? AND meeting_date=?",
                           (board_id, meeting_date)).fetchone()[0]
        cur = conn.execute(
            "INSERT INTO konz_entries (case_id, board_id, meeting_date, position, question, added_by, added_name,"
            " added_at, host) VALUES (?,?,?,?,?,?,?,?,?)",
            (case_id, board_id, meeting_date, pos, question or None, user.username if user else None,
             user.display if user else None, _now(), host if host is not None else storage.hostname()))
        _audit(conn, case_id, "konzilijum: prijavljen",
               f"{b['name']}, {fmt_date(meeting_date)}" + (f" – pitanje: {question}" if question else ""), user)
    return cur.lastrowid


def remove(conn, entry_id: int, user=None) -> None:
    """Takes the case off the meeting; refused while a conclusion is written on it."""
    _need(may_edit(user), "Slučaj sa konzilijuma uklanja patolog ili administrator.")
    with conn:
        e = entry(conn, entry_id)
        if e is None:
            raise KonzError("Slučaj više nije na ovom konzilijumu.")
        if (e.get("conclusion") or "").strip():
            raise KonzError("Za ovaj slučaj je upisan zaključak konzilijuma i ne uklanja se sa liste. "
                            "Ako je zaključak upisan greškom, prvo ga obrišite.")
        conn.execute("DELETE FROM konz_entries WHERE id=?", (entry_id,))
        _renumber(conn, e["board_id"], e["meeting_date"])
        _audit(conn, e["case_id"], "konzilijum: uklonjen", _where(e), user)


def _renumber(conn, board_id: int, meeting_date: str) -> None:
    ids = [r[0] for r in conn.execute("SELECT id FROM konz_entries WHERE board_id=? AND meeting_date=?"
                                      " ORDER BY position, id", (board_id, meeting_date))]
    conn.executemany("UPDATE konz_entries SET position=? WHERE id=?", [(i + 1, eid) for i, eid in enumerate(ids)])


def move(conn, entry_id: int, delta: int, user=None) -> bool:
    """Moves the case up (delta -1) or down (+1) in its meeting; False at the top or bottom."""
    _need(may_edit(user), "Redosled konzilijuma menja patolog ili administrator.")
    with conn:
        e = entry(conn, entry_id)
        if e is None:
            raise KonzError("Slučaj više nije na ovom konzilijumu.")
        _renumber(conn, e["board_id"], e["meeting_date"])
        ids = [r[0] for r in conn.execute("SELECT id FROM konz_entries WHERE board_id=? AND meeting_date=?"
                                          " ORDER BY position, id", (e["board_id"], e["meeting_date"]))]
        i = ids.index(entry_id)
        j = i + (1 if delta > 0 else -1)
        if not 0 <= j < len(ids):
            return False
        ids[i], ids[j] = ids[j], ids[i]
        conn.executemany("UPDATE konz_entries SET position=? WHERE id=?", [(k + 1, eid) for k, eid in enumerate(ids)])
    return True


def set_question(conn, entry_id: int, question: str, user=None) -> bool:
    _need(may_edit(user), "Pitanje za konzilijum menja patolog ili administrator.")
    question = _limited(question, MAX_QUESTION, "Pitanje za konzilijum")
    with conn:
        e = entry(conn, entry_id)
        if e is None:
            raise KonzError("Slučaj više nije na ovom konzilijumu.")
        if (e.get("question") or "") == question:
            return False
        conn.execute("UPDATE konz_entries SET question=? WHERE id=?", (question or None, entry_id))
        _audit(conn, e["case_id"], "konzilijum: pitanje", f"{_where(e)} – {question or '(obrisano)'}", user)
    return True


def set_conclusion(conn, entry_id: int, text: str, user=None, host: str | None = None,
                   expected: str | None = None) -> bool:
    """„Zaključak konzilijuma” of the case at that meeting (an empty text clears it). Never touches the report.

    TE3: `expected` is the conclusion as the user saw it when the dialog opened. When it is given and the stored
    conclusion is no longer that (a colleague saved in the meantime), nothing is written and KonzConflict carries
    the fresh text, so two pathologists finishing the list at once never overwrite each other silently. The check
    and the write are one UPDATE, so no other PC can slip in between."""
    _need(may_edit(user), "Zaključak konzilijuma upisuje patolog ili administrator.")
    text = _limited(text, MAX_CONCLUSION, "Zaključak konzilijuma")
    with conn:
        e = entry(conn, entry_id)
        if e is None:
            raise KonzError("Slučaj više nije na ovom konzilijumu.")
        now = e.get("conclusion") or ""
        # KZ1 (code review 2): a conclusion cut at 2,000 characters before v0.157.0 can end in a blank; compare the
        # cleaned form of both, as the user saw it, or such a conclusion could never be changed again
        if expected is not None and _text(now) != _text(expected):
            raise _conflict(e)
        if now == text:
            return False
        guard_sql, guard_args = " AND COALESCE(conclusion, '')=?", (now,)
        if text:
            cur = conn.execute("UPDATE konz_entries SET conclusion=?, concluded_by=?, concluded_name=?, concluded_at=?,"
                               " host=? WHERE id=?" + guard_sql,
                               (text, user.username if user else None, user.display if user else None, _now(),
                                host if host is not None else storage.hostname(), entry_id, *guard_args))
        else:
            cur = conn.execute("UPDATE konz_entries SET conclusion=NULL, concluded_by=NULL, concluded_name=NULL,"
                               " concluded_at=NULL WHERE id=?" + guard_sql, (entry_id, *guard_args))
        if cur.rowcount != 1:                         # changed between the read and the write
            raise _conflict(entry(conn, entry_id) or e)
        _audit(conn, e["case_id"], "zaključak konzilijuma" if text else "zaključak konzilijuma obrisan",
               f"{_where(e)}" + (f"\n{text}" if text else ""), user)
    return True


def _conflict(e: dict) -> KonzConflict:
    fresh = e.get("conclusion") or ""
    by = e.get("concluded_name") or e.get("concluded_by") or ""
    when = (e.get("concluded_at") or "")[:16].replace("T", " ")
    if fresh:
        who = f" ({by}{', ' + when if when else ''})" if by or when else ""
        msg = (f"Zaključak je u međuvremenu promenio drugi korisnik{who}. Vaš tekst nije sačuvan; prikazan je "
               "zaključak kakav je sada – dopunite ga i sačuvajte ponovo.")
    else:
        msg = ("Zaključak je u međuvremenu obrisao drugi korisnik. Vaš tekst nije sačuvan; proverite i sačuvajte "
               "ponovo.")
    return KonzConflict(msg, fresh, by)


# ---------------------------------------------------------------- reading
_CASE_COLS = ("c.case_number, c.patient_id, c.protocol_id, c.status, c.answers, c.created_by, c.prepared_by,"
              " c.finalized_by, c.assigned_to")


def meeting(conn, board_id: int, meeting_date) -> list[dict]:
    """The cases of one meeting in their order (a deleted case is left out)."""
    return [dict(r) for r in conn.execute(
        f"SELECT e.*, b.name AS board_name, {_CASE_COLS} FROM konz_entries e JOIN cases c ON c.id = e.case_id"
        " LEFT JOIN konz_boards b ON b.id = e.board_id WHERE e.board_id=? AND e.meeting_date=?"
        " ORDER BY e.position, e.id", (board_id, str(meeting_date)[:10]))]


def meetings(conn, board_id: int) -> list[tuple[str, int]]:
    """(date, number of cases) of every meeting of the board, newest first."""
    return [(r[0], r[1]) for r in conn.execute(
        "SELECT e.meeting_date, COUNT(*) FROM konz_entries e JOIN cases c ON c.id = e.case_id WHERE e.board_id=?"
        " GROUP BY e.meeting_date ORDER BY e.meeting_date DESC", (board_id,))]


def case_entries(conn, case_id: int | None) -> list[dict]:
    """The boards and meetings of one case, oldest meeting first."""
    if case_id is None:
        return []
    return [dict(r) for r in conn.execute(
        "SELECT e.*, b.name AS board_name FROM konz_entries e LEFT JOIN konz_boards b ON b.id = e.board_id"
        " WHERE e.case_id=? ORDER BY e.meeting_date, b.name COLLATE NOCASE, e.id", (case_id,))]


def entry_line(e: dict) -> str:
    """„Dojka, 12.12.2026. – pitanje: … – zaključak: …” (one line of the case strip)."""
    line = _where(e)
    if e.get("question"):
        line += f" – pitanje: {_one_line(e['question'], CELL_MAX)}"
    if e.get("conclusion"):
        line += f" – zaključak: {_one_line(e['conclusion'], CELL_MAX)}"
    return line


# ---------------------------------------------------------------- what the list shows of a case
# Key markers: (label, synoptic item ids in the order tried, regular expression of IHC antibody names or None).
# A synoptic value of the report or of a biomarker addendum wins over an IHC row of the same marker.
_HER2 = r"(?<![a-z0-9])(her[\s-]?2|c-?erb-?b-?2|erbb2|4b5|herceptest)(?![a-z0-9])"
KEY_MARKERS: tuple[tuple[str, tuple[str, ...], str | None], ...] = (
    ("ER", ("er_percent", "estrogen_receptor_status"), r"^\s*(er|esr1?|estrogen\w*|estrogensk\w*)\b"),
    ("PR", ("pr_percent", "progesterone_receptor_status"), r"^\s*(pr|pgr|progesteron\w*)\b"),
    ("HER2", ("her2_ihc", "her2_by_immunohistochemistry_status", "her2_by_ihc", "her2"), _HER2),
    ("HER2 ISH", ("her2_ish", "ratio_less_than_2_0_and_less_than_4_0_he", "number_of_observers_and_number_of_tumor",
                  "her2_by_in_situ_hybridization_status", "her2_by_ish"), None),   # v0.150.0: CAP breast / gyn
                  # biomarker ISH result items (the "…_status" id is a heading and never has a value)
    ("Ki-67", ("ki67", "ki_67_proliferative_index", "ki_67_labeling_index", "ki_67_ihc_results"),
     r"(ki[\s-]?67|mib[\s-]?1)"),
    ("MMR", ("mmr_interpretation", "mmr_ihc_results", "mmr_immunohistochemistry"), None),
    ("MLH1", ("mlh1_result", "mlh1"), r"(?<![a-z0-9])mlh[\s-]?1(?![a-z0-9])"),
    ("PMS2", ("pms2_result", "pms2"), r"(?<![a-z0-9])pms[\s-]?2(?![a-z0-9])"),
    ("MSH2", ("msh2_result", "msh2"), r"(?<![a-z0-9])msh[\s-]?2(?![a-z0-9])"),
    ("MSH6", ("msh6_result", "msh6"), r"(?<![a-z0-9])msh[\s-]?6(?![a-z0-9])"),
    ("PD-L1", ("pd_l1_22c3_ihc_interpretation", "pd_l1_sp263_ihc_interpretation", "pd_l1_28_8_ihc_interpretation",
               "pd_l1_sp142_ihc_interpretation", "pd_l1_status", "pd_l1_ihc_results"),
     r"(pd[\s-]?l[\s-]?1|22c3|sp263|sp142|28-8)"),
    ("p16", ("p16_immunohistochemistry", "p16_ihc", "p16_ihc_as_a_surrogate_for_transcription", "p16"),
     r"(?<![a-z0-9])p16(ink4a?)?(?![a-z0-9])"),
)
_KEY_RX = [(label, items, re.compile(rx, re.I) if rx else None) for label, items, rx in KEY_MARKERS]
DX_SECTION_IDS = ("diagnosis", "morphologic_diagnosis")     # = amendments.DX_SECTION_IDS
DX_ITEM_IDS = ("histologic_type", "histologic_type_2", "histologic_type_3", "histologic_type_and_grade",
               "histologic_tumor_types_and_subtypes", "diagnosis", "category",
               "histologic_grade", "overall_grade", "grade", "highest_grade", "integrated_histologic_molecular_grade")


def _answers(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        a = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return a if isinstance(a, dict) else {}


def _addenda(conn, case_id: int) -> list[tuple[str, dict]]:
    out = []
    for pid, raw in conn.execute("SELECT protocol_id, answers FROM addenda WHERE case_id=? AND answers IS NOT NULL"
                                 " ORDER BY id", (case_id,)):
        a = _answers(raw)
        if a:
            out.append((pid, a))
    return out


def _rows(protocol, answers: dict) -> list[dict]:
    if protocol is None or not answers:
        return []
    try:
        return protocol.render_items(answers)
    except Exception:                        # noqa: BLE001 - an old version a changed template cannot read: nothing
        return []


def organ(protocol) -> str:
    return (getattr(protocol, "title", "") or "").split("–")[0].strip()


def diagnosis(protocol, answers: dict, rows: list[dict] | None = None) -> str:
    """The diagnosis as saved: the template's own diagnosis section, else its histologic type and grade lines; an
    ex tempore case: its ex tempore finding."""
    from . import case_sections
    if case_sections.frozen_active(answers):
        return _one_line(case_sections.frozen_text(answers), CELL_MAX)
    rows = _rows(protocol, answers) if rows is None else rows
    own = [r["value"] for r in rows if r["section_id"] in DX_SECTION_IDS]
    if not own:
        own = [r["value"] for r in rows if r["item_id"] in DX_ITEM_IDS]
    seen, out = set(), []
    for v in own:
        v = _one_line(v, CELL_MAX)
        if v and v.casefold() not in seen:
            seen.add(v.casefold())
            out.append(v)
    return _one_line("; ".join(out), CELL_MAX)


def stage(protocol, answers: dict, rows: list[dict] | None = None) -> str:
    """pTNM from the answered pT / pN / pM items and a FIGO stage where the template has one."""
    from . import calculators
    if protocol is None:
        return ""
    parts = []
    try:
        core = calculators.tnm_core(protocol, answers)
    except Exception:                        # noqa: BLE001 - an answer an old template cannot read
        core = None
    if core:
        parts.append(core)
    rows = _rows(protocol, answers) if rows is None else rows
    parts += [f"FIGO {_one_line(r['value'], 80)}" for r in rows if r["item_id"].startswith("figo_stage")]
    return " · ".join(parts)


def _extra_matchers(conn) -> list:
    """The antibody names of the markers „Stope pozitivnosti” follows (positivity.MARKERS, with the
    Administrator's aliases), so a predictive IHC result outside the fixed list is not left out."""
    from . import positivity
    try:
        conf = positivity.settings(conn)
    except Exception:                        # noqa: BLE001 - defaults
        conf = {}
    return [positivity._names(m, conf.get(m.key, {}).get("aliases", "")) for m in positivity.MARKERS if m.names]


def markers(protocols: dict, protocol_id: str, answers: dict, addenda=(), extra=()) -> list[str]:
    """The key markers of a case as saved: „ER: 90 %”, „HER2 pozitivan (skor 3+)”, … ."""
    from . import ihc
    synoptic: list[dict] = []
    for pid, ans in ((protocol_id, answers), *addenda):
        synoptic += _rows(protocols.get(pid), ans)
    by_item: dict[str, str] = {}
    for r in synoptic:
        by_item.setdefault(r["item_id"], _one_line(r["value"], 120))
    ihc_rows = []
    for ans in (answers, *(a for _p, a in addenda)):
        ihc_rows += [r for r in ihc.rows_of((ans or {}).get("_ihc")) if r.get("result") and ihc.complete(r)]
    out, used = [], set()
    for label, items, rx in _KEY_RX:
        hit = next((by_item[i] for i in items if i in by_item), None)
        mine = [k for k, r in enumerate(ihc_rows) if rx is not None and rx.search(r["antibody"] or "")]
        used |= set(mine)
        if hit:
            out.append(f"{label}: {hit}")
        elif mine:
            out.append(", ".join(ihc.phrase(ihc_rows[k], ihc_rows) for k in mine))
    for k, r in enumerate(ihc_rows):                 # other predictive markers „Stope pozitivnosti” follows
        if k not in used and any(m(r["antibody"] or "") for m in extra):
            out.append(ihc.phrase(r, ihc_rows))
    return out


def summary(conn, protocols: dict, row: dict, extra=None) -> dict:
    """What the list and the print show of one case: organ, diagnosis, stage, markers, signed."""
    p = protocols.get(row.get("protocol_id"))
    answers = _answers(row.get("answers"))
    rows = _rows(p, answers)
    extra = _extra_matchers(conn) if extra is None else extra
    return {"organ": organ(p) if p else (row.get("protocol_id") or ""),
            "diagnosis": diagnosis(p, answers, rows),
            "stage": stage(p, answers, rows),
            "markers": markers(protocols, row.get("protocol_id"), answers, _addenda(conn, row["case_id"]), extra),
            "signed": row.get("status") == "final"}


def meeting_rows(conn, protocols: dict, board_id: int, meeting_date) -> list[dict]:
    """meeting() with summary() of every case under "s"."""
    extra = _extra_matchers(conn)
    out = []
    for r in meeting(conn, board_id, meeting_date):
        r["s"] = summary(conn, protocols, r, extra)
        out.append(r)
    return out


# ---------------------------------------------------------------- the print
def print_html(board_name: str, meeting_date, rows: list[dict], printed_by: str = "") -> str:
    """„Lista za konzilijum”: one row per case, in the meeting's order. No colours, no patient names."""
    h = (f"<h2>{escape(LIST_TITLE)}: {escape(board_name or '')}</h2>"
         f"<p>Datum konzilijuma: <b>{escape(fmt_date(str(meeting_date)[:10]))}</b> · Broj slučajeva: {len(rows)}"
         f" · Odštampano: {escape(datetime.now().strftime('%d.%m.%Y. %H:%M'))}"
         + (f" · {escape(printed_by)}" if printed_by else "") + "</p>")
    head = ("R. br.", "Slučaj", "Dijagnoza · pTNM / stadijum · markeri", "Pitanje", CONCLUSION)
    out = ["<table border='1' cellspacing='0' cellpadding='4' width='100%'><thead><tr>"
           + "".join(f"<th>{escape(c)}</th>" for c in head) + "</tr></thead><tbody>"]
    for i, r in enumerate(rows, 1):
        s = r.get("s") or {}
        case = (f"<b>{escape(r.get('case_number') or '')}</b><br>ID: {escape(r.get('patient_id') or '')}"
                f"<br>{escape(s.get('organ') or '')}" + ("" if s.get("signed") else f"<br><i>{escape(UNSIGNED)}</i>"))
        dx = [escape(s.get("diagnosis") or "")]
        if s.get("stage"):
            dx.append(f"<b>{escape(s['stage'])}</b>")
        if s.get("markers"):
            dx.append(escape("; ".join(s["markers"])))
        q = escape(r.get("question") or "").replace("\n", "<br>")
        c = escape(r.get("conclusion") or "").replace("\n", "<br>")
        out.append(f"<tr><td>{i}.</td><td>{case}</td><td>{'<br>'.join(d for d in dx if d)}</td><td>{q}</td>"
                   f"<td>{c}</td></tr>")
    out.append("</tbody></table>")
    if not rows:
        out = ["<p>Na ovom konzilijumu nema prijavljenih slučajeva.</p>"]
    return "<html><body>" + h + "".join(out) + "</body></html>"


def export_name(board_name: str, meeting_date) -> str:
    safe = re.sub(r"[^\w-]+", "_", board_name or "konzilijum", flags=re.UNICODE).strip("_")
    return f"Konzilijum_{safe}_{str(meeting_date)[:10]}.pdf"
