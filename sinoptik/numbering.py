"""Numbers that two PCs must never give twice (fix group 7, findings F4, F5 and F6 of the ten-PC stress test of
v0.157.0, 24 Dec 2026).

The fault: a store read the highest number ("MAX(n) + 1") and then wrote the new row. In Python's sqlite module a
transaction takes the database's write lock only at its first INSERT/UPDATE, so two PCs could both read the same
highest number before either wrote, and both stored the same number (an addendum, a PH number, a slide number).
On a rollback-journal database (the shared folder) the read-then-write pattern can also end in an immediate
"database is locked" when the two PCs meet: the one holding a read lock cannot take the write lock while the other
waits to commit.

The rule, for every number a person relies on:
1. the number is chosen INSIDE the write transaction: write_lock() starts it with BEGIN IMMEDIATE, so the write lock
   is taken before the highest number is read (the second PC waits, up to the busy timeout, and then reads the
   number the first one wrote);
2. the database itself refuses a duplicate with a unique index (UNIQUE_RULES), so a future code path that forgets
   (1) cannot bring the fault back.

The unique indexes are added the way the program adds things without a schema bump (as storage.add_column): at
every start, safe when ten PCs start at the same second ("already exists" is not an error). When the data already
holds duplicates (made before this version), the index cannot be made: the program starts as usual, the data is
left untouched, one line goes to the log (sinoptik.log) and ONE notice to the Administrator on the „Oglasna tabla"
(must read) lists what is doubled, so it can be corrected by hand. The next start tries again.

No Qt here.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass

from . import storage

NOTICE_KEY = "numbering_duplicates_"          # settings: the rule whose duplicates were already reported (once)
NOTICE_TITLE = "Dupli brojevi u bazi"


@contextmanager
def write_lock(conn):
    """A write transaction that holds the database's write lock from its first statement (BEGIN IMMEDIATE): what is
    read inside it (the highest number) cannot change before this transaction commits. Commits at the end, rolls
    back on an error. Waits for another PC's write as long as the busy timeout allows (storage.BUSY_MS).

    Inside a transaction already open on this connection nothing new is started: the block runs in it and is
    committed with it, as `with conn:` did (the caller's transaction already holds the write lock once it has
    written anything)."""
    if conn.in_transaction:
        with conn:
            yield conn
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    else:
        conn.commit()


# ---------------------------------------------------------------- unique rules
@dataclass(frozen=True)
class Rule:
    index: str                # name of the unique index
    table: str
    columns: tuple[str, ...]
    where: str = ""           # partial index: only these rows must be unique
    what: str = ""            # what is doubled, for the Administrator (Serbian)

    def sql(self) -> str:
        cond = f" WHERE {self.where}" if self.where else ""
        return (f"CREATE UNIQUE INDEX IF NOT EXISTS {self.index} ON {self.table} ({', '.join(self.columns)})"
                f"{cond}")

    def duplicates_sql(self, limit: int = 20) -> str:
        cols = ", ".join(self.columns)
        cond = f" WHERE {self.where}" if self.where else ""
        return (f"SELECT {cols}, COUNT(*) FROM {self.table}{cond} GROUP BY {cols} HAVING COUNT(*) > 1"
                f" ORDER BY {cols} LIMIT {int(limit)}")


SLIDE_KIND = "plocica"        # labels.SLIDE (kept here as text: labels.py imports Qt-free modules only, but this
#                               module is imported from db.py before anything else)

UNIQUE_RULES: tuple[Rule, ...] = (
    # F4: the number of an addendum of a case ("Dodatak 2")
    Rule("addenda_number", "addenda", ("case_id", "n"), what="broj dodatka istog slučaja"),
    # sister of F4: the archived signed versions of an amended report ("verzija 2")
    Rule("report_versions_number", "report_versions", ("case_id", "version"),
         what="broj verzije izmenjenog izveštaja istog slučaja"),
    # F6: a slide number of a block, whatever its stain (one physical slide, one number; RFZO counts it)
    Rule("label_prints_slide_number", "label_prints", ("number", "code", "slide"),
         where=f"kind = '{SLIDE_KIND}' AND slide > 0", what="broj pločice istog kalupa (nalepnice)"),
    # (konz_entries: one case once per meeting is UNIQUE in its own table since v0.135; order numbers IMG/NM/GIN have
    # their unique indexes in their stores since they were made)
)


def _has_table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _has_index(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (name,)).fetchone() is not None


def duplicates(conn, rule: Rule, limit: int = 20) -> list[tuple]:
    """The groups of rows that break the rule (the columns and how many times), at most `limit`."""
    if not _has_table(conn, rule.table):
        return []
    return [tuple(r) for r in conn.execute(rule.duplicates_sql(limit)).fetchall()]


def ensure_unique(conn, rule: Rule) -> bool | None:
    """Makes the unique index of `rule` when it is missing. True: the index is there (made now or before);
    None: the table is not there (nothing to protect yet); False: the data already holds duplicates – nothing was
    changed, the log and the Administrator were told (report_duplicates). Safe when several PCs start together:
    "already exists" from a PC that made it a moment earlier is success."""
    if not _has_table(conn, rule.table):
        return None
    if _has_index(conn, rule.index):
        return True
    if conn.in_transaction:
        conn.commit()
    try:
        conn.execute(rule.sql())
        if conn.in_transaction:
            conn.commit()
        return True
    except storage.IntegrityErrors:
        if conn.in_transaction:
            conn.rollback()
    except storage.OperationalErrors as e:
        if conn.in_transaction:
            conn.rollback()
        if "already exists" in str(e).lower() or _has_index(conn, rule.index):
            return True
        raise
    if _has_index(conn, rule.index):          # made by another PC between the two statements
        return True
    report_duplicates(conn, rule)
    return False


def _dup_line(rule: Rule, row: tuple) -> str:
    *vals, count = row
    return ", ".join(f"{c}={v}" for c, v in zip(rule.columns, vals)) + f" ({count}×)"


def report_duplicates(conn, rule: Rule) -> bool:
    """One line in the log at every start that finds them; the notice to the Administrator once per rule (a
    setting remembers it, under the write lock, so ten PCs starting together post it once). True when the notice
    was posted now."""
    found = duplicates(conn, rule)
    shown = "; ".join(_dup_line(rule, r) for r in found[:5]) + (" …" if len(found) > 5 else "")
    from . import opening
    opening.log(f"Jedinstveni broj nije zaštićen u bazi ({rule.index}): postoje dupli – {rule.what}: {shown}. "
                "Podaci nisu menjani.")
    key = NOTICE_KEY + rule.index
    try:
        from . import board
        board.create(conn)
        with write_lock(conn):
            if conn.execute("SELECT 1 FROM settings WHERE key=?", (key,)).fetchone():
                return False
            body = (f"Program je pri pokretanju našao u bazi iste brojeve koji moraju biti jedinstveni ({rule.what}). "
                    "Nastali su pre ove verzije programa, kada su dva računara u istom trenutku mogla da dobiju isti "
                    "broj. Podaci nisu menjani; dok se ne isprave, baza sama ne odbija ovaj dupli broj (program ga "
                    "i dalje ne dodeljuje dva puta).\n\nPronađeno (najviše 20): "
                    + "; ".join(_dup_line(rule, r) for r in found)
                    + "\n\nProverite ove zapise i javite se za ispravku. Detalji su i u dnevniku programa "
                    "(sinoptik.log).")
            conn.execute(
                "INSERT INTO board_notices (title, body, author, author_name, created_at, must_read,"
                " audience_levels, audience_places, host) VALUES (?,?,?,?,?,1,'admin','',?)",
                (NOTICE_TITLE, body[:board.MAX_BODY], None, "BRPIS (program)", board._now(), storage.hostname()))
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, board._now()))
        return True
    except storage.Errors as e:                # the notice is a help, never a reason not to start
        opening.log(f"Obaveštenje administratoru o duplim brojevima ({rule.index}) nije upisano: {e}")
        return False


def ensure(conn) -> dict[str, bool | None]:
    """At start (CaseDB.upgrade, after every table is made; third C's quick start runs upgrade() once per program
    version): every rule of UNIQUE_RULES. Idempotent (an index already there costs one lookup); never raises for
    duplicates in the data. {index name: ensure_unique result}."""
    return {rule.index: ensure_unique(conn, rule) for rule in UNIQUE_RULES}
