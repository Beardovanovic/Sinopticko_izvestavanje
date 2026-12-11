"""„Hitno” (schema 21): an urgent order, shown with a red HITNO mark and kept on top of every list.

Bojan, 2 Dec 2026: "Red orders with priority go on top of lists" – "All of tabs on all workplaces". Until then
Sinoptik had no priority of any kind; the coordinator's design (2 Dec):

- One column `hitno INTEGER NOT NULL DEFAULT 0` on every table of orders: lab_orders (Histolab, Imunolab, paper
  Uputnica, Spoljašnji materijal cards), imaging_orders, scanner_orders and external_cases.
- Bojan, 2 Dec: "Red is for Hitno, only pathologist can mark it like that" – "Everyone who gets orders sees them red
  and on top". Only a pathologist or the Administrator (permission lab_order, UI option lab_hitno) ticks „Hitno”
  when ordering, and switches it on or off later on any open order – also on one a technician typed from a paper
  Uputnica, a resident's proposal, or an order of another workplace. Every change is written to the order's log
  with who and when. Everyone else sees the mark and cannot change it.
- An open urgent card is red (the tokens card_hitno_*, theme.py, light and dark) with the word HITNO in the alarm
  colour; „Nije moguće” cards are grey since then, so red means only Hitno.
- Every list puts the urgent orders first and keeps its own order inside both groups (`first`). In a list that mixes
  open and closed orders only the open ones go up: once an order is finished the hurry is over, though its mark
  stays visible. The SQL of a list with a LIMIT sorts the same way (`order_sql`), so an urgent order is never the
  one left out.
"""
from __future__ import annotations

COLUMN = "hitno"
COLUMN_DEF = "INTEGER NOT NULL DEFAULT 0"
# the tables of the laboratory's own orders; the order tables of the centres come from order_sources.py
OWN_TABLES = ("lab_orders", "scanner_orders", "external_cases")


def tables() -> tuple[str, ...]:
    """Every table of orders that carries the column (the centres' tables as registered in order_sources)."""
    from . import order_sources
    return OWN_TABLES + order_sources.order_tables(only_hitno=True)


def __getattr__(name):
    """TABLES: tables() at the time of use, so a source registered later is in it too."""
    if name == "TABLES":
        return tables()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


LABEL = "Hitno"                      # the check box in every form that makes an order
BADGE = "HITNO"                      # the mark on a card, a row and the printed order
TONE = "alarm"                       # theme.py token of the mark (light + dark); no colour of its own
TIP = "Hitna narudžbenica: prikazuje se crvenom oznakom HITNO i stoji na vrhu svih spiskova."
ON_ACTION, OFF_ACTION = "hitno uključeno", "hitno isključeno"     # the log row of a change after the order was made
SET_TEXT, UNSET_TEXT = "Označi kao hitno", "Ukloni oznaku hitno"     # the action on a card or row


def add_columns(conn) -> list[str]:
    """Adds the column to every table of orders that exists and does not have it yet; returns those tables. Runs
    at every start (CaseDB.upgrade): a table made later by its own module already has the column in its SCHEMA."""
    added = []
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table in tables():
        if table in have and COLUMN not in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {COLUMN} {COLUMN_DEF}")
            added.append(table)
    if added:
        conn.commit()
    return added


def is_on(row) -> bool:
    try:
        return bool(row.get(COLUMN))
    except AttributeError:
        return bool(row[COLUMN])


def first(rows, urgent=is_on) -> list:
    """The list with its urgent rows on top; inside both groups the order stays as it was (a stable sort)."""
    rows = list(rows)
    return sorted(rows, key=lambda r: not urgent(r))


def order_sql(alias: str = "", only_when: str = "") -> str:
    """The start of an ORDER BY that puts urgent rows first. only_when: an SQL condition (e.g. that the order is
    still open) that must hold too."""
    col = f"{alias}{COLUMN}"
    if only_when:
        return f"CASE WHEN {col} = 1 AND ({only_when}) THEN 0 ELSE 1 END"
    return f"{col} DESC"


PERMISSION = "lab_order"             # auth.PERMISSIONS: the administrator and the pathologists
UI_OPTION = "lab_hitno"              # auth.UI_OPTIONS / workplace.ROLE_OPTIONS: where the box and the action show


def may_set(user) -> bool:
    """Ticking or switching the mark: a pathologist or the Administrator. user None = the program itself (tests)."""
    return user is None or user.can(PERMISSION)
