"""Ex tempore (frozen section) – v0.48, schema 11.

Bojan, 27 Nov 2026: a case is marked as ex tempore when it is created and gets its protocol number; at that moment
it has only the Makroskopski opis. When the macroscopy is finished („Završeno”), the case moves to its second stage
and waits for the pathologist's EX TEMPORE NALAZ. Once the ex tempore is finished (signed), the same specimen may get
another protocol number for regular histological processing – always nnnn+1/yy of the ex tempore nnnn/yy (or a
range that starts with it); not every ex tempore gets one. Then the whole Makroskopski opis is copied to the new
number and from then on is one text shared by both cases (CaseDB._share_gross). The specimen is found under both numbers, but only the second
(linked) case carries both numbers and has the protocol parameters.

Stored in the shared database:
  cases.et_stage  – of an ex tempore case: 'gross' (macroscopy) or 'finding' (waits for EX TEMPORE NALAZ);
                    NULL for every other case. A signed ex tempore case keeps 'finding' (status says it is done).
  cases.et_case   – of the linked regular case: the id of its ex tempore case (at most one case per ex tempore).
The answers key case_sections.FROZEN_KEY ({"active", "text"}) still holds the finding and drives the v0.39 layout.

Until v0.47 the rest of the material got the next number nnnn+1/yy automatically (table frozen_pairs). That rule is
gone: the second number is given only by the user's action, after the finding is signed. Pairs made by the old rule become linked pairs on the upgrade to schema 11 when both
cases can be told unambiguously (migrate_pairs); the others stay as they were and are counted.
"""
from __future__ import annotations

import json
from datetime import datetime

from . import case_sections, casenum, storage

STAGE_GROSS = "gross"
STAGE_FINDING = "finding"
STAGES = (STAGE_GROSS, STAGE_FINDING)
STAGE_LABEL = {STAGE_GROSS: "makroskopija", STAGE_FINDING: "čeka ex tempore nalaz"}
MIGRATION_KEY = "ex_tempore_migration"     # settings: "linked=N;left=M" from the upgrade to schema 11

SECOND_NUMBER_TITLE = "Dodeli broj za redovnu obradu…"


def norm_case(text: str) -> str:
    """'01234/2026', '1234-26' -> '1234/26'; a range '111-114/26' -> its first number '111/26'; '' otherwise."""
    return casenum.first_key(text or "")


def stage_text(case: dict | None) -> str:
    """What the case list says of an ex tempore case: '' for any other case and for a signed one."""
    if not case or case.get("status") == "final":
        return ""
    return STAGE_LABEL.get(case.get("et_stage") or "", "")


def report_line(other: str) -> str:
    """The line the linked regular case's report starts with (the ex tempore case's report names only itself)."""
    return f"Deo materijala je upućen na ex tempore analizu pod brojem {other}." if other else ""


def with_line(line: str, report_text: str) -> str:
    return f"{line}\n\n{report_text}" if line else report_text


def both_numbers(number: str, et_number: str) -> str:
    """How the linked case's number is shown: '815/26 (ex tempore 812/26)'."""
    return f"{number} (ex tempore {et_number})" if et_number else number


def list_label(row: dict) -> tuple[str, str]:
    """(number, note) of a case list row (db.quick_search): a linked case shows both numbers and, when it was
    found only through the ex tempore number, the note 'povezan'; an ex tempore case is marked 'ET' and, until
    it is signed, the note says its stage ('čeka ex tempore nalaz')."""
    number = row.get("case_number") or ""
    if row.get("et_stage"):
        return f"ET {number}", stage_text(row) or ("povezan" if row.get("et_hit") else "")
    return both_numbers(number, row.get("et_number") or ""), "povezan" if row.get("et_hit") else ""


def second_number(et_number: str) -> str:
    """The regular number of an ex tempore nnnn/yy: always nnnn+1/yy of the same year (Bojan, 27 Nov 2026);
    '' when there is none (not a single number, or nnnn is the last number of the year)."""
    k = casenum.parse(et_number or "", saved=True)
    if k is None or k.is_range or k.first >= casenum.MAX_NUMBER:
        return ""
    return f"{k.first + 1}/{k.yy}"


def check_second_number(db, et_case: dict, text: str) -> tuple[str | None, str]:
    """(the number as it is saved, '') when `text` may become the regular number of the ex tempore case, else
    (None, why). It must be nnnn+1/yy of the ex tempore nnnn/yy, or a range that starts with it (the rest of the
    material, as in v0.40), and no other case may hold any of its numbers."""
    if et_case is None or not et_case.get("et_stage"):
        return None, "Slučaj nije ex tempore."
    if et_case.get("status") != "final":
        return None, "Broj za redovnu obradu dodeljuje se kad je ex tempore nalaz završen (potpisan)."
    if db.et_linked(et_case["id"]):
        return None, "Ovaj ex tempore već ima broj za redovnu obradu."
    expected = second_number(et_case.get("case_number") or "")
    if not expected:
        return None, f"Ex tempore {et_case.get('case_number')} nema sledeći broj za redovnu obradu."
    number, why = casenum.check(text)
    if number is None:
        return None, why
    want = casenum.parse(expected)
    if (number.first, number.year) != (want.first, want.year):
        return None, (f"Redovna obrada ex tempore {et_case.get('case_number')} nosi broj {expected} (ili raspon koji "
                      f"počinje tim brojem, npr. {want.first}-{want.first + 2}/{want.yy}).")
    taken = db.numbered_cases(number.text())
    if taken:
        return None, (f"Broj {number.text()} već pripada slučaju {taken[0]['case_number']}, pa se ne može dodeliti "
                      "redovnoj obradi ovog ex tempore.")
    return number.text(), ""


def gross_answers(protocol, answers: dict) -> dict:
    """The full Makroskopski opis of an ex tempore case: every answer of the gross section (v0.39 frozen_ids)."""
    ids = protocol.frozen_ids()
    return {k: v for k, v in (answers or {}).items() if k in ids}


def migrate_pairs(conn) -> tuple[int, int]:
    """Schema 11: frozen_pairs of the old automatic rule -> linked pairs, where both numbers are each held by
    exactly one case (and the rest is not linked already). Returns (linked, left as they were)."""
    try:
        pairs = conn.execute("SELECT frozen_case, main_case FROM frozen_pairs").fetchall()
    except storage.OperationalErrors:
        return 0, 0
    linked = left = 0
    for frozen, main in pairs:
        f_ids = _owners(conn, frozen, starts=False)
        m_ids = _owners(conn, main, starts=True)
        if len(f_ids) == 1 and len(m_ids) == 1 and f_ids != m_ids:
            fid, mid = f_ids[0], m_ids[0]
            busy = conn.execute("SELECT 1 FROM cases WHERE (et_case=? AND id!=?) OR (id=? AND et_case IS NOT NULL"
                                " AND et_case!=?)", (fid, mid, mid, fid)).fetchone()
            if busy is None:
                conn.execute("UPDATE cases SET et_case=? WHERE id=?", (fid, mid))
                conn.execute("UPDATE cases SET et_stage=COALESCE(et_stage, ?) WHERE id=?", (STAGE_FINDING, fid))
                linked += 1
                continue
        left += 1
    return linked, left


def mark_stages(conn) -> int:
    """Schema 11: every case saved as an ex tempore (answers _ex_tempore active) gets its stage: 'finding' – it was
    already the pathologist's. Returns how many."""
    n = 0
    for cid, blob in conn.execute("SELECT id, answers FROM cases WHERE et_stage IS NULL").fetchall():
        try:
            answers = json.loads(blob or "{}")
        except ValueError:
            continue
        if case_sections.frozen_active(answers):
            conn.execute("UPDATE cases SET et_stage=? WHERE id=?", (STAGE_FINDING, cid))
            n += 1
    return n


def _owners(conn, number: str, starts: bool) -> list[int]:
    """Ids of the cases holding the number (starts: a range that begins with it, as the old rest 111-114/26)."""
    k = casenum.parse(number or "", saved=True)
    if k is None:
        return []
    if starts:
        rows = conn.execute("SELECT case_id FROM case_nums n WHERE year=? AND num=? AND num ="
                            " (SELECT MIN(num) FROM case_nums m WHERE m.case_id=n.case_id)", (k.year, k.first))
    else:
        rows = conn.execute("SELECT case_id FROM case_nums n WHERE year=? AND num=? AND"
                            " (SELECT COUNT(*) FROM case_nums m WHERE m.case_id=n.case_id)=1", (k.year, k.first))
    return sorted({r[0] for r in rows})


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")
