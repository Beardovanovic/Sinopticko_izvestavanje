"""MKB-10 and SNOMED CT codes for the non-tumour templates (v0.36).

The templates in protocols/nt_*.json (category "Netumorski nalazi") carry the codes on their answers:
every diagnostic option may have "icd10" (MKB-10, WHO edition as used in Serbia) and "snomed"
(SNOMED CT International Edition concept id). The section "Šifre" at the end of the template suggests
all codes of the selected answers, in the order of the form, and the pathologist confirms or corrects
them like any other calculated value.

A template may also have "code_rules": a list of {"if": <condition as in show_if>, "icd10": {old: new},
"snomed": {old: new}} applied in order, e.g. chronic cholecystitis K81.1 -> K80.1 when stones are present,
or a colon polyp K63.5 -> K62.1 in the rectum, or adenoma D12.6 -> D12.0 in the caecum.

Licensing: MKB-10 is the official classification in Serbia. SNOMED CT ids are used only from the
International Edition, preferably from the free SNOMED International IPS Terminology (CC BY 4.0).
Full SNOMED CT use in a country that is not a SNOMED International member needs an affiliate licence,
so the SNOMED field is a suggestion that the hospital may switch off in the report.
"""
from __future__ import annotations

import re

SECTION_ID = "nt_codes"
CATEGORY = "Netumorski nalazi"
CATEGORIES = (CATEGORY, "Citologija")    # cytology templates (cy_*.json) carry codes the same way
ITEMS = ("icd10", "snomed")
ICD10_RE = re.compile(r"^[A-Z]\d\d(\.\d{1,2})?$")
SCTID_RE = re.compile(r"^\d{6,18}$")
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


def verhoeff_ok(num: str) -> bool:
    """SNOMED CT ids end in a Verhoeff check digit."""
    d = ((0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 2, 3, 4, 0, 6, 7, 8, 9, 5), (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
         (3, 4, 0, 1, 2, 8, 9, 5, 6, 7), (4, 0, 1, 2, 3, 9, 5, 6, 7, 8), (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
         (6, 5, 9, 8, 7, 1, 0, 4, 3, 2), (7, 6, 5, 9, 8, 2, 1, 0, 4, 3), (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
         (9, 8, 7, 6, 5, 4, 3, 2, 1, 0))
    p = ((0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 5, 7, 6, 2, 8, 3, 0, 9, 4), (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
         (8, 9, 1, 6, 0, 4, 3, 5, 2, 7), (9, 4, 5, 3, 1, 2, 6, 8, 7, 0), (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
         (2, 7, 9, 3, 8, 0, 6, 4, 1, 5), (7, 0, 4, 6, 9, 1, 3, 2, 5, 8))
    c = 0
    for i, ch in enumerate(reversed(num)):
        c = d[c][p[i % 8][int(ch)]]
    return c == 0


def check_codes(item_id: str, value) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    for code in (c for c in SPLIT_RE.split(value.strip()) if c):
        if item_id == "icd10":
            if not ICD10_RE.match(code.upper()):
                return f"„{code}” ne liči na MKB-10 šifru (npr. K29.5 ili K80.1)."
        elif not SCTID_RE.match(code) or not verhoeff_ok(code):
            return f"„{code}” nije ispravan SNOMED CT identifikator (kontrolna cifra se ne slaže)."
    return None


def _checker(item_id):
    def f(answers):
        msg = check_codes(item_id, answers.get(item_id))
        return (msg, None) if msg else None
    return f


SUGGESTERS = {"nt_icd10": _suggest("icd10"), "nt_snomed": _suggest("snomed")}
CHECKS = {"nt_icd10": _checker("icd10"), "nt_snomed": _checker("snomed")}


def apply(protocol, Item, Section) -> None:
    """Adds the 'Šifre' section at the end of every non-tumour template."""
    if not applies(protocol) or any(s.id == SECTION_ID for s in protocol.sections):
        return
    items = [
        Item(id="icd10", label="MKB-10", type="text", suggest="nt_icd10", check="nt_icd10",
             hint="predlog prema dijagnozi; više šifara odvojiti zarezom"),
        Item(id="snomed", label="SNOMED CT", type="text", suggest="nt_snomed", check="nt_snomed",
             hint="SNOMED CT (međunarodno izdanje); više šifara odvojiti zarezom"),
    ]
    protocol.sections.append(Section(id=SECTION_ID, title="Šifre (MKB-10 / SNOMED CT)", items=items))
