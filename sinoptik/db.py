"""Local SQLite case database.

Schema version 2 (v0.16): besides the full answers JSON (the exact record), every answer is stored as a
separate, indexed row in case_values under a canonical variable (see variables.py), and report texts
are in a full-text index (FTS5) that ignores diacritics. case_values is rebuilt from the JSON in the same
transaction as every save, so the two never disagree.
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from . import variables as V

SCHEMA_VERSION = 3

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

SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS variables (
    name        TEXT PRIMARY KEY,
    label       TEXT NOT NULL,
    label_en    TEXT,
    vtype       TEXT NOT NULL,          -- category | number | text
    unit        TEXT,                   -- lengths always mm
    grp         TEXT,
    n_protocols INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS variable_map (
    protocol_id      TEXT NOT NULL,
    protocol_version TEXT NOT NULL,
    item_id          TEXT NOT NULL,
    variable         TEXT NOT NULL,
    PRIMARY KEY (protocol_id, protocol_version, item_id)
);
CREATE TABLE IF NOT EXISTS case_values (
    case_id     INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    variable    TEXT NOT NULL,
    protocol_id TEXT NOT NULL,
    item_id     TEXT NOT NULL,          -- original question id is always kept beside the variable
    rep         INTEGER NOT NULL DEFAULT 0,
    code        TEXT,                   -- option id / code (pT1c ...)
    text        TEXT,                   -- as printed
    num         REAL,                   -- normalized number (mm for lengths)
    unit        TEXT
);
CREATE INDEX IF NOT EXISTS idx_cv_case ON case_values(case_id);
CREATE INDEX IF NOT EXISTS idx_cv_var_code ON case_values(variable, code);
CREATE INDEX IF NOT EXISTS idx_cv_var_num ON case_values(variable, num);
CREATE VIRTUAL TABLE IF NOT EXISTS report_fts USING fts5(
    case_number, patient_id, protocol, report_text,
    tokenize = 'unicode61 remove_diacritics 2', prefix = '2 3 4'
);
"""

SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS backups (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    at        TEXT NOT NULL,
    file      TEXT NOT NULL,
    size      INTEGER,
    cases     INTEGER,
    ok        INTEGER NOT NULL,
    kind      TEXT,                     -- auto | manual | scheduled | pre-restore | pre-upgrade
    message   TEXT
);
"""
_V3_COLUMNS = (("cases", "created_by", "TEXT"), ("cases", "updated_by", "TEXT"), ("cases", "finalized_by", "TEXT"),
               ("cases", "prepared_by", "TEXT"), ("audit", "user", "TEXT"), ("audit", "reason", "TEXT"))

FIELDS = ("case_number", "patient_id", "pathologist")   # no patient names: cases stay anonymous
WIDE_COLUMNS = 50                                        # variables shown as columns in the case_wide view


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class CaseDB:
    def __init__(self, path: str | Path, protocols: dict | None = None, data_dir: str | Path | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        existed = self.path.exists() and self.path.stat().st_size > 0
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self._drop_patient_names()
        self.protocols = protocols or {}
        self.variables, self.mapping = V.build(self.protocols, V.load_overrides(data_dir)) if self.protocols \
            else ({}, {})
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version < SCHEMA_VERSION and existed and self.count():
            self.backup(f"pre-v{SCHEMA_VERSION}")
        if version < 2:
            self.conn.executescript(SCHEMA_V2)
        if version < 3:
            self.conn.executescript(SCHEMA_V3)
            for table, col, typ in _V3_COLUMNS:
                if col not in {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        from .auth import Users
        self.users = Users(self.conn)
        if version < SCHEMA_VERSION:
            self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            self.conn.commit()
        self._sync_dictionary()
        if version < 2:
            self.reindex_all()

    # ---------------------------------------------------------------- maintenance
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

    def backup(self, tag: str) -> Path:
        """Consistent copy via the SQLite online backup API (never a plain file copy of an open database)."""
        target = self.path.with_name(f"{self.path.stem}_{tag}_{datetime.now():%Y-%m-%d_%H%M%S}.db")
        dst = sqlite3.connect(str(target))
        with dst:
            self.conn.backup(dst)
        dst.close()
        return target

    def _sync_dictionary(self) -> None:
        if not self.variables:
            return
        with self.conn:
            self.conn.execute("DELETE FROM variables")
            self.conn.executemany(
                "INSERT INTO variables (name, label, label_en, vtype, unit, grp, n_protocols) VALUES (?,?,?,?,?,?,?)",
                [(v.name, v.label, v.label_en, v.vtype, v.unit, v.group, len({s.split(':')[0] for s in v.sources}))
                 for v in self.variables.values()])
            self.conn.executemany(
                "INSERT OR REPLACE INTO variable_map (protocol_id, protocol_version, item_id, variable)"
                " VALUES (?,?,?,?)",
                [(pid, self.protocols[pid].version, iid, var) for (pid, iid), var in self.mapping.items()])
        self._create_wide_view()

    def _create_wide_view(self) -> None:
        top = [r[0] for r in self.conn.execute(
            "SELECT name FROM variables WHERE vtype != 'text' ORDER BY n_protocols DESC, name LIMIT ?",
            (WIDE_COLUMNS,))]
        cols = ",\n  ".join(
            f"MAX(CASE WHEN v.variable = '{n}' THEN COALESCE(v.num, v.code, v.text) END) AS \"{n}\"" for n in top)
        with self.conn:
            self.conn.execute("DROP VIEW IF EXISTS case_wide")
            self.conn.execute(
                "CREATE VIEW case_wide AS SELECT c.id AS case_id, c.case_number, c.patient_id, c.protocol_id,"
                f" c.status, c.finalized_at{', ' + cols if cols else ''}"
                " FROM cases c LEFT JOIN case_values v ON v.case_id = c.id GROUP BY c.id")

    def _index_case(self, case_id: int, protocol_id: str, answers: dict, row: dict) -> None:
        self.conn.execute("DELETE FROM case_values WHERE case_id=?", (case_id,))
        self.conn.execute("DELETE FROM report_fts WHERE rowid=?", (case_id,))
        p = self.protocols.get(protocol_id)
        if p is not None:
            self.conn.executemany(
                "INSERT INTO case_values (case_id, variable, protocol_id, item_id, rep, code, text, num, unit)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                [(case_id, r["variable"], protocol_id, r["item_id"], r["rep"], r["code"], r["text"], r["num"],
                  r["unit"]) for r in V.extract(p, answers, self.mapping)])
        self.conn.execute(
            "INSERT INTO report_fts (rowid, case_number, patient_id, protocol, report_text) VALUES (?,?,?,?,?)",
            (case_id, row.get("case_number") or "", row.get("patient_id") or "",
             p.title if p else protocol_id, row.get("report_text") or ""))

    def reindex_all(self) -> int:
        """Rebuild case_values and the text index for every case (after a dictionary change)."""
        n = 0
        with self.conn:
            for r in self.conn.execute("SELECT * FROM cases").fetchall():
                d = dict(r)
                self._index_case(d["id"], d["protocol_id"], json.loads(d["answers"]), d)
                n += 1
        return n

    def export_dictionary(self, path: str | Path) -> None:
        V.export_csv(self.variables, path)

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0]

    def setting(self, key: str, default: str | None = None) -> str | None:
        r = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r[0] if r and r[0] is not None else default

    def set_setting(self, key: str, value: str | None) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value))

    # ---------------------------------------------------------------- cases
    def save(self, case_id: int | None, meta: dict, protocol, answers: dict,
             report_text: str, status: str = "draft", user=None) -> int:
        """user: auth.User of whoever saves; a resident's save marks the case as prepared by them,
        a final save records who signed it."""
        now = _now()
        uname = user.username if user else None
        data = {k: meta.get(k, "") for k in FIELDS}
        blob = json.dumps(answers, ensure_ascii=False)
        with self.conn:
            if case_id is None:
                cur = self.conn.execute(
                    "INSERT INTO cases (case_number, patient_id, pathologist, protocol_id,"
                    " protocol_version, answers, status, report_text, created_at, updated_at, finalized_at,"
                    " created_by, updated_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (*data.values(), protocol.id, protocol.version, blob,
                     status, report_text, now, now, now if status == "final" else None, uname, uname))
                case_id = cur.lastrowid
            else:
                self.conn.execute(
                    "UPDATE cases SET case_number=?, patient_id=?, pathologist=?, protocol_id=?,"
                    " protocol_version=?, answers=?, status=?, report_text=?, updated_at=?, updated_by=?,"
                    " finalized_at=CASE WHEN ?='final' THEN ? ELSE finalized_at END WHERE id=?",
                    (*data.values(), protocol.id, protocol.version, blob,
                     status, report_text, now, uname, status, now, case_id))
            if user is not None and user.role == "resident":
                self.conn.execute("UPDATE cases SET prepared_by=? WHERE id=?", (uname, case_id))
            if status == "final":
                self.conn.execute("UPDATE cases SET finalized_by=? WHERE id=?", (uname, case_id))
            if protocol.id not in self.protocols:
                self.protocols[protocol.id] = protocol
            self._index_case(case_id, protocol.id, answers, {**data, "report_text": report_text})
            self.conn.execute("INSERT INTO audit (case_id, at, action, snapshot, user) VALUES (?,?,?,?,?)",
                              (case_id, now, "finalize" if status == "final" else "save", blob, uname))
        return case_id

    def reopen(self, case_id: int, user=None, reason: str = "") -> None:
        with self.conn:
            self.conn.execute("UPDATE cases SET status='draft', updated_at=? WHERE id=?", (_now(), case_id))
            self.conn.execute("INSERT INTO audit (case_id, at, action, user, reason) VALUES (?,?,?,?,?)",
                              (case_id, _now(), "reopen", user.username if user else None, reason))

    def get(self, case_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["answers"] = json.loads(d["answers"])
        return d

    def delete(self, case_id: int, user=None) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM case_values WHERE case_id=?", (case_id,))
            self.conn.execute("DELETE FROM report_fts WHERE rowid=?", (case_id,))
            self.conn.execute("DELETE FROM cases WHERE id=?", (case_id,))
            self.conn.execute("INSERT INTO audit (case_id, at, action, user) VALUES (?,?,?,?)",
                              (case_id, _now(), "delete", user.username if user else None))

    # ---------------------------------------------------------------- search
    def search(self, text: str = "", limit: int = 500) -> list[dict]:
        """Case number / patient ID (substring) or any word in the report (full text, diacritics ignored,
        word beginnings match: "zeludac" finds "želudac", "adeno" finds "adenokarcinom")."""
        text = text.strip()
        cols = "id, case_number, patient_id, protocol_id, status, updated_at, finalized_by"
        if not text:
            rows = self.conn.execute(f"SELECT {cols} FROM cases ORDER BY updated_at DESC LIMIT ?", (limit,))
            return [dict(r) for r in rows]
        like = f"%{text}%"
        ids = {r[0] for r in self.conn.execute(
            "SELECT id FROM cases WHERE case_number LIKE ? OR patient_id LIKE ?", (like, like))}
        query = _fts_query(text)
        if query:
            try:
                ids |= {r[0] for r in self.conn.execute(
                    "SELECT rowid FROM report_fts WHERE report_fts MATCH ?", (query,))}
            except sqlite3.OperationalError:
                pass
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        rows = self.conn.execute(f"SELECT {cols} FROM cases WHERE id IN ({marks}) ORDER BY updated_at DESC LIMIT ?",
                                 (*ids, limit))
        return [dict(r) for r in rows]

    def search_values(self, conditions: list[dict], match: str = "all", protocol_id: str | None = None,
                      status: str | None = None, date_from: str | None = None, date_to: str | None = None,
                      limit: int = 5000, text: str = "", pathologist: str | None = None) -> list[int]:
        """Cases by variables. Each condition: {"variable": name, "op": one of = != > >= < <= contains
        answered, "value": ...}. Numbers compare on the normalized number (mm), "=" / "!=" on the option
        code or printed text. match = "all" (AND) or "any" (OR)."""
        sets = []
        for c in conditions:
            var, op, val = c["variable"], c.get("op", "="), c.get("value")
            if op == "answered":
                q, args = "SELECT DISTINCT case_id FROM case_values WHERE variable=?", [var]
            elif op in (">", ">=", "<", "<="):
                q, args = f"SELECT DISTINCT case_id FROM case_values WHERE variable=? AND num {op} ?", [var, float(val)]
            elif op == "contains":
                q, args = "SELECT DISTINCT case_id FROM case_values WHERE variable=? AND text LIKE ?", [var, f"%{val}%"]
            elif op == "=":
                q = "SELECT DISTINCT case_id FROM case_values WHERE variable=? AND (code=? OR text=? OR num=?)"
                args = [var, str(val), str(val), _as_float(val)]
            elif op == "!=":
                q = ("SELECT DISTINCT case_id FROM case_values WHERE variable=? AND case_id NOT IN ("
                     "SELECT case_id FROM case_values WHERE variable=? AND (code=? OR text=? OR num=?))")
                args = [var, var, str(val), str(val), _as_float(val)]
            else:
                raise ValueError(f"Unknown operator {op}")
            sets.append({r[0] for r in self.conn.execute(q, args)})
        if sets:
            ids = set.intersection(*sets) if match == "all" else set.union(*sets)
        else:
            ids = {r[0] for r in self.conn.execute("SELECT id FROM cases")}
        if text.strip():
            ids &= {r["id"] for r in self.search(text, limit=100000)}
        if not ids:
            return []
        where, args = [f"id IN ({','.join('?' * len(ids))})"], list(ids)
        for col, val, op in (("protocol_id", protocol_id, "="), ("status", status, "="),
                             ("COALESCE(finalized_by, updated_by, created_by)", pathologist, "="),
                             ("COALESCE(finalized_at, updated_at)", date_from, ">="),
                             ("COALESCE(finalized_at, updated_at)", date_to, "<=")):
            if val:
                where.append(f"{col} {op} ?")
                args.append(val)
        rows = self.conn.execute(f"SELECT id FROM cases WHERE {' AND '.join(where)} ORDER BY updated_at DESC LIMIT ?",
                                 (*args, limit))
        return [r[0] for r in rows]

    def distinct_values(self, variable: str, limit: int = 300) -> list[tuple[str, str, int]]:
        """(code, text, number of cases) seen for a variable – for the value picker of the search screen."""
        rows = self.conn.execute(
            "SELECT COALESCE(code, text), MIN(text), COUNT(DISTINCT case_id) FROM case_values WHERE variable=?"
            " AND num IS NULL GROUP BY COALESCE(code, text) ORDER BY 3 DESC LIMIT ?", (variable, limit))
        return [tuple(r) for r in rows]

    def case_rows(self, case_ids: list[int]) -> list[dict]:
        if not case_ids:
            return []
        rows = self.conn.execute(
            "SELECT id, case_number, patient_id, protocol_id, status, created_at, finalized_at, finalized_by,"
            f" pathologist FROM cases WHERE id IN ({','.join('?' * len(case_ids))})", case_ids)
        by_id = {r["id"]: dict(r) for r in rows}
        return [by_id[i] for i in case_ids if i in by_id]

    def values(self, case_ids: list[int], variables: list[str]) -> dict[int, dict[str, str]]:
        """Result table: {case_id: {variable: value}} – the normalized number (decimal comma) for numeric
        answers, otherwise the text as printed; several answers (multi-select) joined with "; "."""
        if not case_ids or not variables:
            return {}
        out: dict[int, dict[str, str]] = {cid: {} for cid in case_ids}
        q = (f"SELECT case_id, variable, text, num FROM case_values WHERE case_id IN ({','.join('?' * len(case_ids))})"
             f" AND variable IN ({','.join('?' * len(variables))}) ORDER BY case_id, variable, rep")
        for cid, var, text, num in self.conn.execute(q, (*case_ids, *variables)):
            val = f"{num:g}".replace(".", ",") if num is not None else text
            prev = out[cid].get(var)
            out[cid][var] = f"{prev}; {val}" if prev else val
        return out

def _as_float(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _fts_query(text: str) -> str:
    """Every word must appear (as a word beginning); quotes keep FTS syntax characters harmless."""
    words = [w for w in re.split(r"[^\w]+", text) if w]
    return " ".join(f'"{w}"*' for w in words)
