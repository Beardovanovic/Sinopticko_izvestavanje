"""MKB-10 codes for the non-tumour templates (v0.36).

The templates in protocols/nt_*.json (category "Netumorski nalazi") carry the codes on their answers:
every diagnostic option may have "icd10" (MKB-10, WHO edition as used in Serbia). The section "Šifre" at
the end of the template suggests all codes of the selected answers, in the order of the form, and the
pathologist confirms or corrects them like any other calculated value.

A template may also have "code_rules": a list of {"if": <condition as in show_if>, "icd10": {old: new}}
applied in order, e.g. chronic cholecystitis K81.1 -> K80.1 when stones are present, or a colon polyp
K63.5 -> K62.1 in the rectum, or adenoma D12.6 -> D12.0 in the caecum.

v0.73.2: SNOMED CT was removed from the program (Bojan, 3 Dec 2026; licence review: Serbia is not a SNOMED
International member). Answers saved by older versions may still hold a "snomed" value; it stays in the
database untouched but is no longer shown, printed or exported (STORED_ONLY).
"""
from __future__ import annotations

import re

SECTION_ID = "nt_codes"
CATEGORY = "Netumorski nalazi"
CATEGORIES = (CATEGORY, "Citologija")    # cytology templates (cy_*.json) carry codes the same way
ITEMS = ("icd10",)
STORED_ONLY = ("snomed",)                # answer keys of older versions: kept in the DB, never shown
ICD10_RE = re.compile(r"^[A-Z]\d\d(\.\d{1,2})?$")
SPLIT_RE = re.compile(r"[,;\s]+")


def applies(protocol) -> bool:
    return protocol.category in CATEGORIES


def _selected(it, answers: dict) -> list[str]:
    v = answers.get(it.id)
    return [x for x in (v if isinstance(v, list) else [v]) if isinstance(x, str)]


def collect(protocol, answers: dict, system: str) -> list[tuple[str, str]]:
    """[(code, label)] of the selected answers, rules applied, without repeats."""
    from .engine import evaluate
    out: list[tuple[str, str]] = []
    for sec, it in protocol.visible_items(answers):
        if sec.id == SECTION_ID:
            continue
        for oid in _selected(it, answers):
            opt = it.option(oid)
            code = getattr(opt, system, None) if opt else None
            if code:
                lbl = opt.label if len(opt.label) > 15 else f"{it.label}: {opt.label.lower()}"
                out.append((code, lbl))
    for rule in protocol.code_rules:
        repl = rule.get(system)
        if repl and evaluate(rule.get("if"), answers, protocol):
            out = [(repl.get(c, c), lbl) for c, lbl in out]
    seen, unique = set(), []
    for c, lbl in out:
        if c not in seen:
            seen.add(c)
            unique.append((c, lbl))
    return unique


def _suggest(system: str):
    def f(answers, protocol):
        codes = collect(protocol, answers, system)
        if not codes:
            return None
        return ", ".join(c for c, _ in codes), "; ".join(f"{c} {lbl}" for c, lbl in codes)
    f.wants_protocol = True
    return f


def check_codes(item_id: str, value) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    for code in (c for c in SPLIT_RE.split(value.strip()) if c):
        if item_id == "icd10" and not ICD10_RE.match(code.upper()):
            return f"„{code}” ne liči na MKB-10 šifru (npr. K29.5 ili K80.1)."
    return None


def _checker(item_id):
    def f(answers):
        msg = check_codes(item_id, answers.get(item_id))
        return (msg, None) if msg else None
    return f


SUGGESTERS = {"nt_icd10": _suggest("icd10")}
CHECKS = {"nt_icd10": _checker("icd10")}


def apply(protocol, Item, Section) -> None:
    """Adds the 'Šifre' section at the end of every non-tumour template."""
    if not applies(protocol) or any(s.id == SECTION_ID for s in protocol.sections):
        return
    items = [
        Item(id="icd10", label="MKB-10", type="text", suggest="nt_icd10", check="nt_icd10",
             hint="predlog prema dijagnozi; više šifara odvojiti zarezom"),
    ]
    protocol.sections.append(Section(id=SECTION_ID, title="Šifre (MKB-10)", items=items))
