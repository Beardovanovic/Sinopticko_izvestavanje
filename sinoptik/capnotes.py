"""Explanatory notes read at runtime from the user's own CAP protocol .docx files.

The application does not ship CAP's explanatory-note text. When the user points
Sinoptik to a folder with the official CAP Word files, the notes for the active
protocol are read from there and shown in the original (English) wording.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

NOTE_HEAD = re.compile(r"^([A-Z])\.\s+(.{2,120})$")


def find_file(folder: str | Path, cap_file: str | None) -> Path | None:
    if not folder or not cap_file:
        return None
    folder = Path(folder)
    if not folder.is_dir():
        return None
    exact = folder / cap_file
    if exact.is_file():
        return exact
    # same protocol, other version: match the name part before the version number
    stem = re.split(r"_\d+\.\d+", cap_file)[0].rstrip("_.").lower()
    cands = sorted(p for p in folder.glob("*.docx") if p.name.lower().startswith(stem))
    return cands[-1] if cands else None


@lru_cache(maxsize=32)
def _read(path_str: str, mtime: float) -> dict:
    import docx  # python-docx; imported lazily so the app starts without it

    paras = [p.text.strip() for p in docx.Document(path_str).paragraphs]
    try:
        start = next(i for i, t in enumerate(paras) if t.upper().startswith("EXPLANATORY NOTE"))
    except StopIteration:
        return {}
    notes, cur, skipping = {}, None, False
    for t in paras[start + 1:]:
        if not t:
            continue
        m = NOTE_HEAD.match(t)
        if m and (cur is None or m.group(1) > cur):
            cur = m.group(1)
            notes[cur] = {"title": m.group(2).strip(), "paras": []}
            skipping = False
            continue
        if t.lower() in ("references", "reference"):
            skipping = True
            continue
        if cur and not skipping:
            notes[cur]["paras"].append(t)
    return {k: {"title": v["title"], "text": "\n\n".join(v["paras"])} for k, v in notes.items()}


def load_notes(folder: str | Path, cap_file: str | None) -> tuple[dict, Path | None]:
    path = find_file(folder, cap_file)
    if not path:
        return {}, None
    try:
        return _read(str(path), path.stat().st_mtime), path
    except Exception:  # noqa: BLE001 - a broken file must not crash the app
        return {}, path
