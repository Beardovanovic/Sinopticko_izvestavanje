"""Protocol engine: loads protocol definitions (JSON), evaluates conditional
visibility, validates required elements and renders the synoptic report.

Answer model (plain dict, JSON-serialisable):
    answers[item_id]            -> option id (choice), list of option ids (multi),
                                   str (text), number (number)
    answers["item_id:opt_id"]   -> value typed into the input attached to an option
                                   (e.g. "Drugo (navesti)" text, "Tačan broj" number)
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import calculators
from . import case_sections

CHOICE, MULTI, TEXT, NUMBER, HEADER = "choice", "multi", "text", "number", "header"


# organ-system groups of the protocol picker, in display order
CATEGORY_ORDER = ["Dojka", "Gastrointestinalni trakt", "Ginekologija", "Kosti i meka tkiva",
                  "Genitourinarni trakt", "Grudni koš", "Glava i vrat", "Koža", "Endokrini sistem",
                  "Centralni nervni sistem", "Hematologija", "Oko", "Pedijatrija", "Opšti", "Netumorski nalazi",
                  "Citologija", "Obdukcija"]


@dataclass
class Option:
    id: str
    label: str
    input: str | None = None      # None | "text" | "number" | "integer"
    unit: str | None = None
    render: str = "label_value"   # "label_value" -> "Label: 12 mm"; "value" -> "12 mm"
    code: str | None = None       # short code used in summaries (e.g. pT1c)
    label_en: str | None = None   # original CAP wording (for review / export)
    define: str | None = None     # what the option stands for (autopsy "Unremarkable" = …), printed in the report
    define_en: str | None = None
    icd10: str | None = None      # MKB-10 code this answer stands for (non-tumour templates, see nt_codes.py)
    retired: bool = False         # no longer offered for a new answer; an answer that already holds it is kept,
                                  # shown and printed as before (Item.offered); the id stays in the template for ever


@dataclass
class Item:
    id: str
    label: str
    type: str
    required: bool = False
    options: list[Option] = field(default_factory=list)
    show_if: dict | None = None
    unit: str | None = None
    hint: str | None = None
    suggest: str | None = None    # name of a calculator in calculators.SUGGESTERS
    note: str | None = None       # key into Protocol.notes (CAP explanatory note letter)
    report_label: str | None = None
    report_sep: str = ": "        # separator between label and value in the report
    check: str | None = None      # name of a consistency check in calculators.CHECKS
    label_en: str | None = None   # original CAP wording
    staging_note: str | None = None  # AJCC vs UICC difference (shown in green, see staging_notes.py)
    who_note: str | None = None      # difference from the newest WHO Blue Book (shown in blue, see who_notes.py)
    auto: object = field(default=None, repr=False, compare=False)  # protocol-specific calculator (autocalc.py)

    def option(self, opt_id: str) -> Option | None:
        return next((o for o in self.options if o.id == opt_id), None)

    def offered(self, value=None) -> list[Option]:
        """The options to offer for a new answer: all but the retired ones, except a retired option that `value`
        (the answer the case already holds: an id, or a list of ids for „multi”) already holds. Reading, printing,
        searching and exporting an existing answer use `options` / `option()`, which keep every option."""
        held = set(value) if isinstance(value, (list, tuple, set)) else {value}
        return [o for o in self.options if not o.retired or o.id in held]


@dataclass
class Section:
    id: str
    title: str
    items: list[Item]
    show_if: dict | None = None
    note: str | None = None


NOTES_DIR = "napomene"


def _serbian_notes(protocol_path: Path, protocol_id: str) -> dict:
    """Serbian summaries of the CAP explanatory notes kept next to the protocols in
    napomene/<protocol id>.json, so that re-running tools/capconv/build.py keeps them."""
    f = protocol_path.parent / NOTES_DIR / f"{protocol_id}.json"
    if not f.is_file():
        return {}
    return json.loads(f.read_text(encoding="utf-8")).get("notes", {})


@dataclass
class Protocol:
    id: str
    title: str
    report_title: str
    source: str
    version: str
    staging: str
    summary: str | None
    sections: list[Section]
    notes: dict = field(default_factory=dict)   # letter -> {"title", "text" (markdown)}
    category: str = "Ostalo"                     # organ system, for the protocol picker
    cap_file: str | None = None                  # CAP .docx file name (explanatory notes source)
    kind: str = "Resekcija"                      # Resekcija / Biopsija / Biomarkeri
    auto_converted: bool = False                 # machine-converted from CAP docx, needs expert review
    code_rules: list = field(default_factory=list)  # non-tumour templates: code replacements by answer (nt_codes.py)

    # ---------------------------------------------------------------- loading
    @classmethod
    def load(cls, path: str | Path) -> "Protocol":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        sections = []
        for s in data["sections"]:
            items = []
            for it in s["items"]:
                opts = [Option(**_known(Option, o)) for o in it.get("options", [])]
                items.append(Item(**{**_known(Item, it), "options": opts}))
            sections.append(Section(id=s["id"], title=s["title"], items=items,
                                    show_if=s.get("show_if"), note=s.get("note")))
        p = cls(id=data["id"], title=data["title"], report_title=data["report_title"],
                source=data["source"], version=data["version"], staging=data["staging"],
                summary=data.get("summary"), sections=sections,
                notes=data.get("notes") or _serbian_notes(Path(path), data["id"]),
                category=data.get("category", "Ostalo"), cap_file=data.get("cap_file"),
                kind=data.get("kind", "Resekcija"),
                auto_converted=bool(data.get("auto_converted", False)),
                code_rules=data.get("code_rules") or [])
        from . import autocalc
        from .staging_notes import note_for
        from .who_notes import who_note_for
        autocalc.apply(p, Item, Option)
        from . import cyto, cyto_link, gross, icdo, nt_codes
        cyto_link.apply(p)
        icdo.apply(p, Item, Section)
        nt_codes.apply(p, Item, Section)
        cyto.apply(p)                              # cytology: ROM / codes sections off unless the Administrator turns them on
        gross.apply(p, Item, Section, Option)
        for it in p.items():
            it.staging_note = it.staging_note or note_for(p.id, it.id)
            it.who_note = it.who_note or who_note_for(p.id, it.id)
        p._check()
        return p

    def _check(self) -> None:
        seen = set()
        for it in self.items():
            if it.id in seen:
                raise ValueError(f"{self.id}: duplicate item id {it.id}")
            seen.add(it.id)
            if it.type in (CHOICE, MULTI) and not it.options:
                raise ValueError(f"{self.id}: item {it.id} has no options")
            if it.note and self.notes and it.note not in self.notes:
                raise ValueError(f"{self.id}: item {it.id} references unknown note {it.note}")
            if it.check and it.check not in calculators.CHECKS:
                raise ValueError(f"{self.id}: unknown check {it.check}")
            if it.suggest and it.suggest not in calculators.SUGGESTERS:
                raise ValueError(f"{self.id}: unknown suggester {it.suggest}")
        for it in self.items():
            for ref in _refs(it.show_if):
                if ref not in seen:
                    raise ValueError(f"{self.id}: {it.id} show_if references unknown {ref}")

    def items(self):
        for s in self.sections:
            yield from s.items

    def item(self, item_id: str) -> Item:
        for it in self.items():
            if it.id == item_id:
                return it
        raise KeyError(item_id)

    # ------------------------------------------------------------- visibility
    def is_visible(self, item: Item | Section, answers: dict) -> bool:
        return evaluate(item.show_if, answers, self)

    def visible_items(self, answers: dict):
        for s in self.sections:
            if not self.is_visible(s, answers):
                continue
            for it in s.items:
                if self.is_visible(it, answers):
                    yield s, it

    # ------------------------------------------------------------- validation
    def missing_required(self, answers: dict) -> list[Item]:
        """Required, visible items that are unanswered (or whose mandatory
        attached input is empty)."""
        missing = []
        only = self.frozen_ids() if case_sections.frozen_active(answers) else None   # v0.39: ex tempore
        for _, it in self.visible_items(answers):
            if not it.required or (only is not None and it.id not in only):
                continue
            if not is_answered(it, answers):
                missing.append(it)
        return missing

    def suggestions(self, answers: dict) -> dict[str, tuple[str, str]]:
        """item_id -> (suggested option id, explanation)."""
        out = {}
        for _, it in self.visible_items(answers):
            res = None
            if it.suggest:
                fn = calculators.SUGGESTERS[it.suggest]
                res = fn(answers, self) if getattr(fn, "wants_protocol", False) else fn(answers)
            elif it.auto:
                try:
                    res = it.auto(answers, self)
                except (KeyError, ValueError, TypeError, StopIteration):
                    res = None
                if res:
                    from .autocalc import resolve
                    oid = resolve(it, res[0])
                    res = (oid, res[1]) if oid else None
            if res and (it.option(res[0]) or (it.type == NUMBER and _is_number(res[0]))
                        or (it.type == TEXT and isinstance(res[0], str) and res[0])):
                out[it.id] = res
        return out

    @staticmethod
    def same_answer(it, answer, suggested) -> bool:
        """True when the entered answer equals the suggestion (numbers compared by value)."""
        if it.type == NUMBER and _is_number(answer) and _is_number(suggested):
            return abs(float(str(answer).replace(",", ".")) - float(str(suggested).replace(",", "."))) < 0.0005
        return answer == suggested

    # -------------------------------------------------------------- rendering
    def render_items(self, answers: dict, include_excluded: bool = False,
                     numbers: list[str] | None = None) -> list[dict]:
        """Structured list of reported elements (used by text, JSON and HL7).
        Items the pathologist switched off ("u izveštaju") are skipped unless
        include_excluded=True; their data is always kept in `answers`.
        numbers (a range case, v0.82): the Makroskopski opis items of every number's box, each row with its
        "number" – the first number's rows where they are, the further numbers' boxes right after them."""
        excluded = excluded_items(answers)
        rows = []
        for sec, it in self.visible_items(answers):
            if it.id in excluded and not include_excluded:
                continue
            value = format_value(it, answers)
            if value is None:
                continue
            rows.append(self._row(sec, it, answers, excluded))
        if numbers and len(numbers) > 1:
            rows = self._range_rows(rows, answers, numbers, excluded, include_excluded)
        return rows

    def _row(self, sec, it, answers: dict, excluded) -> dict:
        return {"section": sec.title, "section_id": sec.id, "item_id": it.id,
                "label": it.report_label or _report_label(it), "value": format_value(it, answers),
                "raw": answers.get(it.id), "type": it.type, "sep": it.report_sep,
                "note": (self.check(it, answers) or (None, None))[1],
                "in_report": it.id not in excluded}

    def _range_rows(self, rows: list[dict], answers: dict, numbers: list[str], excluded, include_excluded) -> list:
        from . import gross
        own = gross.part_ids(self)
        sec = next((s for s in self.sections if s.id == gross.SECTION_ID), None)
        if sec is None or not own or not self.is_visible(sec, answers):
            return rows
        at = None
        for i, r in enumerate(rows):
            if r["section_id"] == gross.SECTION_ID and r["item_id"] in own:
                r["number"] = numbers[0]
                at = i + 1
        if at is None:                       # nothing in the first box: after the section's lines written once
            at = next((i for i, r in enumerate(rows) if r["section_id"] == gross.SECTION_ID
                       and r["item_id"] in gross.ONCE_IDS[1:]), None)
            if at is None:
                at = max((i + 1 for i, r in enumerate(rows) if r["section_id"] == gross.SECTION_ID), default=0)
        extra = []
        for num, part in zip(numbers[1:], gross.parts(answers)):
            for it in sec.items:
                if it.id not in own or (it.id in excluded and not include_excluded) or not self.is_visible(it, part):
                    continue
                if format_value(it, part) is None:
                    continue
                extra.append({**self._row(sec, it, part, excluded), "number": num})
        return rows[:at] + extra + rows[at:]

    def check(self, it: Item, answers: dict):
        """(warning for the form, note for the report) or None."""
        if not it.check or not self.is_visible(it, answers):
            return None
        return calculators.CHECKS[it.check](answers)

    def warnings(self, answers: dict) -> dict[str, str]:
        out = {}
        for _, it in self.visible_items(answers):
            res = self.check(it, answers)
            if res and res[0]:
                out[it.id] = res[0]
        return out

    def excluded_required(self, answers: dict) -> list[Item]:
        """Visible, answered CAP core elements that are switched off in the report."""
        ex = excluded_items(answers)
        only = self.frozen_ids() if case_sections.frozen_active(answers) else None   # v0.39: ex tempore
        return [it for _, it in self.visible_items(answers)
                if it.required and it.id in ex and is_answered(it, answers) and (only is None or it.id in only)]

    def frozen_ids(self) -> set[str]:
        """Items of the section „Makroskopski opis” – all an ex tempore case shows of its protocol (v0.39)."""
        from .gross import SECTION_ID
        return {it.id for sec in self.sections if sec.id == SECTION_ID for it in sec.items}

    def _render_frozen(self, answers: dict, meta: dict) -> str:
        """Ex tempore analysis (v0.39): header, Makroskopski opis, EX TEMPORE NALAZ, signature."""
        lines = [case_sections.FROZEN_REPORT_TITLE.upper()]
        if meta.get("amended"):
            lines.append(meta["amended"])
        for key, label in (("case_number", "Broj slučaja"), ("patient_id", "ID pacijenta"),
                           ("pathologist", "Patolog")):
            if meta.get(key):
                lines.append(f"{label}: {meta[key]}")
        ids = self.frozen_ids()
        current = None
        for row in self.render_items(answers):
            if row["item_id"] not in ids:
                continue
            if row["section"] != current:
                current = row["section"]
                lines += ["", current.upper()]
            value = row["value"]
            if "\n" in value:
                value = "\n    " + value.replace("\n", "\n    ")
            lines.append(f"{row['label']}{row.get('sep', ': ')}{value}")
        text = case_sections.frozen_text(answers)
        lines += ["", case_sections.FROZEN_TITLE.upper(), *(text.split("\n") if text else [])]
        sign = _sign_lines(meta)
        if sign:
            lines += [""] + sign
        return "\n".join(lines).strip() + "\n"

    def gross_range_lines(self, answers: dict, numbers: list[str], include_excluded: bool = False,
                          only: int | None = None) -> list[str]:
        """The section „Makroskopski opis” of a range case (11123-11128/26): Fiksacija, then the box of every
        number one after another, each under its number, then who grossed (gross.py). A number with nothing entered
        is left out. Items switched off in the report are switched off in every box. only=i: just the box of the
        i-th number (0 = the first) between the lines written once (its own grossing sheet, v0.82)."""
        from . import gross
        sec = next((s for s in self.sections if s.id == gross.SECTION_ID), None)
        if sec is None or not self.is_visible(sec, answers):
            return []
        excluded = set() if include_excluded else excluded_items(answers)
        own = gross.part_ids(self)
        first = next((i for i, it in enumerate(sec.items) if it.id in own), len(sec.items))

        def line(it, ans):
            if it.id in excluded or not self.is_visible(it, ans):
                return None
            value = format_value(it, ans)
            if value is None:
                return None
            if "\n" in value:
                value = "\n    " + value.replace("\n", "\n    ")
            return f"{it.report_label or _report_label(it)}{it.report_sep}{value}"

        def block(items, ans):
            return [ln for ln in (line(it, ans) for it in items) if ln is not None]

        before = block([it for it in sec.items[:first] if it.id not in own], answers)
        after = block([it for it in sec.items[first:] if it.id not in own], answers)
        boxes = [answers] + gross.parts(answers)[:len(numbers) - 1]
        out = list(before)
        for i, (num, ans) in enumerate(zip(numbers, boxes)):
            if only is not None and i != only:
                continue
            rows = block([it for it in sec.items if it.id in own], ans)
            if rows:
                out += ([""] if out else []) + [num] + rows
        if after:
            out += ([""] if out else []) + after
        return out

    def render_text(self, answers: dict, meta: dict | None = None) -> str:
        meta = meta or {}
        if case_sections.frozen_active(answers):
            return self._render_frozen(answers, meta)
        from . import gross
        numbers = gross.range_numbers(self, meta.get("case_number"))   # a range: one Makroskopski opis per number
        lines = [self.report_title.upper(),
                 f"Prema: {self.source}" + (f"; {self.staging}" if self.staging else "")]
        if meta.get("amended"):                      # amended report (v0.20): reason + replaced version
            lines.append(meta["amended"])
        for key, label in (("case_number", "Broj slučaja"), ("patient_id", "ID pacijenta"),
                           ("pathologist", "Patolog")):
            if meta.get(key):
                lines.append(f"{label}: {meta[key]}")
        current = None
        rows = self.render_items(answers)
        if numbers:                                  # the section comes first in every protocol (gross.apply)
            body = self.gross_range_lines(answers, numbers)
            title = next(s.title for s in self.sections if s.id == gross.SECTION_ID)
            if body:
                lines += ["", title.upper(), *body]
            rows = [r for r in rows if r["section_id"] != gross.SECTION_ID]
        ihc = case_sections.ihc_lines(answers)       # v0.49: right after the protocol, before the codes sections
        for row in rows:
            if ihc and row.get("section_id") in case_sections.CODE_SECTION_IDS:
                lines += ["", *ihc]
                ihc = []
            if row["section"] != current:
                current = row["section"]
                lines += ["", current.upper().replace("PTNM", "pTNM")]
            value = row["value"]
            if "\n" in value:
                value = "\n    " + value.replace("\n", "\n    ")
            lines.append(f"{row['label']}{row.get('sep', ': ')}{value}")
            if row.get("note"):
                lines.append(f"  Napomena: {row['note']}")
        if ihc:
            lines += ["", *ihc]
        lines += case_sections.lines(answers, ihc=False)   # v0.38: what belongs to the case, the same for every protocol
        if self.summary:
            s = calculators.SUMMARIES[self.summary](self, answers)
            if s:
                lines += ["", s]
        if meta.get("fixation"):                     # P6: cold ischaemia and fixation of a breast specimen
            lines += ["", meta["fixation"]]
        sign = _sign_lines(meta)
        if sign:
            lines += [""] + sign
        return "\n".join(lines).strip() + "\n"


# ---------------------------------------------------------------- helpers

def _sign_lines(meta: dict) -> list[str]:
    """The lines under the report: the second reading (second_look.py), who prepared it, and the electronic
    signature, which is printed only for a signed (final) case (code review C60: a refused „Finalizuj” or a draft
    copied before the signature never reads as signed)."""
    keys = ("second_look", "prepared") + (("signature",) if meta.get("status") == "final" else ())
    return [meta[k] for k in keys if meta.get(k)]


EXCLUDED_KEY = "_excluded"   # answers[EXCLUDED_KEY] = list of item ids left out of the report


def excluded_items(answers: dict) -> set[str]:
    return set(answers.get(EXCLUDED_KEY) or [])


def _refs(cond) -> list[str]:
    if not cond:
        return []
    if "all" in cond or "any" in cond:
        return [r for c in cond.get("all", cond.get("any", [])) for r in _refs(c)]
    if "not" in cond:
        return _refs(cond["not"])
    return [cond["item"]]


def evaluate(cond: dict | None, answers: dict, protocol: Protocol | None = None) -> bool:
    """Conditions:
        {"item": "x", "in": [..]}        answer (or any selected, for multi) is in list
        {"item": "x", "not_in": [..]}    answered and not in list
        {"item": "x", "answered": true}
        {"all": [cond, ...]}, {"any": [cond, ...]}, {"not": cond}
    A referenced item that is itself hidden counts as unanswered, so chains of
    dependent questions collapse correctly."""
    if not cond:
        return True
    if "all" in cond:
        return all(evaluate(c, answers, protocol) for c in cond["all"])
    if "any" in cond:
        return any(evaluate(c, answers, protocol) for c in cond["any"])
    if "not" in cond:
        return not evaluate(cond["not"], answers, protocol)

    ref = cond["item"]
    if protocol is not None:
        ref_item = protocol.item(ref)
        if not protocol.is_visible(ref_item, answers):
            val = None
        else:
            val = answers.get(ref)
    else:
        val = answers.get(ref)
    selected = set(val) if isinstance(val, list) else ({val} if val not in (None, "") else set())

    if "in" in cond:
        return bool(selected & set(cond["in"]))
    if "not_in" in cond:
        return bool(selected) and not (selected & set(cond["not_in"]))
    if "answered" in cond:
        return bool(selected) == bool(cond["answered"])
    raise ValueError(f"Bad condition: {cond}")


def _known(cls, d: dict) -> dict:
    """Keep only keys the dataclass knows (protocol files may carry extra metadata)."""
    names = cls.__dataclass_fields__.keys()
    return {k: v for k, v in d.items() if k in names}


def is_answered(it: Item, answers: dict) -> bool:
    if it.type == HEADER:
        return True
    val = answers.get(it.id)
    if it.type == CHOICE:
        if not val:
            return False
        opt = it.option(val)
        return opt is not None and (opt.input is None or _filled(answers.get(f"{it.id}:{val}")))
    if it.type == MULTI:
        if not val:
            return False
        for v in val:
            opt = it.option(v)
            if opt and opt.input and not _filled(answers.get(f"{it.id}:{v}")):
                return False
        return True
    return _filled(val)


def _filled(v) -> bool:
    return v is not None and str(v).strip() != ""


def fmt_number(v, decimals: int = 2) -> str:
    try:
        f = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return str(v)
    s = f"{f:.{decimals}f}".rstrip("0").rstrip(".")
    return s.replace(".", ",")   # Serbian decimal comma


def _option_text(it: Item, opt: Option, answers: dict) -> str:
    extra = answers.get(f"{it.id}:{opt.id}")
    if opt.input and _filled(extra):
        val = fmt_number(extra) if opt.input in ("number", "integer") else str(extra).strip()
        if opt.unit:
            val = f"{val} {opt.unit}"
        return val if opt.render == "value" else f"{opt.label}: {val}"
    return f"{opt.label} ({opt.define})" if opt.define else opt.label


def format_value(it: Item, answers: dict) -> str | None:
    if it.type == HEADER:
        return None
    val = answers.get(it.id)
    if it.type == CHOICE:
        opt = it.option(val) if val else None
        return _option_text(it, opt, answers) if opt else None
    if it.type == MULTI:
        if not val:
            return None
        parts = [_option_text(it, o, answers) for o in it.options if o.id in val]
        return "; ".join(parts) if parts else None
    if it.type == NUMBER:
        if not _filled(val):
            return None
        n = fmt_number(val, 3 if it.id == "rcb_score" else 2)    # RCB: 3 decimals, as MD Anderson reports it
        return f"{n} {it.unit}".strip() if it.unit else n
    if it.type == TEXT:
        return str(val).strip() if _filled(val) else None
    raise ValueError(it.type)


def get_number(answers: dict, key: str) -> float | None:
    try:
        v = answers.get(key)
        return None if v in (None, "") else float(str(v).replace(",", "."))
    except ValueError:
        return None


def load_all(folder: str | Path) -> dict[str, Protocol]:
    out = {}
    for f in sorted(Path(folder).glob("*.json")):
        p = Protocol.load(f)
        out[p.id] = p
    return out


def _is_number(v) -> bool:
    try:
        float(str(v).replace(",", "."))
        return True
    except (TypeError, ValueError):
        return False


_UNIT_WORDS = r"(?:u\s+)?(?:gramima|kilogramima|centimetrima|milimetrima|mililitrima|procentima)?"


def _report_label(it: Item) -> str:
    """Report label without a unit the value already carries:
    'Masa srca u gramima (g)' + '350 g' -> 'Masa srca: 350 g'."""
    if it.type != NUMBER or not it.unit:
        return it.label
    lab = re.sub(rf"\s+{_UNIT_WORDS}\s*\({re.escape(it.unit)}\)(?=\s*(\(|$))", "", it.label, flags=re.I)
    return lab.strip() or it.label
