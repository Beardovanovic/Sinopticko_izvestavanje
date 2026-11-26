"""Sections of a report that belong to the case and not to its protocol (v0.38).

What an outside laboratory answered comes after the protocol is filled in, and it is the same kind of text for a
breast carcinoma, a gastric biopsy or a frozen section. So it is not a question of any protocol: it is kept with
the answers of the case under a reserved key (as the list of elements left out of the report is), which means it
is saved, versioned and exported with the case and stays when the protocol of the case is changed. Every protocol
prints it in the same place – after its own sections and before the summary line and the signature.

    answers[SENDOUT_KEY]   the text of the section „Rezultati spoljnih laboratorija”, as the pathologist left it

No Qt in this module: Protocol.render_text() asks lines() for the lines, the strip „Dodatna obrada materijala”
writes the text (sinoptik/ui/lab_orders.py).
"""
from __future__ import annotations

import re

SENDOUT_KEY = "_sendouts"
SENDOUT_TITLE = "Rezultati spoljnih laboratorija"
CASE_KEYS = (SENDOUT_KEY,)          # what stays with the case when its protocol is changed


def clean_text(text) -> str:
    """The text of a section as it is kept: no spaces at line ends, no empty lines around it, and at most one
    empty line in a row inside it."""
    lines = [ln.rstrip() for ln in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines).strip("\n"))


def sendout_text(answers: dict | None) -> str:
    """The section „Rezultati spoljnih laboratorija” of a case; "" when the report has none."""
    value = (answers or {}).get(SENDOUT_KEY)
    return clean_text(value) if isinstance(value, str) else ""


def holds(text, block) -> bool:
    """Whether `block` (one line or several) stands in `text` as whole lines. A line that only begins or ends
    like it is another line: „… : bez mutacije” is not in a text that says „… : bez mutacije ex 19”."""
    text, block = clean_text(text), clean_text(block)
    return bool(block) and f"\n{block}\n" in f"\n{text}\n"


def _swapped(text: str, old: str, new: str) -> str:
    """`text` with the whole lines `old` replaced by `new` at their first place; new "" takes them out."""
    padded = f"\n{text}\n"
    at = padded.find(f"\n{old}\n")
    return clean_text(padded[:at] + (f"\n{new}\n" if new else "\n") + padded[at + len(old) + 2:])


def with_line(text: str, line: str, earlier=()) -> str:
    """The section's text with one more result at its end. A result that is already in the text is not added a
    second time. earlier: what the same result read before it was corrected – where such lines stand, the new
    line takes their place (once; a repeated old line is taken out)."""
    text, line = clean_text(text), clean_text(line)
    if not line:
        return text
    for old in (clean_text(e) for e in earlier):
        while old and old != line and holds(text, old):
            text = _swapped(text, old, "" if holds(text, line) else line)
    if holds(text, line):
        return text
    return f"{text}\n{line}" if text else line


def kept(answers: dict | None) -> dict:
    """What a case keeps of its answers when another protocol is chosen for it."""
    return {k: v for k, v in (answers or {}).items() if k in CASE_KEYS and v}


def lines(answers: dict | None) -> list[str]:
    """The case's own sections as lines of the report, each after an empty line and under its title; [] when the
    case has none."""
    out: list[str] = []
    text = sendout_text(answers)
    if text:
        out += ["", SENDOUT_TITLE.upper(), *text.split("\n")]
    return out


def export(answers: dict | None) -> dict:
    """The case's own sections for the JSON export, under names that say what they are."""
    return {"outside_laboratories": sendout_text(answers)}
