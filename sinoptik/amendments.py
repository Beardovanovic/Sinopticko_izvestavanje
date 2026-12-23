"""Amended reports: the kind of change and „Prethodno izvešteno kao” (P4, coordinator's design of 4 Dec 2026).

A signed report is reopened with „Izmeni izveštaj” (CaseDB.amend: the signed version goes to report_versions, the case
becomes a draft of the next version). When that draft is signed again and it differs from the last signed version,
the sign-out asks for the kind of change – a required choice, one click (KINDS); a short reason is required for the
first two (REASON_NEEDED). The amended report then prints, under the existing „IZMENJENI IZVEŠTAJ” line:

    Vrsta izmene: Izmena dijagnoze · 04.12.2026. · dr Petar Patolog
    Prethodno izvešteno kao: <the diagnosis line(s) of the previous signed version>      (only „Izmena dijagnoze”)
    Izmenjeni delovi: Tumor, Margine                                                     (the other kinds)

The previous diagnosis is read from the stored previous version (its answers with its own protocol), never typed:
diagnosis_lines(). When nothing is found, no „Prethodno izvešteno kao” line is printed (the clinicians who read the
report cannot open „Istorija”); the changed sections are printed instead. An Administrator can switch that line off
(setting PREVIOUS_KEY).

Addenda are not amendments and stay as they are. The text is stored in cases.report_text when the case is signed,
so the centres that read signed reports (order_links.signed_report) see the same block.

One row of `report_amendments` per signed amended version, made with CREATE TABLE IF NOT EXISTS (no schema number of
its own); the Administrator lists a period with counts per kind and Excel export. A record of what changed in reports,
not peer review: no comparison between pathologists. No Qt here.
"""
from __future__ import annotations

import json
from datetime import datetime

from . import audit_store, case_sections, storage
from . import xlsx_out

KINDS = {"dijagnoza": "Izmena dijagnoze", "podaci": "Ispravka podataka", "dopuna": "Dopuna",
         "tekst": "Ispravka teksta"}
HINTS = {"dijagnoza": "dijagnoza je promenjena",
         "podaci": "ispravljeni identifikacioni podaci, uzorak, strana, lokalizacija ili drugi podaci",
         "dopuna": "dodata informacija, dijagnoza nije promenjena",
         "tekst": "samo greške u kucanju ili formulacija"}
REASON_NEEDED = ("dijagnoza", "podaci")
MAX_REASON = 500
TITLE = "Vrsta izmene izveštaja"
PREVIOUS_KEY = "amend_print_previous"     # "0": no „Prethodno izvešteno kao” line (Administrator); default on
PREVIOUS_LABEL = "Prethodno izvešteno kao"
SECTIONS_LABEL = "Izmenjeni delovi"
DATA_SECTION = "Podaci o slučaju"         # case number, patient ID
PROTOCOL_SECTION = "Protokol"
# protocols with a diagnosis section of their own (nt_*, cy_*, cap_hn_bmk)
DX_SECTION_IDS = ("diagnosis", "morphologic_diagnosis")
# a CAP protocol without one: the histologic type and grade lines (and the pTNM summary line)
DX_ITEM_IDS = ("histologic_type", "histologic_type_2", "histologic_type_3", "histologic_type_and_grade",
               "histologic_grade", "overall_grade", "grade", "highest_grade", "integrated_histologic_molecular_grade")

SCHEMA = """
CREATE TABLE IF NOT EXISTS report_amendments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id      INTEGER NOT NULL,
    from_version INTEGER NOT NULL,
    to_version   INTEGER NOT NULL,
    kind         TEXT NOT NULL,             -- dijagnoza | podaci | dopuna | tekst
    reason       TEXT,
    sections     TEXT,                      -- JSON list of the changed sections (their names)
    previous     TEXT,                      -- JSON list: the diagnosis line(s) of the previous signed version
    by_user      TEXT,
    by_name      TEXT,
    at           TEXT NOT NULL,             -- local time, ISO
    host         TEXT,
    UNIQUE (case_id, to_version)
);
CREATE INDEX IF NOT EXISTS idx_amend_at ON report_amendments(at);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _date(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}." if iso and len(iso) >= 10 else (iso or "")


def create(conn) -> None:
    """The table (CaseDB.upgrade, at every start, before live.create)."""
    conn.executescript(SCHEMA)


def print_previous(db) -> bool:
    return (db.setting(PREVIOUS_KEY, "1") or "1") != "0"


def set_print_previous(db, on: bool) -> None:
    db.set_setting(PREVIOUS_KEY, "1" if on else "0")


# ---------------------------------------------------------------- what changed, what was reported before
def _one_line(value) -> str:
    return " ".join(str(value or "").split())


def _row_line(row: dict) -> str:
    return f"{row['label']}{row.get('sep') or ': '}{_one_line(row['value'])}"


def diagnosis_lines(protocol, answers: dict | None) -> list[str]:
    """The diagnosis of a signed version, read from its answers with its own protocol:
    (1) a section „Dijagnoza” of the protocol (nt_*, cy_*, cap_hn_bmk): its lines;
    (2) otherwise the histologic type and grade lines and the pTNM summary line;
    (3) an ex tempore case: its EX TEMPORE NALAZ.  [] when nothing is found."""
    answers = answers or {}
    if case_sections.frozen_active(answers):
        text = case_sections.frozen_text(answers)
        return [_one_line(text)] if text.strip() else []
    if protocol is None:
        return []
    try:
        rows = protocol.render_items(answers)
    except Exception:                      # an old version a changed protocol cannot render: nothing found
        return []
    own = [_row_line(r) for r in rows if r["section_id"] in DX_SECTION_IDS]
    if own:
        return own
    out = [_row_line(r) for r in rows if r["item_id"] in DX_ITEM_IDS]
    if out and protocol.summary:
        from . import calculators
        try:
            s = calculators.SUMMARIES[protocol.summary](protocol, answers)
        except Exception:
            s = None
        if s:
            out.append(_one_line(s.splitlines()[0]))
    return out


def _sections(protocol, answers: dict) -> dict[str, list]:
    out: dict[str, list] = {}
    if protocol is None:
        return out
    try:
        rows = protocol.render_items(answers)
    except Exception:
        return out
    for r in rows:
        out.setdefault(r["section"], []).append((r["label"], r["value"], r.get("note")))
    return out


def _meta_of_text(text: str) -> dict:
    """Case number and patient ID as a signed version printed them (report_versions keeps only the text)."""
    out = {}
    for line in (text or "").splitlines()[:8]:
        for key, label in (("case_number", "Broj slučaja: "), ("patient_id", "ID pacijenta: ")):
            if line.startswith(label):
                out[key] = line[len(label):].strip()
    return out


def changed_sections(old_protocol, old_answers: dict | None, old_text: str, new_protocol, new_answers: dict | None,
                     new_meta: dict | None) -> list[str]:
    """The names of the parts of the report that differ between the last signed version and the new one, in the order
    of the new report. [] when nothing differs."""
    old_answers, new_answers, new_meta = old_answers or {}, new_answers or {}, new_meta or {}
    out: list[str] = []
    old_meta = _meta_of_text(old_text)
    if old_meta and any((old_meta.get(k) or "") != (new_meta.get(k) or "").strip()
                        for k in ("case_number", "patient_id")):    # not compared for a text that printed neither
        out.append(DATA_SECTION)
    if getattr(old_protocol, "id", None) != getattr(new_protocol, "id", None):
        out.append(PROTOCOL_SECTION)
    old_s, new_s = _sections(old_protocol, old_answers), _sections(new_protocol, new_answers)
    for title in [*new_s, *[t for t in old_s if t not in new_s]]:
        if old_s.get(title) != new_s.get(title) and title not in out:
            out.append(title)
    for title, get in ((case_sections.IHC_TITLE, case_sections.ihc_lines),
                       (case_sections.SENDOUT_TITLE, case_sections.sendout_text),
                       (case_sections.FROZEN_TITLE, case_sections.frozen_text)):
        if get(old_answers) != get(new_answers):
            out.append(title)
    return out


# ---------------------------------------------------------------- the printed block
def block_lines(rec: dict | None, show_previous: bool = True) -> list[str]:
    """The lines printed under „IZMENJENI IZVEŠTAJ” for a record (or the answer waiting to be signed)."""
    if not rec or rec.get("kind") not in KINDS:
        return []
    head = " · ".join(p for p in (f"Vrsta izmene: {KINDS[rec['kind']]}", _date(rec.get("at")),
                                  rec.get("by_name") or rec.get("by_user") or "") if p)
    lines = [head]
    previous = _list(rec.get("previous"))
    sections = _list(rec.get("sections"))
    if rec["kind"] == "dijagnoza" and show_previous and previous:
        if len(previous) == 1:
            lines.append(f"{PREVIOUS_LABEL}: {previous[0]}")
        else:
            lines += [f"{PREVIOUS_LABEL}:", *(f"    {p}" for p in previous)]
    elif sections:
        lines.append(f"{SECTIONS_LABEL}: {', '.join(sections)}")
    return lines


def _list(value) -> list[str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return [value] if value else []
    return [str(v) for v in (value or []) if str(v).strip()]


def amended_line(line: str, rec: dict | None, old_reason: str | None, show_previous: bool = True) -> str:
    """The „IZMENJENI IZVEŠTAJ …” line of meta() with the reason confirmed at signing and the block under it."""
    if not rec:
        return line
    reason = (rec.get("reason") or "").strip()
    old = (old_reason or "").strip()
    if reason and old and reason != old:
        line = line.replace(f"Razlog izmene: {old}.", f"Razlog izmene: {reason}.", 1)
    return "\n".join([line, *block_lines(rec, show_previous)])


# ---------------------------------------------------------------- storage
def check(kind: str, reason: str = "") -> str:
    """The reason as kept; raises ValueError for what the dialog must ask again."""
    if kind not in KINDS:
        raise ValueError("Izaberite vrstu izmene izveštaja.")
    reason = " ".join(str(reason or "").split())[:MAX_REASON]
    if kind in REASON_NEEDED and not reason:
        raise ValueError(f"Za „{KINDS[kind]}” upišite kratak razlog.")
    return reason


def record(conn, case_id: int, to_version: int, kind: str, reason: str = "", sections=(), previous=(), user=None,
           at: str | None = None, host: str | None = None) -> int:
    """Written once the amended version is signed. The reason confirmed at signing also becomes the case's
    amend_reason (the „IZMENJENI” line and the note the centres see)."""
    reason = check(kind, reason)
    at = at or _now()
    by_name = user.display if user else None
    with conn:
        conn.execute(
            "INSERT INTO report_amendments (case_id, from_version, to_version, kind, reason, sections, previous,"
            " by_user, by_name, at, host) VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(case_id, to_version) DO UPDATE"
            " SET kind=excluded.kind, reason=excluded.reason, sections=excluded.sections, previous=excluded.previous,"
            " by_user=excluded.by_user, by_name=excluded.by_name, at=excluded.at, host=excluded.host",
            (case_id, to_version - 1, to_version, kind, reason or None,
             json.dumps(list(sections), ensure_ascii=False), json.dumps(list(previous), ensure_ascii=False),
             user.username if user else None, by_name, at, host if host is not None else storage.hostname()))
        if reason:
            conn.execute("UPDATE cases SET amend_reason=? WHERE id=? AND version=?", (reason, case_id, to_version))
        conn.execute("INSERT INTO audit (case_id, at, action, snapshot, user, reason) VALUES (?,?,?,?,?,?)",
                     (case_id, at, "vrsta izmene", audit_store.pack("\n".join(block_lines(
                         {"kind": kind, "at": at, "by_name": by_name, "sections": list(sections),
                          "previous": list(previous)}))), user.username if user else None, reason or None))
        return conn.execute("SELECT id FROM report_amendments WHERE case_id=? AND to_version=?",
                            (case_id, to_version)).fetchone()[0]


def for_version(conn, case_id: int | None, version: int | None) -> dict | None:
    if case_id is None or not version:
        return None
    r = conn.execute("SELECT * FROM report_amendments WHERE case_id=? AND to_version=?", (case_id, version)).fetchone()
    return dict(r) if r else None


# ---------------------------------------------------------------- the Administrator's list
HEADER = ["Datum", "Broj slučaja", "ID pacijenta", "Verzija", "Vrsta izmene", "Razlog", "Izmenjeni delovi",
          "Prethodno izvešteno kao", "Potpisao/la"]


def period(conn, date_from: str, date_to: str) -> list[dict]:
    """Every amended version signed between the two dates (inclusive, 'YYYY-MM-DD'), newest first."""
    return [dict(r) for r in conn.execute(
        "SELECT a.*, c.case_number, c.patient_id FROM report_amendments a JOIN cases c ON c.id = a.case_id"
        " WHERE substr(a.at, 1, 10) BETWEEN ? AND ? ORDER BY a.at DESC, a.id DESC", (date_from, date_to))]


def counts(recs: list[dict]) -> dict[str, int]:
    """{kind: n} in the order of KINDS, every kind listed."""
    out = {k: 0 for k in KINDS}
    for r in recs:
        if r["kind"] in out:
            out[r["kind"]] += 1
    return out


def table_rows(recs: list[dict]) -> list[list[str]]:
    return [[_date(r["at"]), r.get("case_number") or "", r.get("patient_id") or "",
             f"{r['from_version']} → {r['to_version']}", KINDS.get(r["kind"], r["kind"]), r.get("reason") or "",
             ", ".join(_list(r.get("sections"))), "; ".join(_list(r.get("previous"))),
             r.get("by_name") or r.get("by_user") or ""] for r in recs]


def to_xlsx(path, recs: list[dict]) -> None:
    """The records and, on a second sheet, the counts per kind."""
    from openpyxl import load_workbook

    from .search_export import to_xlsx as write
    write(path, HEADER, table_rows(recs), title="Izmenjeni izveštaji")
    wb = load_workbook(path)
    ws = wb.create_sheet("Zbir")
    xlsx_out.append(ws, ["Vrsta izmene", "Broj"])
    for k, n in counts(recs).items():
        xlsx_out.append(ws, [KINDS[k], n])
    xlsx_out.append(ws, ["Ukupno", len(recs)])
    xlsx_out.save(wb, path)
