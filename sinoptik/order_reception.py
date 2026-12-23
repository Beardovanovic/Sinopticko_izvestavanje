"""The reception of a sample from an order of a centre and its undo, in one transaction (code review RO3, ORD1).

The four order stores (imaging_orders, thyroid_orders, orads_orders, lirads_orders) keep their own checks (who
receives, how many containers, the PH number checked before anything is written) and call these helpers for the
writing. Everything that belongs to one action is written together or not at all:

    receive  the order is marked received, its log row, the link to the PH number (order_links) and, for smears
             and fluid, the card in „Primljeno” on the Citologija board (cyto_bench);
    undo     the reception is taken back, its log row, the link is removed and the bench card that is still
             waiting in „Primljeno” is cancelled (a card the bench has already taken refuses the undo);
    cancel   „Poništi uputnicu” only while the order still waits for the laboratory (a reception at the same
             moment on another PC wins; the order is never both received and cancelled).

The helpers that write the link and the card are given db.InTransaction, so their own „with conn:” neither
commits nor rolls back: an error in any step leaves the order as it was. No Qt here.
"""
from __future__ import annotations

from datetime import datetime

from . import storage

UNDO_CARD_REASON = "prijem uputnice poništen"


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def _who(user) -> str | None:
    return user if isinstance(user, str) or user is None else getattr(user, "username", None)


def run_schema(conn, script: str, table: str) -> None:
    """The CREATE … IF NOT EXISTS script of a store. executescript first commits whatever transaction is open, so
    inside one (a reception builds the stores through order_links) it is left out while the table is there."""
    if conn.in_transaction and conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                            (table,)).fetchone() is not None:
        return
    conn.executescript(script)


def in_transaction(conn):
    """The connection as the steps of one reception see it (db.InTransaction)."""
    from .db import InTransaction
    return InTransaction(conn)


def _db_error(error, what: str, e: Exception) -> Exception:
    return error(f"{what} nije sačuvan – baza trenutno nije dostupna ({e}). Ništa nije upisano; pokušajte ponovo.")


def receive(conn, *, table: str, order_id: int, tech, count: int, note: str, log, error, source: str | None = None,
            number: str = "", card=None, raced: str = "") -> None:
    """Marks the order received with everything that belongs to it, in one transaction.

    table: the order table; log(order_id, user, action, reason): the store's own log writer; error: the store's
    OrderError; source and number: the order_links source and the PH number (no link when number is empty);
    card(tx) -> card id: writes the Citologija card (None: no card); raced: the message when the order was received
    or cancelled on another PC in the meantime."""
    from . import cyto_bench
    from . import order_links as L
    note = (note or "").strip() or None
    now = _now()
    try:
        L.ensure(conn)                                # executescript commits: never inside the transaction below
        with conn:
            cur = conn.execute(f"UPDATE {table} SET received_by=?, received_at=?, received_count=?, received_note=?,"
                               " updated_by=?, updated_at=?, version=version+1"
                               " WHERE id=? AND status='open' AND received_at IS NULL",
                               (_who(tech), now, int(count), note, _who(tech), now, order_id))
            if cur.rowcount != 1:
                raise error(raced or "Uzorak je u međuvremenu primljen ili je uputnica poništena.")
            log(order_id, tech, "received", note)
            tx = in_transaction(conn)
            if number:
                L.link(tx, source, order_id, number, tech)
            if card is not None:
                card(tx)
    except L.LinkError as e:
        raise error(f"Prijem nije sačuvan: {e}") from None
    except cyto_bench.CytoError as e:
        raise error(f"Prijem nije sačuvan (kartica za Citologiju): {e}") from None
    except storage.Errors as e:
        raise _db_error(error, "Prijem", e) from e


def bench_cards(conn, number: str | None, order_ref: str) -> list[dict]:
    """The Citologija cards made by the reception of the order (cyto_bench.request_text puts the order's number in
    the card's request as one of its „ · ” parts), newest first."""
    from . import cyto_bench
    if not number or not order_ref:
        return []
    rows = conn.execute("SELECT id, status, request FROM lab_orders WHERE lab=? AND kind=? AND case_number=?"
                        " ORDER BY id DESC", (cyto_bench.LAB, cyto_bench.ORDER_KIND, number)).fetchall()
    return [dict(r) for r in rows if order_ref in (r["request"] or "").split(" · ")]


def undo(conn, *, table: str, source: str, order_id: int, user, reason: str, log, error,
         order_ref: str = "") -> None:
    """„Poništi prijem” (Administrator): the reception, its link and its waiting bench card go back together."""
    from . import order_links as L
    reason = reason.strip()
    now, who = _now(), _who(user)
    try:
        L.ensure(conn)
        link = L.case_of(conn, source, order_id)
        cards = [c for c in bench_cards(conn, (link or {}).get("case_number"), order_ref) if c["status"] != "cancelled"]
        taken = [c for c in cards if c["status"] != "ordered"]
        if taken:
            raise error("Citologija je već preuzela ovaj uzorak (kartica nije više u „Primljeno”) – prijem se ne "
                        "poništava. Neka citologija prvo vrati karticu.")
        with conn:
            cur = conn.execute(f"UPDATE {table} SET received_by=NULL, received_at=NULL, received_count=NULL,"
                               " received_note=NULL, updated_by=?, updated_at=?, version=version+1"
                               " WHERE id=? AND received_at IS NOT NULL", (who, now, order_id))
            if cur.rowcount != 1:
                raise error("Prijem je u međuvremenu već poništen.")
            log(order_id, user, "receipt_undone", reason)
            tx = in_transaction(conn)
            L.unlink(tx, source, order_id, user, reason)   # the PH number went with the wrong order too
            for c in cards:
                cur = conn.execute("UPDATE lab_orders SET status='cancelled', closed_by=?, closed_name=?, closed_at=?,"
                                   " reason=?, rev=rev+1 WHERE id=? AND status='ordered'",
                                   (who, getattr(user, "display", None), now, f"{UNDO_CARD_REASON}: {reason}",
                                    c["id"]))
                if cur.rowcount != 1:
                    raise error("Citologija je u međuvremenu preuzela ovaj uzorak – prijem se ne poništava.")
                conn.execute("INSERT INTO lab_log (order_id, at, action, user, name, detail) VALUES (?,?,?,?,?,?)",
                             (c["id"], now, "otkazano", who, getattr(user, "display", None),
                              f"{UNDO_CARD_REASON}: {reason}"))
    except L.LinkError as e:
        raise error(str(e)) from None
    except storage.Errors as e:
        raise _db_error(error, "Poništavanje prijema", e) from e


def changed_text(old: dict | None) -> str:
    """Why a save over the version of an order that was opened was refused (C42): never a silent overwrite."""
    if old is None:
        return "Uputnica više ne postoji."
    if old.get("status") == "cancelled":
        return "Uputnica je u međuvremenu poništena – izmene nisu sačuvane."
    if old.get("received_at"):
        return "Laboratorija je u međuvremenu primila uzorak – uputnica se više ne menja."
    return (f"Uputnicu je u međuvremenu sačuvao {old.get('updated_by') or 'drugi korisnik'} "
            f"({old.get('updated_at') or ''}) – vaše izmene nisu sačuvane.")


def cancel(conn, *, table: str, order_id: int, user, reason: str, log, error, received: str) -> bool:
    """„Poništi uputnicu” while the order still waits for the laboratory. Returns False when it was already
    cancelled; raises error(received) when the laboratory received the sample in the meantime."""
    now, who = _now(), _who(user)
    with conn:
        cur = conn.execute(f"UPDATE {table} SET status='cancelled', cancelled_by=?, cancelled_at=?, cancel_reason=?,"
                           " updated_by=?, updated_at=?, version=version+1"
                           " WHERE id=? AND status='open' AND received_at IS NULL",
                           (who, now, reason.strip(), who, now, order_id))
        if cur.rowcount == 1:
            log(order_id, user, "cancelled", reason.strip())
            return True
    r = conn.execute(f"SELECT status, received_at FROM {table} WHERE id=?", (order_id,)).fetchone()
    if r is None:
        raise error("Uputnica više ne postoji.")
    if r["received_at"] is not None:
        raise error(received)
    return False
