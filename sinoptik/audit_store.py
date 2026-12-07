"""Snapshots of the case audit log (audit.snapshot), stored compressed from the audit compression version on
(optimisation review, 7 Dec 2026).

Every save writes the full answers JSON into audit.snapshot, so the audit table grew bigger than the cases table.
From this version on a new snapshot is stored zlib-compressed, in the same column, without a schema change:

- a new compressed row holds a BLOB that starts with MAGIC (b"\\x00BRZ1"), then the zlib stream of the UTF-8 text;
- every row written before (and every short new one, see pack) holds the plain text as TEXT, exactly as before.

The two forms are told apart with certainty: Python's sqlite3 stores a str as TEXT and bytes as BLOB, and the
program never wrote bytes into audit.snapshot before, so only a BLOB that starts with MAGIC is compressed.

Old rows are never rewritten or converted: the audit trail has legal weight, they stay byte for byte as they were.
Nothing outside this module reads audit.snapshot directly: unpack (or rows) is the only way to read one.
There is no hash or signature over the snapshot; if one is ever added, it must be computed over the text unpack
returns (the uncompressed text), so that old and new rows verify the same way.
"""
from __future__ import annotations

import logging
import zlib

log = logging.getLogger(__name__)

MAGIC = b"\x00BRZ1"          # NUL first: no text the program wrote can start like this
MIN_BYTES = 256              # shorter texts stay plain: zlib would make them bigger, not smaller
UNREADABLE = "nečitljiv zapis"


class SnapshotError(ValueError):
    """A stored snapshot that cannot be read back (damaged compressed row or an unknown form)."""


def pack(text: str | None):
    """The value to store in audit.snapshot for `text`: None stays None, a short text stays the same str, a longer
    one becomes MAGIC + zlib(UTF-8) as bytes (only when that is smaller than the text)."""
    if text is None:
        return None
    if not isinstance(text, str):
        raise TypeError("audit snapshot must be text")
    raw = text.encode("utf-8")
    if len(raw) < MIN_BYTES:
        return text
    packed = MAGIC + zlib.compress(raw, 6)
    return packed if len(packed) < len(raw) else text


def is_packed(value) -> bool:
    return isinstance(value, (bytes, bytearray, memoryview)) and bytes(value[:len(MAGIC)]) == MAGIC


def unpack(value) -> str | None:
    """The text of a stored snapshot, whichever form it has. Raises SnapshotError when it cannot be read."""
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        data = bytes(value)
        if data[:len(MAGIC)] != MAGIC:
            raise SnapshotError("audit snapshot: unknown binary form")
        try:
            return zlib.decompress(data[len(MAGIC):]).decode("utf-8")
        except (zlib.error, UnicodeDecodeError) as e:
            raise SnapshotError(f"audit snapshot: damaged compressed row ({e})") from e
    raise SnapshotError(f"audit snapshot: unknown form {type(value).__name__}")


def read(value, *, row_id=None, case_id=None) -> tuple[str | None, bool]:
    """(text, readable) – never raises: an unreadable snapshot gives (None, False) and is logged."""
    try:
        return unpack(value), True
    except SnapshotError as e:
        log.error("audit row %s (case %s): %s", row_id, case_id, e)
        return None, False


def rows(conn, case_id: int) -> list[dict]:
    """Every audit row of one case, oldest first, with the snapshot decoded: keys id, at, action, user, reason,
    snapshot (text or None) and readable (False only when a stored snapshot could not be read – such a row is
    still returned, with its date and user, never hidden)."""
    out = []
    for r in conn.execute("SELECT id, at, action, user, reason, snapshot FROM audit WHERE case_id=? ORDER BY id",
                          (case_id,)):
        text, ok = read(r["snapshot"], row_id=r["id"], case_id=case_id)
        out.append({"id": r["id"], "at": r["at"], "action": r["action"], "user": r["user"], "reason": r["reason"],
                    "snapshot": text, "readable": ok})
    return out
