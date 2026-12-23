"""Test helper (v0.154.0): cases that exist, for the checks that refuse a number no case has (case_lookup).

add_cases(conn, "10/26", "110-114/26") writes bare rows into `cases` and `case_nums` – of a CaseDB's connection,
or of a plain sqlite connection, where the two tables are made first. Nothing else of a case is filled in.
"""
from __future__ import annotations

from sinoptik import casenum

_CASES = """CREATE TABLE IF NOT EXISTS cases (id INTEGER PRIMARY KEY AUTOINCREMENT, case_number TEXT NOT NULL,
    patient_id TEXT, pathologist TEXT, protocol_id TEXT NOT NULL, protocol_version TEXT NOT NULL,
    answers TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft', report_text TEXT, created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL, finalized_at TEXT)"""
_NUMS = "CREATE TABLE IF NOT EXISTS case_nums (case_id INTEGER NOT NULL, year INTEGER NOT NULL, num INTEGER NOT NULL)"


def add_cases(conn, *numbers: str, protocol: str = "breast_invasive_res") -> list[int]:
    conn.execute(_CASES)
    conn.execute(_NUMS)
    ids = []
    for number in numbers:
        k = casenum.parse(number)
        assert k is not None, number
        cur = conn.execute("INSERT INTO cases (case_number, protocol_id, protocol_version, answers, created_at, "
                           "updated_at) VALUES (?, ?, '1', '{}', '2026-12-01T08:00:00', '2026-12-01T08:00:00')",
                           (k.text(), protocol))
        ids.append(cur.lastrowid)
        conn.executemany("INSERT INTO case_nums (case_id, year, num) VALUES (?,?,?)",
                         [(cur.lastrowid, k.year, n) for n in k.numbers()])
    conn.commit()
    return ids
