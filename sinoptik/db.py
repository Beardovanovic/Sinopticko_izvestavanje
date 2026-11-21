"""Local SQLite case database."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    case_number   TEXT NOT NULL,
    patient_id    TEXT,
    pathologist   TEXT,
    protocol_id   TEXT NOT NULL,
    protocol_version TEXT NOT NULL,
    answers       TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'draft',   -- draft | final
    report_text   TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    finalized_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_cases_number ON cases(case_number);
CREATE TABLE IF NOT EXISTS audit (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id   INTEGER NOT NULL,
    at        TEXT NOT NULL,
    action    TEXT NOT NULL,
    snapshot  TEXT
);
"""

FIELDS = ("case_number", "patient_id", "pathologist")   # no patient names: cases stay anonymous


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class CaseDB:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self._drop_patient_names()

    def _drop_patient_names(self) -> None:
        """Databases from v0.10 and earlier had a patient-name column: remove it and its data for good."""
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(cases)")}
        if "patient" not in cols:
            return
        self.conn.execute("UPDATE cases SET patient = NULL")
        self.conn.commit()
        try:
            self.conn.execute("ALTER TABLE cases DROP COLUMN patient")
            self.conn.commit()
        except sqlite3.OperationalError:     # SQLite older than 3.35: the emptied column stays
            pass
        self.conn.execute("VACUUM")           # also wipes the old names from free pages of the file

    def save(self, case_id: int | None, meta: dict, protocol, answers: dict,
             report_text: str, status: str = "draft") -> int:
        now = _now()
        data = {k: meta.get(k, "") for k in FIELDS}
        if case_id is None:
            cur = self.conn.execute(
                "INSERT INTO cases (case_number, patient_id, pathologist, protocol_id,"
                " protocol_version, answers, status, report_text, created_at, updated_at, finalized_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (*data.values(), protocol.id, protocol.version, json.dumps(answers, ensure_ascii=False),
                 status, report_text, now, now, now if status == "final" else None))
            case_id = cur.lastrowid
        else:
            self.conn.execute(
                "UPDATE cases SET case_number=?, patient_id=?, pathologist=?, protocol_id=?,"
                " protocol_version=?, answers=?, status=?, report_text=?, updated_at=?,"
                " finalized_at=COALESCE(finalized_at, ?) WHERE id=?",
                (*data.values(), protocol.id, protocol.version, json.dumps(answers, ensure_ascii=False),
                 status, report_text, now, now if status == "final" else None, case_id))
        self.conn.execute("INSERT INTO audit (case_id, at, action, snapshot) VALUES (?,?,?,?)",
                          (case_id, now, "finalize" if status == "final" else "save",
                           json.dumps(answers, ensure_ascii=False)))
        self.conn.commit()
        return case_id

    def reopen(self, case_id: int) -> None:
        self.conn.execute("UPDATE cases SET status='draft', updated_at=? WHERE id=?", (_now(), case_id))
        self.conn.execute("INSERT INTO audit (case_id, at, action) VALUES (?,?,?)",
                          (case_id, _now(), "reopen"))
        self.conn.commit()

    def get(self, case_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["answers"] = json.loads(d["answers"])
        return d

    def search(self, text: str = "", limit: int = 500) -> list[dict]:
        q = f"%{text.strip()}%"
        rows = self.conn.execute(
            "SELECT id, case_number, patient_id, protocol_id, status, updated_at FROM cases"
            " WHERE case_number LIKE ? OR patient_id LIKE ?"
            " ORDER BY updated_at DESC LIMIT ?", (q, q, limit)).fetchall()
        return [dict(r) for r in rows]

    def delete(self, case_id: int) -> None:
        self.conn.execute("DELETE FROM cases WHERE id=?", (case_id,))
        self.conn.execute("INSERT INTO audit (case_id, at, action) VALUES (?,?,?)",
                          (case_id, _now(), "delete"))
        self.conn.commit()
