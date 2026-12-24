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
from datetime import datetime, timezone
from pathlib import Path

from . import audit_store, casenum, numbering, storage
from . import variables as V

SCHEMA_VERSION = 22           # 17: department dictation model (v0.59); 18: grossing photos to cases (v0.63);
                              # 19: antibody usage (v0.64); 20: several photo and slide folders (v0.66);
                              # 21: „Hitno” on every table of orders (hitno.py);
                              # 22: lab_orders.num, the number of a range case an order is for (v0.83)
LOCK_STALE_SECONDS = 180       # a lock without heartbeat for 3 minutes is abandoned (crash, network loss)
RELEASE_BUSY_MS = 3_000        # SL2: letting a case go waits at most this long; then lockretry tries again later


class ConflictError(Exception):
    """Someone else changed or locked the case since it was opened."""


class NumberTaken(ConflictError):
    """F5 (fix group 7): the PH number of the save overlaps a case already in the database – checked by the store
    under the write lock, so a case another PC saved a moment ago counts too. The window asks its usual question
    again (nothing typed is lost); other callers show the message."""


class InTransaction:
    """The connection as the records that belong to a signature see it inside CaseDB.save (code review SO1): every
    call goes to the real connection, but „with conn:” neither commits nor rolls back, so what they write commits or
    fails together with the signature."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False


class SharedConnection:
    """The one stand-in for the database connection that the whole program holds (RCN1, code review of v0.157.0).

    CaseDB.conn is this object, and every store, window, dialog and slide index that is given `db.conn` keeps a
    reference to it. A reconnect (CaseDB.reconnect, after the shared folder was away) swaps the real connection
    INSIDE it, so nobody is left holding a closed connection and saving works again without a restart.

    A transaction that was open on the old connection when it was swapped is lost (closing a connection rolls back
    what it had not committed). Its remaining statements must not go on in a new transaction on the new connection
    and commit a half: the first statement, commit or end of a `with` block after such a swap raises a database
    error (storage.Errors), which the windows show as the usual "Baza trenutno nije dostupna"; after that the
    connection is used as usual. Everything else (execute, row_factory, in_transaction, backup, …) goes to the
    current real connection."""

    _OWN = ("_raw", "_lost", "_settings", "swaps")
    _KEPT = ("row_factory", "text_factory", "isolation_level")      # set again on a new real connection

    def __init__(self, raw):
        object.__setattr__(self, "_raw", raw)
        object.__setattr__(self, "_lost", False)
        object.__setattr__(self, "_settings", {})
        object.__setattr__(self, "swaps", 0)

    @property
    def raw(self):
        """The real connection now (for the few calls that need the driver's own object, e.g. as a backup target)."""
        return self._raw

    def swap(self, new) -> None:
        """Puts a new real connection in place of the old one, which is closed. Holders follow by themselves."""
        old = self._raw
        try:
            was_open = bool(old.in_transaction)
        except storage.Errors:
            was_open = False
        try:
            old.close()
        except storage.Errors:
            pass
        for name, value in self._settings.items():
            setattr(new, name, value)
        object.__setattr__(self, "_raw", new)
        object.__setattr__(self, "_lost", was_open)
        object.__setattr__(self, "swaps", self.swaps + 1)

    def _check(self) -> None:
        if self._lost:
            object.__setattr__(self, "_lost", False)
            raise storage.OperationalErrors[0]("veza sa bazom je ponovo otvorena usred izmene; izmena nije upisana")

    # the calls that write or end a transaction
    def execute(self, *a, **k):
        self._check()
        return self._raw.execute(*a, **k)

    def executemany(self, *a, **k):
        self._check()
        return self._raw.executemany(*a, **k)

    def executescript(self, *a, **k):
        self._check()
        return self._raw.executescript(*a, **k)

    def commit(self):
        self._check()
        return self._raw.commit()

    def rollback(self):
        object.__setattr__(self, "_lost", False)
        return self._raw.rollback()

    def close(self):
        return self._raw.close()

    def __enter__(self):
        return self

    def __exit__(self, etype, value, tb):
        if etype is None and self._lost:       # the block's transaction went with the old connection
            object.__setattr__(self, "_lost", False)
            self._raw.rollback()
            raise storage.OperationalErrors[0]("veza sa bazom je ponovo otvorena usred izmene; izmena nije upisana")
        if etype is not None:
            object.__setattr__(self, "_lost", False)
        return self._raw.__exit__(etype, value, tb)

    def __getattr__(self, name):
        return getattr(self._raw, name)

    def __setattr__(self, name, value):
        if name in self._OWN:
            object.__setattr__(self, name, value)
            return
        if name in self._KEPT:
            self._settings[name] = value
        setattr(self._raw, name, value)

    def __repr__(self) -> str:
        return f"<SharedConnection {self._raw!r} swaps={self.swaps}>"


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
SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS case_locks (
    case_id   INTEGER PRIMARY KEY,
    username  TEXT NOT NULL,
    display   TEXT,
    host      TEXT,
    since     TEXT NOT NULL,
    heartbeat TEXT NOT NULL
);
"""
_V4_COLUMNS = (("cases", "rev", "INTEGER NOT NULL DEFAULT 0"),)
SCHEMA_V5 = """
CREATE TABLE IF NOT EXISTS addenda (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id    INTEGER NOT NULL,
    n          INTEGER NOT NULL,             -- 1, 2, … per case
    kind       TEXT NOT NULL DEFAULT 'addendum',   -- addendum | biomarker
    protocol_id TEXT,                        -- biomarker template (v0.21)
    answers    TEXT,
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    signed_by  TEXT NOT NULL,
    signature  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_addenda_case ON addenda(case_id);
CREATE TABLE IF NOT EXISTS report_versions (     -- signed versions replaced by an amended report
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL,
    version     INTEGER NOT NULL,
    report_text TEXT NOT NULL,
    answers     TEXT NOT NULL,
    protocol_id TEXT,
    signed_by   TEXT,
    signed_at   TEXT,
    replaced_at TEXT NOT NULL,
    replaced_by TEXT,
    reason      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_versions_case ON report_versions(case_id);
CREATE INDEX IF NOT EXISTS idx_cases_patient ON cases(patient_id);
"""
_V5_COLUMNS = (("cases", "version", "INTEGER NOT NULL DEFAULT 1"), ("cases", "amend_reason", "TEXT"))
# v6 (v0.33): the pathologist the case is assigned to – he, whoever entered it and the administrator see it.
# The indexes keep "only my cases" from reading the whole table (see CaseDB._own).
_V6_COLUMNS = (("cases", "assigned_to", "TEXT"),)
SCHEMA_V6 = """
CREATE INDEX IF NOT EXISTS idx_cases_created_by ON cases(created_by);
CREATE INDEX IF NOT EXISTS idx_cases_prepared_by ON cases(prepared_by);
CREATE INDEX IF NOT EXISTS idx_cases_finalized_by ON cases(finalized_by);
CREATE INDEX IF NOT EXISTS idx_cases_assigned_to ON cases(assigned_to);
"""
# v7 (v0.34): the laboratory's register – lab_* tables (see lab.py) and users.lab (see auth.py)
# v8 (v0.38): reagents – klon, proizvođač, lot, rok trajanja and „pri kraju” of an antibody; klon and lot kept
#             with every finished order (columns added in lab.py: V8_COLUMNS)
# v10 (v0.47): „Aparati” – lab_devices – and the stainer of an IHC order and of its antibody lines (lab.py:
#             V10_COLUMNS)
_V3_COLUMNS = (("cases", "created_by", "TEXT"), ("cases", "updated_by", "TEXT"), ("cases", "finalized_by", "TEXT"),
               ("cases", "prepared_by", "TEXT"), ("audit", "user", "TEXT"), ("audit", "reason", "TEXT"))

SCHEMA_V9 = """
CREATE TABLE IF NOT EXISTS case_nums (      -- v0.40: every PH number of a case (a range 110-114/26 has five)
    case_id   INTEGER NOT NULL,
    year      INTEGER NOT NULL,
    num       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_case_nums_num ON case_nums(year, num);
CREATE INDEX IF NOT EXISTS idx_case_nums_case ON case_nums(case_id);
"""
# v12 (v0.49): results of immunohistochemistry per antibody line – ihc_results, ihc_result_log (ihc_store.py)
# v11 (v0.48): ex tempore – the stage of an ex tempore case and the link of the regular case to it (frozen.py)
_V11_COLUMNS = (("cases", "et_stage", "TEXT"), ("cases", "et_case", "INTEGER"))
SCHEMA_V11 = """
CREATE UNIQUE INDEX IF NOT EXISTS idx_cases_et_case ON cases(et_case) WHERE et_case IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_cases_et_stage ON cases(et_stage) WHERE et_stage IS NOT NULL;
"""
# The case list (quick_search, worklists): newest first, only the small columns. A covering index, so the list and
# the counts never read a case's answers and report (several KB each, stored before updated_at in the row). It is
# made at every start when missing (no schema bump), like the indexes above.
SCHEMA_LIST_INDEX = """
CREATE INDEX IF NOT EXISTS idx_cases_list ON cases(updated_at, id, case_number, patient_id, protocol_id, status,
    finalized_by, et_stage, et_case, created_by, prepared_by, assigned_to, created_at);
"""
FIELDS = ("case_number", "patient_id", "pathologist")   # no patient names: cases stay anonymous
WIDE_COLUMNS = 50                                        # variables shown as columns in the case_wide view


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class NewerSchemaError(storage.StorageError):
    """The database was upgraded by a newer program (v0.54: the program then updates itself, see main.py)."""

    def __init__(self, found: int, known: int):
        self.found, self.known = found, known
        super().__init__(f"Baza je napravljena novijom verzijom programa (šema {found}, ovaj program zna do {known})."
                         " Instalirajte najnoviji BRPIS na ovom računaru.")



def _learn_wording(conn, protocols, case_id: int) -> bool:
    """v0.50 learning of wording from a signed text, inside the sign-out transaction (DA2S, fix group 6): in a
    savepoint of its own, so an error in it is rolled back alone and never stops a signature (the suggestions then
    simply do not learn from this case). True when it ran."""
    try:
        conn.execute("SAVEPOINT wording_learn")
    except Exception:  # noqa: BLE001 - never block signing
        return False
    try:
        from . import wording
        wording.learn_case(conn, protocols, case_id)
        conn.execute("RELEASE SAVEPOINT wording_learn")
        return True
    except Exception as e:  # noqa: BLE001 - never block signing
        try:
            conn.execute("ROLLBACK TO SAVEPOINT wording_learn")
            conn.execute("RELEASE SAVEPOINT wording_learn")
        except Exception:  # noqa: BLE001
            pass
        try:
            p = storage.machine_dir() / "sinoptik.log"
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as fh:
                fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  Učenje formulacija preskočeno za slučaj {case_id}: "
                         f"{type(e).__name__}\n")
        except Exception:  # noqa: BLE001 - only a log line
            pass
        return False

class CaseDB:
    def __init__(self, path: str | Path, protocols: dict | None = None, data_dir: str | Path | None = None,
                 key: bytes | None = None, create: bool = True):
        """key: SQLCipher key (32 bytes) for an encrypted database, None for a plain one.
        create=False (C20, v0.153.0; the program's own start with a configured path): a missing or empty file
        raises storage.MissingDatabase instead of silently becoming a new empty database."""
        self.path = Path(path)
        self.key = key
        self.host = storage.hostname()
        if not create and storage.database_missing(self.path):
            raise storage.MissingDatabase(self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        existed = self.path.exists() and self.path.stat().st_size > 0
        if existed:
            storage.sweep_leftovers(self.path.parent)   # C6: readable temporary copies a failed move left
        self.conn = SharedConnection(storage.connect(self.path, key))   # RCN1: every holder follows a reconnect
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.protocols = protocols or {}
        self.variables, self.mapping = V.build(self.protocols, V.load_overrides(data_dir)) if self.protocols \
            else ({}, {})
        state = self._start_state()
        if state["version"] > SCHEMA_VERSION:
            self.conn.close()
            raise NewerSchemaError(state["version"], SCHEMA_VERSION)
        self.started_quick = self._current(state)
        if self.started_quick:          # SU2: this version already ran its scripts on this database
            self._quick_start(state)
            return
        # v0.54: one PC at a time (SU2: also when only the program version is new); a PC waiting in the queue
        # goes on as soon as the one before it has written the mark
        lock = self._upgrade_lock(ready=lambda: self._current(self._start_state()))
        if lock is None:
            self.started_quick = True
            self._quick_start(self._start_state())
            return
        try:
            state = self._start_state()
            if self._current(state):    # the PC before this one in the queue has just done it
                self.started_quick = True
                self._quick_start(state)
                return
            self.conn.executescript(SCHEMA)
            self._drop_patient_names()
            self.upgrade(backup_first=existed)
        finally:
            lock.release()

    # ---------------------------------------------------------------- start-up (SU2, slow network share)
    # The schema scripts and the "add if missing" steps of upgrade() cost 1-18 s on a slow share at every start
    # (stress test of v0.157.0). They are needed once per program version per database: upgrade() ends by writing
    # the mark below, and a start that finds it (and the schema version) does only one read. A new program
    # version, a restored older copy or a database without the mark runs them again, one PC at a time.
    START_MARK_PREFIX = "start_ok:"

    @staticmethod
    def start_mark() -> str:
        """The settings key that says: the scripts of this program version have run on this database."""
        from . import __version__
        return f"{CaseDB.START_MARK_PREFIX}{SCHEMA_VERSION}:{__version__}"

    def _start_state(self) -> dict:
        """One read: the schema version, the mark of this program version, and what _sync_dictionary compares. A
        database without a settings table (new, or very old) has no mark."""
        try:
            r = self.conn.execute(
                "SELECT (SELECT user_version FROM pragma_user_version),"
                " (SELECT value FROM settings WHERE key=?), (SELECT value FROM settings WHERE key='dictionary_sig'),"
                " EXISTS (SELECT 1 FROM sqlite_master WHERE name='case_wide')", (self.start_mark(),)).fetchone()
            return {"version": r[0], "mark": r[1], "sig": r[2], "wide": bool(r[3])}
        except storage.OperationalErrors as e:
            if "no such table" not in str(e).lower():
                raise
            return {"version": self.conn.execute("PRAGMA user_version").fetchone()[0], "mark": None, "sig": None,
                    "wide": False}

    @staticmethod
    def _current(state: dict) -> bool:
        return state["version"] == SCHEMA_VERSION and state["mark"] is not None

    def _quick_start(self, state: dict) -> None:
        """The stores the program uses, without their scripts (they ran when the mark was written)."""
        from .auth import Users
        from .lab import Lab
        self.users = Users(self.conn, ensure=False)
        self.lab = Lab(self.conn)
        self._sync_dictionary(known=(state["sig"], state["wide"]))

    def _upgrade_lock(self, ready=None):
        """Waits in the queue while another PC upgrades the database; then the schema is checked again (usually
        already new, so nothing is done twice). Raises StorageError when the wait is given up. ready (SU2): None
        is returned without the lock as soon as ready() finds the work done by the PC before this one."""
        from . import dblock
        lock = dblock.UpgradeLock(self.path, self.host)
        try:
            if lock.acquire(ready) is None:
                return None
        except dblock.LockTimeout as e:
            self.conn.close()
            raise storage.StorageError(str(e)) from None
        found = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if found > SCHEMA_VERSION:              # the other PC ran a newer program than this one
            lock.release()
            self.conn.close()
            raise NewerSchemaError(found, SCHEMA_VERSION)
        return lock

    def upgrade(self, backup_first: bool = False) -> None:
        """Brings the open database up to SCHEMA_VERSION. Runs at every start and after a backup was restored
        into the open database (a copy made by an older version has the older layout)."""
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version < SCHEMA_VERSION and backup_first and self.count():
            self.backup(f"pre-v{SCHEMA_VERSION}")
            from . import serverdb                   # the newest 3 pre-upgrade copies stay, none younger than 14 days
            serverdb.prune_pre_upgrade(self.path)
        if version < 2:
            self.conn.executescript(SCHEMA_V2)
        if version < 3:
            self.conn.executescript(SCHEMA_V3)
            for table, col, typ in _V3_COLUMNS:
                if col not in {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        if version < 4:
            self.conn.executescript(SCHEMA_V4)
            for table, col, typ in _V4_COLUMNS:
                if col not in {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        if version < 5:
            self.conn.executescript(SCHEMA_V5)
            for table, col, typ in _V5_COLUMNS:
                if col not in {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        if version < 6:
            for table, col, typ in _V6_COLUMNS:
                if col not in {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
            self.conn.executescript(SCHEMA_V6)
        from .auth import Users
        self.users = Users(self.conn)
        if version < 6:
            # existing cases go to whoever signed them; unsigned ones to the pathologist who entered them or,
            # for a resident's draft, to the pathologist who last worked on it
            is_pathologist = ("(SELECT u.username FROM users u WHERE u.username = cases.{} AND"
                              " u.role IN ('admin', 'pathologist'))")
            self.conn.execute(
                f"UPDATE cases SET assigned_to = COALESCE(finalized_by, {is_pathologist.format('created_by')},"
                f" {is_pathologist.format('updated_by')}) WHERE assigned_to IS NULL")
        from .lab import Lab
        self.lab = Lab(self.conn)
        if version < 8:                 # 7: the laboratory's register with the analyses of both laboratories;
            self.lab.create_tables(seed=True)       # 8: its new columns (the analyses are seeded only once)
        elif version < 12:              # v0.47: the devices („Aparati”) and the stainer of an IHC order;
            self.lab.create_tables()    # v0.49: the ticks „na bojenju” of its antibody lines
        self.lab.create_indexes()       # the board's finished column of one day (no schema bump)
        self.conn.executescript(SCHEMA_V9)
        if version < 9:                 # v0.40: the numbers of the existing cases (each one number, unchanged)
            with self.conn:
                for cid, number in self.conn.execute("SELECT id, case_number FROM cases").fetchall():
                    self._set_numbers(cid, number)
        for table, col, typ in _V11_COLUMNS:        # v0.48: ex tempore stage and link
            storage.add_column(self.conn, table, col, typ)   # C3: every start, outside the lock
        self.conn.executescript(SCHEMA_V11)
        self.conn.executescript(SCHEMA_LIST_INDEX)  # after the v3, v6 and v11 columns it covers
        if version < 11:                # old automatic nnnn+1 pairs -> linked pairs where that is unambiguous
            from . import frozen
            with self.conn:
                frozen.mark_stages(self.conn)
                linked, left = frozen.migrate_pairs(self.conn)
                if linked or left:
                    self.conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)",
                                      (frozen.MIGRATION_KEY, f"linked={linked};left={left}"))
        from . import ihc_store                     # v0.49: results of immunohistochemistry per antibody line
        ihc_store.create(self.conn)
        if version < 12:
            with self.conn:
                done = ihc_store.migrate(self.conn)
                if done["drafts"] or done["lines"]:
                    self.conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)",
                                      ("ihc_migration_v12", f"drafts={done['drafts']};lines={done['lines']}"))
        from . import wording                       # v0.50 (schema 13): wording learned from signed reports
        self.conn.executescript(wording.SCHEMA)
        if version < 13 and self.protocols:
            wording.rebuild(self.conn, self.protocols)
        from . import dictation_learn               # v0.51 (schema 14): per-user dictation learning;
        #                                             v0.59 (schema 17): dictation_clips.dept_round_id (in create)
        dictation_learn.create(self.conn)
        migrated = {}
        if version < 16:                             # v0.57 (schema 16): lengths in mm – stored answers x 10, once
            from . import units
            with self.conn:
                migrated = units.migrate(self.conn)
        from . import external                       # Spoljašnji materijal: receipts and senders (no schema bump)
        external.create(self.conn)
        from . import lot_checks                     # L2: verification of new antibody lots (no schema bump)
        lot_checks.create(self.conn)
        from . import photo_store                    # v0.63 (schema 18): active case at grossing, photo decisions
        photo_store.create(self.conn)
        from . import ab_usage                       # antibody usage: slide marks, volumes, stock moves
        ab_usage.create(self.conn)
        from . import ihc_runs                       # 3a: IHC runs and their controls (no schema bump)
        ihc_runs.create(self.conn)
        from . import live, workplace                # v0.52 (schema 15): role of each PC, change counters
        workplace.create(self.conn)
        from . import sources                        # v0.66 (schema 20): several photo and slide folders
        sources.create(self.conn)
        if version < 20:
            with self.conn:
                sources.migrate(self.conn)
        from . import hitno                          # schema 21: „Hitno” on every table of orders that exists
        hitno.add_columns(self.conn)
        from .lab import V22_COLUMNS                 # schema 22: the number of a range case on its lab orders
        for table, col, typ in V22_COLUMNS:
            storage.add_column(self.conn, table, col, typ)   # C3: every start, outside the lock
        from . import communications                 # „Saopšteno”: who was told a result (no schema bump)
        communications.create(self.conn)
        from . import et_agreement                   # 1b: ex tempore versus the final diagnosis (no schema bump)
        et_agreement.create(self.conn)
        from . import reagent_rotation               # L8: tissue processor reagent rotation (no schema bump)
        reagent_rotation.create(self.conn)
        from . import sop                            # „Procedure (SOP)”: versions and read-and-sign (no schema bump)
        sop.create(self.conn)
        from . import cyto_histo                     # cytology versus histology (no schema bump)
        cyto_histo.create(self.conn)
        from . import reminders                      # 2: „Podsetnici” and the antibody panels (no schema bump)
        reminders.create(self.conn)
        from . import raniji_nalazi                  # P12: „Provereno” of a disagreement with earlier results
        raniji_nalazi.create(self.conn)
        from . import supplies                       # L7: stock of every consumable (no schema bump)
        supplies.create(self.conn)
        from . import rfzo                           # RFZO 4a: codes, mapping, „uneto u BIRPIS” (no bump)
        rfzo.create(self.conn)
        from . import spell                          # P16: the department's spell check word list (no schema bump)
        spell.create(self.conn)
        from . import photo_draw                     # P13: drawing on grossing photos (no schema bump)
        photo_draw.create(self.conn)
        from . import chemicals                      # L13: register of hazardous chemicals (no schema bump)
        chemicals.create(self.conn)
        from . import template_versions              # P14: versions of the templates, per case (no schema bump)
        template_versions.create(self.conn)
        from . import eqa                            # L9: external quality assessment register (no schema bump)
        eqa.create(self.conn)
        from . import worklists                      # „Radne liste” and „Na čekanju” (no schema bump)
        worklists.create(self.conn)
        from . import phrases                        # Biblioteka fraza: own and shared phrases (no schema bump)
        phrases.create(self.conn)
        from . import bugreport                      # „Prijavi grešku…”: reports and pictures (no schema bump)
        bugreport.create(self.conn)
        from . import amendments                     # P4: the kind of change of an amended report (no schema bump)
        amendments.create(self.conn)
        from . import temp_log                       # L4: temperature log of the laboratories (no schema bump)
        temp_log.create(self.conn)
        from . import nonconformance                 # L5: Neusaglašenosti, the laboratory's log (no schema bump)
        nonconformance.create(self.conn)
        from . import board                          # „Oglasna tabla”: notices and read receipts (no schema bump)
        board.create(self.conn)
        from . import positivity                     # „Stope pozitivnosti”: the Administrator's settings (no bump)
        positivity.create(self.conn)
        from . import fixation                       # P6: fixation times of breast specimens (no schema bump)
        fixation.create(self.conn)
        from . import archive                        # „Arhiva kalupa i pločica” (no schema bump)
        archive.create(self.conn)
        from . import konzilijum                     # Konzilijum: boards, cases per meeting, conclusions (no bump)
        konzilijum.create(self.conn)
        from . import second_look                    # Drugo mišljenje: requests, rules, passes (no schema bump)
        second_look.create(self.conn)
        from . import research                       # „Izvoz za istraživanje”: the log of exports (no schema bump)
        research.create(self.conn)
        from . import teaching                       # Nastavna zbirka: entries and their pictures (no schema bump)
        teaching.create(self.conn)
        from . import track                          # „Praćenje uzoraka”: scans per station (no schema bump)
        track.create(self.conn)
        live.create(self.conn)                       # last: its triggers need every table above
        from . import fragments, scanner_orders      # C58/C50 (v0.153.0): made here, not on first use, so that
        fragments.ensure(self.conn)                  # the counter and the Skener board find them (after live:
        scanner_orders.ensure(self.conn)             # they use its change counters)
        numbering.ensure(self.conn)                  # fix group 7: numbers given once (unique indexes, no bump)
        if version < SCHEMA_VERSION:
            self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            self.conn.commit()
        self._sync_dictionary()
        if version < 2 or migrated.get("cases"):     # v0.57: the printed values of the search index in mm
            self.reindex_all()
        self.set_setting(self.start_mark(), _now())  # SU2: LAST – every script above ran for this version

    def reconnect(self) -> None:
        """After a network interruption the old file handle can stay broken: open the database again.

        RCN1 (code review of v0.157.0): the new connection is put INSIDE the one SharedConnection that every
        store, window, dialog and slide index holds, so all of them use it from now on; nobody keeps the closed
        one. The new connection is opened first: when the database is still away nothing changes and the error
        goes to the caller. In the windows the only caller is ui.live.reconnect (the program's one way to
        reconnect; while the live refresh runs, its own probe does it off the window's thread)."""
        new = storage.connect(self.path, self.key)
        try:
            new.execute("PRAGMA foreign_keys = ON")
        except storage.Errors:
            new.close()
            raise
        if isinstance(self.conn, SharedConnection):
            self.conn.swap(new)
        else:                                  # a test put a bare connection in: it becomes the stand-in now
            try:
                self.conn.close()
            except storage.Errors:
                pass
            self.conn = SharedConnection(new)
        self.users.conn = self.conn
        self.lab.conn = self.conn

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
        except storage.OperationalErrors:     # SQLite older than 3.35: the emptied column stays
            pass
        self.conn.execute("VACUUM")           # also wipes the old names from free pages of the file

    def backup(self, tag: str) -> Path:
        """Consistent copy via the SQLite online backup API (never a plain file copy of an open database)."""
        target = self.path.with_name(f"{self.path.stem}_{tag}_{datetime.now():%Y-%m-%d_%H%M%S}.db")
        storage.copy_database(self.conn, target, self.key)
        return target

    def _sync_dictionary(self, known: tuple | None = None) -> None:
        """Writes the variable dictionary – only when it differs from what is stored, so that PCs starting
        against a shared database do not all rewrite it. known: (stored signature, view exists), already read
        by the start-up's one read (SU2)."""
        if not self.variables:
            return
        import hashlib
        sig = hashlib.sha256(json.dumps(
            [[v.name, v.label, v.vtype, v.unit, sorted(v.sources)] for v in self.variables.values()]
            + sorted([list(k) + [m] for k, m in self.mapping.items()]), ensure_ascii=False).encode()).hexdigest()
        if known is not None:
            if known[0] == sig and known[1]:
                return
        elif self.setting("dictionary_sig") == sig and self.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name='case_wide'").fetchone():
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
        self.set_setting("dictionary_sig", sig)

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
        for ad in self.conn.execute("SELECT protocol_id, answers FROM addenda WHERE case_id=? AND answers IS NOT NULL",
                                    (case_id,)).fetchall():          # biomarker addenda (v0.21) are searchable too
            bp = self.protocols.get(ad[0])
            if bp is not None:
                self.conn.executemany(
                    "INSERT INTO case_values (case_id, variable, protocol_id, item_id, rep, code, text, num, unit)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    [(case_id, r["variable"], bp.id, r["item_id"], r["rep"], r["code"], r["text"], r["num"], r["unit"])
                     for r in V.extract(bp, json.loads(ad[1]), self.mapping)])
        extra = "\n".join(r[0] for r in self.conn.execute("SELECT text FROM addenda WHERE case_id=?", (case_id,)))
        self.conn.execute(
            "INSERT INTO report_fts (rowid, case_number, patient_id, protocol, report_text) VALUES (?,?,?,?,?)",
            (case_id, row.get("case_number") or "", row.get("patient_id") or "",
             p.title if p else protocol_id, (row.get("report_text") or "") + ("\n" + extra if extra else "")))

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
             report_text: str, status: str = "draft", user=None, expected_rev: int | None = None,
             signing=(), same_number_ok=()) -> int:
        """user: auth.User of whoever saves; a resident's save marks the case as prepared by them,
        a final save records who signed it. meta["assigned_to"] (when given) is the username of the
        pathologist the case is assigned to – together with whoever entered it, he sees the case.
        expected_rev: revision the editor loaded – if someone else saved the case in the meantime, or holds
        its lock, nothing is written and ConflictError is raised (shared database).
        signing: for a final save, the records that belong to the signature (code review SO1), each a callable
        (conn, case_id) run inside the same transaction as the signature: when one raises, nothing is signed.
        same_number_ok: F5 – ids of the cases with exactly the same PH number that the user agreed to keep beside
        this NEW case („Sačuvati ipak kao poseban izveštaj?”). The store checks the number under the write lock
        (check_number) and raises NumberTaken for any other overlap, so two PCs saving the same new number at the
        same moment never both succeed."""
        from .auth import UNASSIGNED, AuthError, gross_change_error, require
        why = gross_change_error(user, protocol, self.get(case_id) if case_id is not None else None, meta, answers,
                                 status)
        if why:                                # v0.43: the laboratory technician writes only the Makroskopski opis
            raise AuthError(why)
        if status == "final":                  # C24: only who may sign signs, whatever the window did
            require(user, "finalize", what="potpisivanje izveštaja")
        from . import order_links               # B1: a case answering an order of a centre has a fixed set of protocols
        why = order_links.protocol_error(self.conn, case_id, meta.get("case_number"), protocol.id)
        if why:
            raise AuthError(why)
        if user is not None and user.can("gross_only") and case_id is None and not meta.get("assigned_to"):
            meta = {**meta, "assigned_to": UNASSIGNED}     # every pathologist sees it until one takes it
        now = _now()
        uname = user.username if user else None
        data = {k: meta.get(k, "") for k in FIELDS}
        blob = json.dumps(answers, ensure_ascii=False)
        with numbering.write_lock(self.conn):     # F5: the write lock first, then the number check, then the write
            self.check_number(case_id, data["case_number"], same_number_ok)
            if case_id is None:
                cur = self.conn.execute(
                    "INSERT INTO cases (case_number, patient_id, pathologist, protocol_id,"
                    " protocol_version, answers, status, report_text, created_at, updated_at, finalized_at,"
                    " created_by, updated_by, rev) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
                    (*data.values(), protocol.id, protocol.version, blob,
                     status, report_text, now, now, now if status == "final" else None, uname, uname))
                case_id = cur.lastrowid
            else:
                cur = self.conn.execute(
                    "UPDATE cases SET case_number=?, patient_id=?, pathologist=?, protocol_id=?,"
                    " protocol_version=?, answers=?, status=?, report_text=?, updated_at=?, updated_by=?,"
                    " finalized_at=CASE WHEN ?='final' THEN ? ELSE finalized_at END, rev=rev+1"
                    " WHERE id=? AND (? IS NULL OR rev=?) AND NOT EXISTS (SELECT 1 FROM case_locks l"
                    "   WHERE l.case_id=cases.id AND NOT (l.username IS ? AND l.host=?) AND l.heartbeat > ?)",
                    (*data.values(), protocol.id, protocol.version, blob, status, report_text, now, uname,
                     status, now, case_id, expected_rev, expected_rev, uname, self.host, self._stale_before()))
                if cur.rowcount == 0:
                    raise ConflictError(self._conflict_reason(case_id, user))
            if user is not None and user.role == "resident":
                self.conn.execute("UPDATE cases SET prepared_by=? WHERE id=?", (uname, case_id))
            if "assigned_to" in meta:
                self.conn.execute("UPDATE cases SET assigned_to=? WHERE id=?", (meta["assigned_to"] or None, case_id))
            if "et_stage" in meta:                 # v0.48: ex tempore stage ('gross' | 'finding' | None)
                self.conn.execute("UPDATE cases SET et_stage=? WHERE id=?", (meta["et_stage"] or None, case_id))
            if status == "final":                  # whoever signs is the pathologist of the case
                self.conn.execute("UPDATE cases SET finalized_by=?, assigned_to=COALESCE(?, assigned_to) WHERE id=?",
                                  (uname, uname, case_id))
            from . import template_versions          # P14: the template version started / signed with
            template_versions.record(self.conn, case_id, protocol, status, now)
            if protocol.id not in self.protocols:
                self.protocols[protocol.id] = protocol
            self._index_case(case_id, protocol.id, answers, {**data, "report_text": report_text})
            self._set_numbers(case_id, data["case_number"])
            order_links.resolve(self.conn, case_id, data["case_number"])     # links waiting for this PH number
            self._share_gross(case_id, protocol, answers, uname, now)     # v0.48: ex tempore + regular case
            if status == "final":                  # v0.50: what the signed text teaches the suggestions
                _learn_wording(self.conn, self.protocols, case_id)
                from . import dictation_learn       # v0.51: the signed text labels the case's dictations
                dictation_learn.on_signed(self.conn, case_id, answers)
                tx = InTransaction(self.conn)
                for record in signing or ():
                    record(tx, case_id)
            self.conn.execute("INSERT INTO audit (case_id, at, action, snapshot, user) VALUES (?,?,?,?,?)",
                              (case_id, now, "finalize" if status == "final" else "save", audit_store.pack(blob),
                               uname))
            from . import ihc_store                 # v0.49: the results per antibody line, with their history
            ihc_store.write(self.conn, case_id, answers.get("_ihc"), user, "report", at=now)
            # the laboratory's orders of this case follow a corrected PH number, patient ID, organ or pathologist
            number, patient, doctor = ((data[k] or "").strip() for k in FIELDS)
            self.lab.case_changed(case_id, case_number=number, patient_id=patient, organ=organ_name(protocol),
                                  pathologist=doctor, pathologist_user=(meta.get("assigned_to") or None) if meta.get("assigned_to") != UNASSIGNED
                                  else None, user=user)
        return case_id

    def check_number(self, case_id: int | None, case_number: str | None, same_number_ok=()) -> None:
        """F5 (fix group 7), run by save() under the write lock: the rules of the window (MainWindow._save) again in
        the store. A number that overlaps another case only partly is refused; a NEW case with exactly the number of
        another case only when the user agreed to it for those cases (same_number_ok). An existing case keeps its
        own number without a check (old data with shared numbers stays saveable); when its number changes, only a
        partial overlap is refused, as in the window. Raises NumberTaken (nothing is written)."""
        k = casenum.parse(case_number or "")
        if k is None or k.last < k.first:
            return                             # not a PH number (the window refuses it; old data stays saveable)
        if case_id is not None:
            r = self.conn.execute("SELECT case_number FROM cases WHERE id=?", (case_id,)).fetchone()
            if r is not None and (r[0] or "").strip() == (case_number or "").strip():
                return
        matches = self.numbered_cases(case_number, exclude=case_id)
        partial = [r["case_number"] for r in matches if not r["exact"]]
        if partial:
            raise NumberTaken(f"Broj {case_number} se preklapa sa postojećim slučajem: {', '.join(partial[:5])}.\n"
                              "Otvorite postojeći slučaj (upišite njegov broj) ili ispravite broj.")
        ok = {int(i) for i in same_number_ok or ()}
        if case_id is None and any(r["id"] not in ok for r in matches if r["exact"]):
            raise NumberTaken(f"Broj slučaja {case_number} je upravo sačuvan na drugom računaru (ili već postoji). "
                              "Ništa nije izgubljeno – proverite broj i sačuvajte ponovo.")

    def _conflict_reason(self, case_id: int, user=None) -> str:
        holder = self.lock_holder(case_id, user)
        if holder:
            return (f"Slučaj trenutno uređuje {holder['display'] or holder['username']} "
                    f"(računar {holder['host']}).")
        row = self.conn.execute("SELECT updated_by, updated_at FROM cases WHERE id=?", (case_id,)).fetchone()
        if row is None:
            return "Slučaj je u međuvremenu obrisan."
        return (f"Slučaj je u međuvremenu izmenio {row['updated_by'] or 'drugi korisnik'} "
                f"({row['updated_at'][11:16]}). Vaše izmene nisu sačuvane preko tuđih.")

    def rev(self, case_id: int) -> int | None:
        r = self.conn.execute("SELECT rev FROM cases WHERE id=?", (case_id,)).fetchone()
        return r[0] if r else None

    def _may_change_signed(self, case_id: int, user) -> None:
        """C24: „Izmeni izveštaj” of a signed report – the Administrator always, the pathologist who signed it for
        auth.REOPEN_DAYS days (auth.may_reopen) – checked by the store, not only by the window. A case that was
        never signed has nothing signed to protect."""
        if user is None:
            return
        from .auth import AuthError, REOPEN_DAYS, may_reopen
        r = self.conn.execute("SELECT finalized_by, finalized_at FROM cases WHERE id=?", (case_id,)).fetchone()
        if r is not None and r["finalized_at"] and not may_reopen(user, r["finalized_by"], r["finalized_at"]):
            raise AuthError(f"Potpisan izveštaj menja patolog koji ga je potpisao, najkasnije {REOPEN_DAYS} dana "
                            "posle potpisa, ili administrator.")

    def reopen(self, case_id: int, user=None, reason: str = "") -> None:
        self._may_change_signed(case_id, user)
        from . import order_links               # B2: the released report stays visible to the centres
        order_links.ensure(self.conn)
        with self.conn:
            order_links.keep_released(self.conn, case_id, user, reason)
            self.conn.execute("UPDATE cases SET status='draft', updated_at=?, rev=rev+1 WHERE id=?", (_now(), case_id))
            self.conn.execute("INSERT INTO audit (case_id, at, action, user, reason) VALUES (?,?,?,?,?)",
                              (case_id, _now(), "reopen", user.username if user else None, reason))

    def same_case_number(self, case_number: str, exclude: int | None = None) -> list[dict]:
        rows = self.conn.execute("SELECT id, protocol_id, status, created_by, prepared_by, finalized_by, assigned_to"
                                 " FROM cases WHERE case_number=? AND id IS NOT ?", (case_number.strip(), exclude))
        return [dict(r) for r in rows]

    # ---------------------------------------------------------------- numbers and ranges (v0.40)
    def _set_numbers(self, case_id: int, case_number: str | None) -> None:
        """case_nums of a case: every number of its PH number (none when it is not a case number)."""
        self.conn.execute("DELETE FROM case_nums WHERE case_id=?", (case_id,))
        k = casenum.parse(case_number or "", saved=True)    # a number saved before the C-only rule keeps its numbers
        if k is None or k.last < k.first or k.last - k.first + 1 > casenum.MAX_RANGE:
            return
        self.conn.executemany("INSERT INTO case_nums (case_id, year, num) VALUES (?,?,?)",
                              [(case_id, k.year, n) for n in k.numbers()])

    def numbered_cases(self, case_number: str, exclude: int | None = None, user=None) -> list[dict]:
        """Cases that share at least one number with `case_number` (a number finds the range that holds it),
        each with "exact": True when the case has exactly the same numbers. user: only the cases he may see."""
        k = casenum.parse(case_number or "")
        if k is None or k.last < k.first:
            return []
        own, own_args = self._own(user, "c.")
        rows = self.conn.execute(
            "SELECT c.id, c.case_number, c.patient_id, c.protocol_id, c.status, c.created_by, c.prepared_by,"
            " c.finalized_by, c.assigned_to, c.updated_at,"
            " (SELECT MIN(num) FROM case_nums x WHERE x.case_id=c.id) AS lo,"
            " (SELECT MAX(num) FROM case_nums x WHERE x.case_id=c.id) AS hi"
            " FROM cases c WHERE c.id IN (SELECT case_id FROM case_nums WHERE year=? AND num BETWEEN ? AND ?)"
            " AND c.id IS NOT ?" + (f" AND {own}" if own else "") + " ORDER BY c.id",
            (k.year, k.first, k.last, exclude, *own_args))
        out = []
        for r in rows:
            d = dict(r)
            d["exact"] = (d.pop("lo"), d.pop("hi")) == (k.first, k.last)
            out.append(d)
        return out

    def _number_ids(self, text: str) -> set[int]:
        """Ids of the cases holding any number of `text` when it is a PH number or range."""
        k = casenum.parse(text)
        if k is None or k.last < k.first or k.last - k.first + 1 > casenum.MAX_RANGE:
            return set()
        return {r[0] for r in self.conn.execute(
            "SELECT case_id FROM case_nums WHERE year=? AND num BETWEEN ? AND ?", (k.year, k.first, k.last))}

    # ---------------------------------------------------------------- ex tempore link (v0.48)
    def et_linked(self, et_case_id: int) -> dict | None:
        """The regular case linked to the ex tempore case (id, case_number, status, owners), or None."""
        r = self.conn.execute("SELECT id, case_number, status, created_by, prepared_by, finalized_by, assigned_to"
                              " FROM cases WHERE et_case=?", (et_case_id,)).fetchone()
        return dict(r) if r else None

    def et_source(self, case_id: int) -> dict | None:
        """The ex tempore case the regular case is linked to (id, case_number, status, owners), or None."""
        r = self.conn.execute("SELECT e.id, e.case_number, e.status, e.created_by, e.prepared_by, e.finalized_by,"
                              " e.assigned_to FROM cases c JOIN cases e ON e.id = c.et_case WHERE c.id=?",
                              (case_id,)).fetchone()
        return dict(r) if r else None

    def et_link(self, case_id: int | None) -> tuple[str | None, dict | None]:
        """('frozen', linked regular case) for an ex tempore case that has one, ('main', ex tempore case) for the
        linked regular case, (None, None) otherwise."""
        if case_id is None:
            return None, None
        src = self.et_source(case_id)
        if src:
            return "main", src
        lk = self.et_linked(case_id)
        return ("frozen", lk) if lk else (None, None)

    def set_et_stage(self, case_id: int, stage: str | None, user=None) -> None:
        """Moves an ex tempore case to its stage (the macroscopy „Završeno” -> 'finding')."""
        with self.conn:
            # code review L4 (coordinator's decision 8): the stage is no change of the case's content, so the
            # revision stays and a pathologist typing in the case is not refused at the next save
            self.conn.execute("UPDATE cases SET et_stage=?, updated_at=? WHERE id=?", (stage, _now(), case_id))
            self.conn.execute("INSERT INTO audit (case_id, at, action, user) VALUES (?,?,?,?)",
                              (case_id, _now(), f"et_stage:{stage}", user.username if user else None))

    def _share_gross(self, case_id: int, protocol, answers: dict, uname: str | None, now: str) -> None:
        """The Makroskopski opis of an ex tempore case and its linked regular case is one shared text (Bojan,
        27 Nov 2026): a save of either writes the same gross answers into the other, in the same transaction, with a
        history entry there. The signed ex tempore report text stays as it was signed (its window shows the current
        text). While the regular case is signed, the shared text is not changed from the ex tempore case."""
        from . import gross
        from .auth import AuthError
        r = self.conn.execute(
            "SELECT o.id, o.protocol_id, o.answers, o.status, o.case_number, o.patient_id, o.pathologist,"
            " o.report_text, (o.id = c.et_case) AS is_et FROM cases c JOIN cases o"
            " ON o.id = c.et_case OR o.et_case = c.id WHERE c.id=?", (case_id,)).fetchone()
        if r is None:
            return
        other_p = self.protocols.get(r["protocol_id"])
        if other_p is None or not gross.applies(other_p):
            return
        before = json.loads(r["answers"] or "{}")
        section = {it.id for sec in other_p.sections if sec.id == gross.SECTION_ID for it in sec.items}
        after = {k: v for k, v in before.items() if k not in section}
        # a range starting at N+1 shares only its first number's box with the ex tempore case (a single number)
        after.update({k: v for k, v in gross.kept(answers, other_p).items() if k != gross.PARTS_KEY})
        if after == before:
            return
        if r["status"] == "final" and not r["is_et"]:
            raise AuthError(f"Makroskopski opis je zajednički sa potpisanim slučajem {r['case_number']}; menja se "
                            "kroz „Izmeni izveštaj” tog slučaja.")
        blob = json.dumps(after, ensure_ascii=False)
        self.conn.execute("UPDATE cases SET answers=?, updated_at=?, updated_by=?, rev=rev+1 WHERE id=?",
                          (blob, now, uname, r["id"]))
        self._index_case(r["id"], r["protocol_id"], after, dict(r))
        self.conn.execute("INSERT INTO audit (case_id, at, action, snapshot, user, reason) VALUES (?,?,?,?,?,?)",
                          (r["id"], now, "gross_shared", audit_store.pack(blob), uname,
                           f"makroskopski opis iz slučaja {case_id}"))

    def create_linked_case(self, et_case_id: int, number: str, protocol, user=None) -> int:
        """„Dodeli broj za redovnu obradu…”: a new regular draft case with `number` (nnnn+1/yy of the ex tempore,
        frozen.check_second_number) for the material of the ex tempore case, linked to it; the whole Makroskopski
        opis is copied and from then on shared by both cases (_share_gross). Raises ValueError when the number may not be given (frozen.check_second_number)."""
        from . import frozen
        et = self.get(et_case_id)
        number, why = frozen.check_second_number(self, et, number)
        if number is None:
            raise ValueError(why)
        answers = frozen.gross_answers(protocol, et["answers"])
        meta = {"case_number": number, "patient_id": et.get("patient_id") or "", "pathologist": et.get("pathologist")
                or "", "assigned_to": et.get("assigned_to")}
        rest = {k: v for k, v in et.items() if k != "answers"}
        text = frozen.with_line(frozen.report_line(et["case_number"]), protocol.render_text(answers, {**rest,
                                **meta, "status": "draft"}))
        try:                                   # F5: the store refuses the number if another PC just took it
            cid = self.save(None, meta, protocol, answers, text, "draft", user=user)
        except NumberTaken as e:
            raise ValueError(str(e)) from None
        with self.conn:
            self.conn.execute("UPDATE cases SET et_case=? WHERE id=?", (et_case_id, cid))
            self.conn.execute("INSERT INTO audit (case_id, at, action, user, reason) VALUES (?,?,?,?,?)",
                              (cid, _now(), "et_link", user.username if user else None,
                               f"ex tempore {et['case_number']}"))
        return cid

    # ---------------------------------------------------------------- own cases (v0.33)
    @staticmethod
    def _own(user, prefix: str = "", scan: bool = False) -> tuple[str, list]:
        """SQL condition (and its arguments) that keeps only the cases the user may see; empty for the
        administrator and when there are no users (see auth.sees_case). prefix: table alias with the dot
        ("c.") when the cases table is joined.
        scan=True (the case list and its counts): the columns are written +c.col, so that SQLite does not pick the
        four owner indexes (which then read every own case whole) but walks idx_cases_list, which holds every
        column the list needs. The rows are the same either way."""
        from .auth import OWNER_COLUMNS
        from .auth import UNASSIGNED
        if user is None or user.can("see_all"):
            return "", []
        plus = "+" if scan else ""
        cond = [f"{plus}{prefix}{c}=?" for c in OWNER_COLUMNS]
        args = [user.username] * len(OWNER_COLUMNS)
        if user.can("see_unassigned"):            # v0.43: a technician's case without a pathologist
            cond.append(f"{plus}{prefix}assigned_to=?")
            args.append(UNASSIGNED)
        return "(" + " OR ".join(cond) + ")", args

    # ---------------------------------------------------------------- addenda and amended reports (v0.20)
    def add_addendum(self, case_id: int, text: str, user, signature: str, kind: str = "addendum",
                     protocol_id: str | None = None, answers: dict | None = None) -> int:
        """A signed addendum to a finalized report; the signed report itself is never changed."""
        text = text.strip()
        if not text:
            raise ValueError("Dodatak je prazan.")
        from .auth import require
        require(user, "finalize", what="potpisivanje dodatka")       # C24: the store checks it too
        with numbering.write_lock(self.conn):     # F4: the number is read under the write lock (two PCs: 1 and 2)
            row = self.conn.execute("SELECT status FROM cases WHERE id=?", (case_id,)).fetchone()
            if row is None or row[0] != "final":
                raise ConflictError("Dodatak se dodaje samo finalizovanom izveštaju.")
            n = self.conn.execute("SELECT COALESCE(MAX(n), 0) + 1 FROM addenda WHERE case_id=?", (case_id,)).fetchone()[0]
            cur = self.conn.execute(
                "INSERT INTO addenda (case_id, n, kind, protocol_id, answers, text, created_at, signed_by, signature)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (case_id, n, kind, protocol_id, json.dumps(answers, ensure_ascii=False) if answers else None, text,
                 _now(), user.username if user else "", signature))
            self.conn.execute("UPDATE cases SET rev=rev+1 WHERE id=?", (case_id,))
            self.conn.execute("INSERT INTO audit (case_id, at, action, snapshot, user) VALUES (?,?,?,?,?)",
                              (case_id, _now(), f"addendum {n}", audit_store.pack(text),
                               user.username if user else None))
            from . import ihc_store                 # v0.49: results of immunohistochemistry the addendum gives
            ihc_store.write(self.conn, case_id, (answers or {}).get("_ihc"), user, "addendum")
            c = self.conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
            self._index_case(case_id, c["protocol_id"], json.loads(c["answers"]), dict(c))
        return cur.lastrowid

    def addenda(self, case_id: int) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM addenda WHERE case_id=? ORDER BY n", (case_id,))
        out = []
        for r in rows:
            d = dict(r)
            d["answers"] = json.loads(d["answers"]) if d["answers"] else None
            out.append(d)
        return out

    def amend(self, case_id: int, user, reason: str) -> int:
        """Starts an amended report: the signed version is archived unchanged, the case becomes an editable
        draft of the next version. Returns the new version number."""
        reason = reason.strip()
        if not reason:
            raise ValueError("Razlog izmene je obavezan.")
        self._may_change_signed(case_id, user)                       # C24: the store checks it too
        uname = user.username if user else None
        with numbering.write_lock(self.conn):     # fix group 7: two PCs at once – the second sees the draft
            c = self.conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
            if c is None or c["status"] != "final":
                raise ConflictError("Menja se samo finalizovan izveštaj.")
            self.conn.execute(
                "INSERT INTO report_versions (case_id, version, report_text, answers, protocol_id, signed_by, signed_at,"
                " replaced_at, replaced_by, reason) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (case_id, c["version"], c["report_text"], c["answers"], c["protocol_id"], c["finalized_by"],
                 c["finalized_at"], _now(), uname, reason))
            self.conn.execute("UPDATE cases SET status='draft', version=version+1, amend_reason=?, updated_at=?,"
                              " rev=rev+1 WHERE id=?", (reason, _now(), case_id))
            self.conn.execute("INSERT INTO audit (case_id, at, action, user, reason) VALUES (?,?,?,?,?)",
                              (case_id, _now(), "amend", uname, reason))
        return c["version"] + 1

    def versions(self, case_id: int) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM report_versions WHERE case_id=? ORDER BY version", (case_id,))]

    def full_report(self, case_id: int) -> str:
        """Report as released: the signed report text followed by its signed addenda."""
        c = self.conn.execute("SELECT report_text FROM cases WHERE id=?", (case_id,)).fetchone()
        return compose_report(c[0] if c else "", self.addenda(case_id))

    def patient_cases(self, patient_id: str, exclude: int | None = None, user=None) -> list[dict]:
        """Other cases of the same patient, newest first (biopsy before resection, earlier tumours).
        With a user: his own cases (own = 1) and the SIGNED reports of colleagues for that patient (own = 0),
        which are only read – the window does not open them. The administrator sees all as his own."""
        if not (patient_id or "").strip():
            return []
        own, own_args = self._own(user)
        mine = f"CASE WHEN {own} THEN 1 ELSE 0 END" if own else "1"
        seen = f" AND ({own} OR status='final')" if own else ""
        rows = self.conn.execute(
            "SELECT id, case_number, protocol_id, status, created_at, finalized_at, finalized_by, pathologist,"
            " report_text, (SELECT COUNT(*) FROM addenda a WHERE a.case_id = cases.id) AS n_addenda,"
            " et_stage, et_case, (SELECT e.case_number FROM cases e WHERE e.id = cases.et_case) AS et_number,"
            f" {mine} AS own FROM cases WHERE patient_id=? AND id IS NOT ?{seen}"
            " ORDER BY COALESCE(finalized_at, created_at) DESC",
            (*own_args, patient_id.strip(), exclude, *own_args))
        return [dict(r) for r in rows]

    # ---------------------------------------------------------------- case locks (shared database)
    @staticmethod
    def _utc() -> str:
        return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")

    @staticmethod
    def _stale_before() -> str:
        from datetime import timedelta
        return (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=LOCK_STALE_SECONDS)).isoformat(timespec="seconds")

    def acquire_lock(self, case_id: int, user, force: bool = False) -> dict | None:
        """Takes the edit lock. Returns None when this PC/user holds it now, otherwise the holder
        (username, display, host, since). force=True takes it over (administrator)."""
        now = self._utc()
        uname = user.username if user else ""
        if force:                              # C24: taking over a colleague's case is the Administrator's
            from .auth import require
            require(user, "manage", what="preuzimanje uređivanja slučaja")
        from . import lockretry               # SL2: a release still waiting in the background is void from now
        running = lockretry.cancel(self.path, case_id, uname, self.host)

        def take():
            self.conn.execute(
                "INSERT INTO case_locks (case_id, username, display, host, since, heartbeat) VALUES (?,?,?,?,?,?)"
                " ON CONFLICT(case_id) DO UPDATE SET username=excluded.username, display=excluded.display,"
                " host=excluded.host, heartbeat=excluded.heartbeat, since=CASE WHEN case_locks.username="
                "excluded.username AND case_locks.host=excluded.host THEN case_locks.since ELSE excluded.since END"
                " WHERE case_locks.heartbeat <= ? OR (case_locks.username=excluded.username AND"
                " case_locks.host=excluded.host) OR ?",
                (case_id, uname, user.display if user else "", self.host, now, now, self._stale_before(),
                 1 if force else 0))
        with self.conn:
            take()
            if force:
                self.conn.execute("INSERT INTO audit (case_id, at, action, user) VALUES (?,?,?,?)",
                                  (case_id, _now(), "lock-takeover", uname))
        if running:                           # it may have deleted the lock just written: write it again after it
            lockretry.settle(self.path, case_id, uname, self.host)
            with self.conn:
                take()
        r = self.conn.execute("SELECT * FROM case_locks WHERE case_id=?", (case_id,)).fetchone()
        if r and r["username"] == uname and r["host"] == self.host:
            return None
        return dict(r) if r else None

    def heartbeat(self, case_id: int, user) -> bool:
        """Keeps the lock alive; False when it was taken over by someone else."""
        with self.conn:
            cur = self.conn.execute("UPDATE case_locks SET heartbeat=? WHERE case_id=? AND username=? AND host=?",
                                    (self._utc(), case_id, user.username if user else "", self.host))
        return cur.rowcount == 1

    def release_lock(self, case_id: int | None, user) -> bool:
        """Lets the case go. SL2 (slow share): the release waits at most RELEASE_BUSY_MS; when it fails it is
        tried again in the background (lockretry) instead of leaving the case locked for LOCK_STALE_SECONDS, and
        the caller is not held up. True when the lock is gone now, False when the retry has it."""
        if case_id is None:
            return True
        uname = user.username if user else ""
        try:
            self.conn.execute(f"PRAGMA busy_timeout = {RELEASE_BUSY_MS}")
            try:
                with self.conn:
                    self.conn.execute("DELETE FROM case_locks WHERE case_id=? AND username=? AND host=?",
                                      (case_id, uname, self.host))
            finally:
                try:
                    self.conn.execute(f"PRAGMA busy_timeout = {storage.BUSY_MS}")
                except storage.Errors:
                    pass
        except storage.Errors:
            from . import lockretry
            lockretry.schedule(self.path, self.key, case_id, uname, self.host, self._utc())
            return False
        return True

    def lock_holder(self, case_id: int, user=None) -> dict | None:
        """Fresh lock held by another user or PC (not `user` on this PC), else None."""
        r = self.conn.execute("SELECT * FROM case_locks WHERE case_id=? AND heartbeat > ?",
                              (case_id, self._stale_before())).fetchone()
        if r is None or (user is not None and r["username"] == user.username and r["host"] == self.host):
            return None
        return dict(r)

    def locks(self) -> dict[int, dict]:
        return {r["case_id"]: dict(r) for r in self.conn.execute(
            "SELECT * FROM case_locks WHERE heartbeat > ?", (self._stale_before(),))}

    def get(self, case_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["answers"] = json.loads(d["answers"])
        return d

    def _may_delete(self, case_id: int, user) -> None:
        """C24: who may delete, checked by the store – a case that was never signed: the Administrator, or a
        pathologist who sees it (his own); a signed or amended one: the Administrator only."""
        if user is None:
            return
        from .auth import AuthError, require, sees_case
        r = self.conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if r is None:
            return
        if r["status"] == "final" or (r["version"] or 1) > 1:      # as MainWindow.can("delete")
            require(user, "delete_final", what="brisanje potpisanog slučaja")
        else:
            require(user, "delete", what="brisanje slučaja")
        if not sees_case(user, r):
            raise AuthError("Slučaj drugog korisnika briše administrator.")

    def delete(self, case_id: int, user=None) -> None:
        if self.lock_holder(case_id, user):
            raise ConflictError(self._conflict_reason(case_id, user))
        self._may_delete(case_id, user)
        from . import order_links
        order_links.ensure(self.conn)
        with self.conn:
            order_links.case_deleted(self.conn, case_id)     # B2: its orders wait for a case with the number again
            self.conn.execute("DELETE FROM case_locks WHERE case_id=?", (case_id,))
            self.conn.execute("DELETE FROM addenda WHERE case_id=?", (case_id,))
            self.conn.execute("DELETE FROM report_versions WHERE case_id=?", (case_id,))
            self.conn.execute("DELETE FROM case_values WHERE case_id=?", (case_id,))
            self.conn.execute("DELETE FROM report_fts WHERE rowid=?", (case_id,))
            self.conn.execute("DELETE FROM case_nums WHERE case_id=?", (case_id,))
            self.conn.execute("UPDATE cases SET et_case=NULL WHERE et_case=?", (case_id,))   # v0.48
            self.conn.execute("DELETE FROM wording_docs WHERE case_id=?", (case_id,))     # v0.50
            self.conn.execute("DELETE FROM wording_log WHERE case_id=?", (case_id,))
            self.lab.case_deleted(case_id, user)        # orders the laboratory has not taken are cancelled
            self.conn.execute("DELETE FROM cases WHERE id=?", (case_id,))
            self.conn.execute("INSERT INTO audit (case_id, at, action, user) VALUES (?,?,?,?)",
                              (case_id, _now(), "delete", user.username if user else None))

    # ---------------------------------------------------------------- search
    def search(self, text: str = "", limit: int = 500) -> list[dict]:
        """Case number / patient ID (substring) or any word in the report (full text, diacritics ignored,
        word beginnings match: "zeludac" finds "želudac", "adeno" finds "adenokarcinom").
        v0.48: the number of an ex tempore case also finds its linked regular case; rows carry et_stage,
        et_case and et_number (see quick_search)."""
        text = text.strip()
        cols = ("c.id, c.case_number, c.patient_id, c.protocol_id, c.status, c.updated_at, c.finalized_by,"
                " c.et_stage, c.et_case, e.case_number AS et_number")
        base = "FROM cases c LEFT JOIN cases e ON e.id = c.et_case"
        if not text:
            rows = self.conn.execute(f"SELECT {cols} {base} ORDER BY c.updated_at DESC LIMIT ?", (limit,))
            return [dict(r) for r in rows]
        like = f"%{text}%"
        numbered = {r[0] for r in self.conn.execute("SELECT id FROM cases WHERE case_number LIKE ?", (like,))}
        numbered |= self._number_ids(text)            # v0.40: 112/26 finds 110-114/26
        ids = set(numbered)
        if numbered:                                  # v0.48: ... and the ex tempore number its linked case
            marks, arg = id_list(numbered)
            ids |= {r[0] for r in self.conn.execute(f"SELECT id FROM cases WHERE et_case IN {marks}", (arg,))}
            ids |= {r[0] for r in self.conn.execute(      # ... and the regular number its ex tempore case
                f"SELECT et_case FROM cases WHERE et_case IS NOT NULL AND id IN {marks}", (arg,))}
        ids |= {r[0] for r in self.conn.execute("SELECT id FROM cases WHERE patient_id LIKE ?", (like,))}
        query = _fts_query(text)
        if query:
            try:
                ids |= {r[0] for r in self.conn.execute(
                    "SELECT rowid FROM report_fts WHERE report_fts MATCH ?", (query,))}
            except storage.OperationalErrors:
                pass
        if not ids:
            return []
        marks, arg = id_list(ids)
        rows = self.conn.execute(f"SELECT {cols} {base} WHERE c.id IN {marks} ORDER BY c.updated_at DESC LIMIT ?",
                                 (arg, limit))
        return [dict(r) for r in rows]

    def quick_search(self, text: str = "", limit: int = 500, user=None) -> list[dict]:
        """Case list on the left (v0.32): only PH protocol number, hospital patient ID or organ.
        Organ matches the protocol's organ (title before "–") or organ system, without diacritics
        ("zeludac" finds "Želudac – karcinom"). The report text is not searched here (that is the
        administrator's Pretraga).
        user (v0.33): the list holds only the cases that user may see – own cases for a pathologist
        or resident, all for the administrator (and when no user is given).
        v0.48: every row also has et_stage, et_case and et_number (the ex tempore case's number of a linked
        regular case, else None). Either number of a linked pair finds both cases (Bojan, 27 Nov 2026): the case
        that owns the number first, the other with et_hit True (the user filter holds for it too)."""
        text = text.strip()
        cols = ("c.id, c.case_number, c.patient_id, c.protocol_id, c.status, c.updated_at, c.finalized_by,"
                " c.et_stage, c.et_case, e.case_number AS et_number")
        base = "FROM cases c LEFT JOIN cases e ON e.id = c.et_case"
        own, own_args = self._own(user, "c.", scan=True)
        if not text:
            rows = self.conn.execute(f"SELECT {cols} {base}{' WHERE ' + own if own else ''}"
                                     " ORDER BY c.updated_at DESC, c.id DESC LIMIT ?", (*own_args, limit))
            return [{**dict(r), "et_hit": False} for r in rows]
        likes = {f"%{text}%"}
        if re.fullmatch(r"\d+\s*[-_]\s*\d+", text):          # 1234-26 is the same case as 1234/26
            likes.add("%" + re.sub(r"\s*[-_]\s*", "/", text) + "%")
        likes = sorted(likes)
        nums = sorted(self._number_ids(text))        # v0.40: any number of a range finds it

        def number(t: str) -> tuple[str, list]:      # the number condition on the case aliased t
            sql = " OR ".join([f"{t}.case_number LIKE ?"] * len(likes))
            if nums:
                sql += f" OR {t}.id IN ({','.join('?' * len(nums))})"
            return sql, [*likes, *nums]
        where, args = number("c")
        where += " OR " + " OR ".join(["c.patient_id LIKE ?"] * len(likes))
        args += likes
        organs = organ_protocols(self.protocols, text)
        if organs:
            where += f" OR c.protocol_id IN ({','.join('?' * len(organs))})"
            args += organs
        via, via_args = number("e")                  # v0.48: the ex tempore number finds the linked case
        back, back_args = number("l")                # ... and the regular number its ex tempore case
        base += " LEFT JOIN cases l ON l.et_case = c.id"
        cond = f"(({where}) OR (c.et_case IS NOT NULL AND ({via})) OR (l.id IS NOT NULL AND ({back})))"
        cond_args = [*args, *via_args, *back_args]
        if own:
            cond, cond_args = f"{cond} AND {own}", cond_args + own_args
        rows = self.conn.execute(f"SELECT {cols}, CASE WHEN {where} THEN 0 ELSE 1 END AS et_hit {base}"
                                 f" WHERE {cond} ORDER BY et_hit, c.updated_at DESC, c.id DESC LIMIT ?",
                                 (*args, *cond_args, limit))
        return [{**dict(r), "et_hit": bool(r["et_hit"])} for r in rows]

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
        marks, arg = id_list(ids)
        where, args = [f"id IN {marks}"], [arg]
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
            "SELECT c.id, c.case_number, c.patient_id, c.protocol_id, c.status, c.created_at, c.finalized_at,"
            " c.finalized_by, c.pathologist, c.et_stage, c.et_case, e.case_number AS et_number"
            " FROM cases c LEFT JOIN cases e ON e.id = c.et_case"
            f" WHERE c.id IN {id_list(case_ids)[0]}", (id_list(case_ids)[1],))
        by_id = {r["id"]: dict(r) for r in rows}
        return [by_id[i] for i in case_ids if i in by_id]

    def values(self, case_ids: list[int], variables: list[str]) -> dict[int, dict[str, str]]:
        """Result table: {case_id: {variable: value}} – the normalized number (decimal comma) for numeric
        answers, otherwise the text as printed; several answers (multi-select) joined with "; "."""
        if not case_ids or not variables:
            return {}
        out: dict[int, dict[str, str]] = {cid: {} for cid in case_ids}
        marks, arg = id_list(case_ids)
        q = (f"SELECT case_id, variable, text, num FROM case_values WHERE case_id IN {marks}"
             f" AND variable IN ({','.join('?' * len(variables))}) ORDER BY case_id, variable, rep")
        for cid, var, text, num in self.conn.execute(q, (arg, *variables)):
            val = f"{num:g}".replace(".", ",") if num is not None else text
            prev = out[cid].get(var)
            out[cid][var] = f"{prev}; {val}" if prev else val
        return out

def compose_report(report_text: str, addenda: list[dict]) -> str:
    """Signed report + signed addenda, each with its own header and signature."""
    parts = [(report_text or "").rstrip()]
    for a in addenda:
        at = a.get("created_at") or ""
        when = f"{at[8:10]}.{at[5:7]}.{at[:4]}. {at[11:16]}" if len(at) >= 16 else at
        title = "DODATAK – BIOMARKERI" if a.get("kind") == "biomarker" else "DODATAK"
        parts.append(f"{title} {a['n']} ({when})\n{a['text'].rstrip()}\n{a['signature']}")
    return "\n\n".join(p for p in parts if p) + "\n"


def id_list(ids) -> tuple[str, str]:
    """C4 (v0.156.0): „IN {sql}” with one bound value for any number of ids – SQLite allows 32,766 variables in a
    statement, and a search over years of work matches more cases than that."""
    return "(SELECT value FROM json_each(?))", json.dumps(sorted(int(i) for i in ids))


def _as_float(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def fold(text: str) -> str:
    """Lower case without diacritics (đ → d): for matching what the user types against organ names."""
    import unicodedata
    text = text.lower().replace("đ", "d")
    return "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))


def organ_name(protocol) -> str:
    """The organ of a protocol: its title before "–" („Dojka – invazivni karcinom” → „Dojka”)."""
    return (getattr(protocol, "title", "") or "").split("–")[0].strip()


def organ_protocols(protocols: dict, text: str) -> list[str]:
    """Protocol ids whose organ (title before "–") or organ system contains the typed text."""
    q = fold(text.strip())
    if len(q) < 2:
        return []
    return [pid for pid, p in protocols.items()
            if q in fold(p.title.split("–")[0]) or q in fold(getattr(p, "category", "") or "")]


def _fts_query(text: str) -> str:
    """Every word must appear (as a word beginning); quotes keep FTS syntax characters harmless."""
    words = [w for w in re.split(r"[^\w]+", text) if w]
    return " ".join(f'"{w}"*' for w in words)
