"""Gross (macroscopic) template built from the CAP protocol (v0.23).

Every resection and biopsy protocol gets a first section "Makroskopski opis" (fixation, container label,
pieces, dimensions, weight, orientation, ink, description, cassette key, who grossed). The "Makroskopski opis" view
of the form shows that section plus the protocol's own elements recorded at the grossing bench – the
"Preparat" section and tumour site / focality / size / number of tumours / macroscopic findings / mesorectum /
prostate weight – with their follow-up questions. They are the same answers as in the full protocol, so what
is entered at grossing flows straight into the synoptic report.

A range of protocol numbers (11123-11128/26, Bojan 2 Dec 2026): every number is its own container, so the case
gets one Makroskopski opis per number, each headed with its number. The first number's box is the section's own
answers (so a range case saved before keeps its text there and a single number is unchanged); numbers 2..N are
kept in answers[PARTS_KEY], one dict per number in the order of the range, each with its number under "num".
Fiksacija and „Makroskopski opis uradio/la” (ONCE_IDS) and the protocol's own grossing elements stay once.

Cytology (kind "Citologija", protocols/cy_*.json): a short Makroskopski opis – fixation of the smears, the label
on the container, a description of what arrived and who received it. The sample details of each reporting
system (procedure, volume, appearance, smears, preparations) are in the template's own "Preparat" section,
which the Makroskopski opis view shows as for tissue.
"""
from __future__ import annotations

SECTION_ID = "gross"
GI_RESECTIONS = ("colorectal_res", "stomach", "esophagus", "small_int", "appendix", "anus")
GROSS_PREFIXES = (
    "procedure", "specimen_laterality", "specimen_integrity", "specimen_site", "specimen_type", "specimen_id",
    "tumor_site", "tumor_location", "tumor_laterality", "tumor_focality", "number_of_tumors",
    "number_of_tumor_nodules", "tumor_size", "macroscopic", "mesorectum", "prostate_weight",
    "greatest_dimension_of_dominant_nodule", "additional_dimension_of_dominant_nodule",
)
GROSS_SECTION_TITLES = ("Preparat",)
PARTS_KEY = "_gross_parts"          # numbers 2..N of a range: [{"num": "11124/26", item id: answer, …}, …]
ONCE_IDS = ("gross_fixative", "gross_by")   # written once for the whole range


KINDS = ("Resekcija", "Biopsija", "Citologija")


def applies(protocol) -> bool:
    return protocol.kind in KINDS


def _cytology_items(Item, Option) -> list:
    return [
        Item(id="gross_fixative", label="Fiksacija", type="choice", options=[
            Option(id="air_dried", label="Osušeno na vazduhu"),
            Option(id="alcohol", label="Alkohol 95 %"),
            Option(id="spray", label="Citofiksativ u spreju"),
            Option(id="lbc", label="Tečni medijum (tečna citologija)"),
            Option(id="fresh", label="Nefiksirano (sveža tečnost)"),
            Option(id="other", label="Drugo (navesti)", input="text")]),
        Item(id="gross_label", label="Oznaka na posudi / uputu", type="text"),
        Item(id="gross_description", label="Opis primljenog uzorka", type="text",
             hint="npr. 4 razmaza, 2 osušena na vazduhu i 2 u alkoholu; 250 mL bistre žute tečnosti"),
        Item(id="gross_by", label="Makroskopski opis uradio/la", type="text"),
    ]


def _items(protocol, Item, Option) -> list:
    if protocol.kind == "Citologija":
        return _cytology_items(Item, Option)
    resection = protocol.kind == "Resekcija"
    out = [
        Item(id="gross_fixative", label="Fiksacija", type="choice", options=[
            Option(id="formalin", label="10% puferisani formalin"),
            Option(id="fresh", label="Nefiksirano (sveže tkivo)"),
            Option(id="other", label="Drugo (navesti)", input="text")]),
        Item(id="gross_label", label="Oznaka na posudi / uputu", type="text"),
        Item(id="gross_pieces", label="Broj delova tkiva", type="number"),
        Item(id="gross_dimensions", label="Dimenzije preparata", type="text", unit="mm", hint="npr. 250 × 60 × 40 mm"),
    ]
    if protocol.id.startswith(GI_RESECTIONS):
        out.append(Item(id="gross_length", label="Dužina segmenta creva / organa", type="number", unit="mm"))
    if resection:
        out += [
            Item(id="gross_weight", label="Masa preparata", type="number", unit="g"),
            Item(id="gross_orientation", label="Orijentacija (konci, kopče)", type="text"),
            Item(id="gross_ink", label="Tuš (boja po marginama)", type="text", hint="npr. medijalna – plava"),
        ]
    out += [
        Item(id="gross_description", label="Opis (presek, tumor, okolno tkivo)", type="text"),
        Item(id="gross_cassettes", label="Ključ kaseta", type="text", hint="A1 – tumor sa najbližom marginom; …"),
        Item(id="gross_by", label="Makroskopski opis uradio/la", type="text"),
    ]
    return out


def apply(protocol, Item, Section, Option) -> None:
    if not applies(protocol) or any(s.id == SECTION_ID for s in protocol.sections):
        return
    protocol.sections.insert(0, Section(id=SECTION_ID, title="Makroskopski opis", items=_items(protocol, Item, Option)))


def part_items(protocol) -> list:
    """Items of the section „Makroskopski opis” that every number of a range has its own of, in their order."""
    return [it for sec in protocol.sections if sec.id == SECTION_ID for it in sec.items if it.id not in ONCE_IDS]


def part_ids(protocol) -> set[str]:
    return {it.id for it in part_items(protocol)}


def _base(key: str) -> str:
    return key.split(":", 1)[0]          # 'gross_fixative:other' is the text typed into an option of the item


def _filled(v) -> bool:
    return v not in (None, "", [], {})


def parts(answers: dict | None) -> list[dict]:
    """The boxes of numbers 2..N as kept (a list of dicts; anything else counts as none)."""
    v = (answers or {}).get(PARTS_KEY)
    return [p for p in v if isinstance(p, dict)] if isinstance(v, list) else []


def part_filled(part: dict | None) -> bool:
    return any(k != "num" and _filled(v) for k, v in (part or {}).items())


def range_numbers(protocol, case_number: str | None) -> list[str]:
    """Every number of the case as 'n/yy' when it is a range and the protocol has a Makroskopski opis; else []."""
    from . import casenum
    if not any(sec.id == SECTION_ID for sec in protocol.sections):
        return []
    nums = casenum.case_numbers(case_number or "")
    return nums if len(nums) > 1 else []


def sync_parts(answers: dict, numbers: list[str]) -> list[dict]:
    """The boxes of numbers 2..N for the form, in place in `answers`: one more empty box for every new number,
    each box marked with the number at its place (a corrected range keeps the texts by place). Boxes past the end of
    a shorter range are left as they are (saving refuses while one of them has text, see parts_error)."""
    want = max(0, len(numbers) - 1)
    have = answers.get(PARTS_KEY)
    if not isinstance(have, list):
        if not want:
            return []
        have = answers[PARTS_KEY] = []
    for i, p in enumerate(have):
        if not isinstance(p, dict):
            have[i] = {}
    while len(have) < want:
        have.append({})
    for i in range(want):
        have[i]["num"] = numbers[i + 1]
    return have[:want]


def parts_error(answers: dict, numbers: list[str], case_number: str) -> str:
    """Why the case may not be saved with this number: a box of a number that is no longer in the range still has
    text (Bojan's rule: refuse, naming the number); "" otherwise."""
    lost = [p for p in parts(answers)[max(0, len(numbers) - 1):] if part_filled(p)]
    if not lost:
        return ""
    names = ", ".join(p.get("num") or "?" for p in lost)
    return (f"Makroskopski opis je unet za broj {names}, a taj broj više nije u broju slučaja {case_number}. "
            "Vratite broj u raspon ili prvo obrišite taj makroskopski opis.")


def trim_parts(answers: dict, numbers: list[str]) -> None:
    """Before saving: only the boxes of numbers 2..N of the range stay (in place, the form keeps editing them)."""
    have = answers.get(PARTS_KEY)
    if not isinstance(have, list):
        return
    del have[max(0, len(numbers) - 1):]
    if not have:
        del answers[PARTS_KEY]


BOX_SEP = "#"                        # "gross_description#3" = that item in the box of the range's 3rd number


def box_key(item_id: str, pos: int) -> str:
    """The key of an item in the box at place `pos` of a range (1 = the first number, the normal answer); used for
    dictation clips and „Predlog…” of a further number's box (v0.82)."""
    return item_id if pos <= 1 else f"{item_id}{BOX_SEP}{pos}"


def split_box_key(key: str) -> tuple[str, int]:
    item_id, _, pos = key.partition(BOX_SEP)
    return item_id, int(pos) if pos.isdigit() and int(pos) > 1 else 1


def box_answers(answers: dict | None, pos: int) -> dict | None:
    """The dict a box at place `pos` writes to: the answers themselves for 1, else that number's dict (or None)."""
    if pos <= 1:
        return answers
    ps = parts(answers)
    return ps[pos - 2] if pos - 2 < len(ps) else None


def box_value(answers: dict | None, key: str):
    """The answer of an item in a box, by its box_key (a key without '#' is the normal answer)."""
    item_id, pos = split_box_key(key)
    box = box_answers(answers, pos)
    return box.get(item_id) if box is not None else None


def boxes(answers: dict | None) -> list[tuple[int, str, dict]]:
    """(place, number or "", answers) of every box: the first number's box (the answers), then numbers 2..N."""
    out = [(1, "", answers or {})]
    out += [(i + 2, p.get("num") or "", p) for i, p in enumerate(parts(answers))]
    return out


def box_view(answers: dict, pos: int) -> dict:
    """The case's answers as seen from the box at `pos`: the box's own values over the case's (for filling slots
    of a proposal from that number's dimensions, pieces …)."""
    box = box_answers(answers, pos)
    if pos <= 1 or box is None:
        return answers
    return {**{k: v for k, v in answers.items() if k != PARTS_KEY},
            **{k: v for k, v in box.items() if k != "num"}}


def kept(answers: dict | None, protocol) -> dict:
    """What a case keeps of its Makroskopski opis when another protocol is chosen for it (v0.43): the answers of
    the shared section (fixation, label, pieces, dimensions, description, cassette key, who grossed …) that the
    new protocol has too. Elements of the old protocol itself (tumour size, site …) and items the new one has not
    (e.g. weight when a resection becomes a biopsy) are dropped, as before."""
    if not applies(protocol):
        return {}
    ids = {it.id for sec in protocol.sections if sec.id == SECTION_ID for it in sec.items}
    out = {k: v for k, v in (answers or {}).items() if k in ids and v not in (None, "", [], {})}
    own = part_ids(protocol)             # a range: the boxes of numbers 2..N, with what the new protocol has too
    boxes = [{"num": p.get("num"), **{k: v for k, v in p.items() if _base(k) in own and _filled(v)}}
             for p in parts(answers)]
    if any(part_filled(b) for b in boxes):
        out[PARTS_KEY] = boxes
    return out


def gross_ids(protocol) -> set[str]:
    """Items shown in the "Makroskopski opis" view (with every follow-up question that depends on them)."""
    ids: set[str] = set()
    for sec in protocol.sections:
        for it in sec.items:
            if sec.id == SECTION_ID or sec.title in GROSS_SECTION_TITLES or it.id.startswith(GROSS_PREFIXES):
                ids.add(it.id)
    section_of = {it.id: sec.id for sec in protocol.sections for it in sec.items}
    changed = True
    while changed:                     # follow-ups in the same section whose conditions refer only to gross items
        changed = False
        for it in protocol.items():
            refs = set(_refs(it.show_if)) if it.show_if else set()
            if it.id not in ids and refs and refs <= ids and \
                    any(section_of.get(r) == section_of[it.id] for r in refs):
                ids.add(it.id)
                changed = True
    return ids


def _refs(cond) -> list[str]:
    if not isinstance(cond, dict):
        return []
    out = [cond["item"]] if "item" in cond else []
    for k in ("all", "any"):
        for c in cond.get(k, []):
            out += _refs(c)
    if "not" in cond:
        out += _refs(cond["not"])
    return out


def gross_lines(protocol, answers: dict, case_number: str = "") -> list[str]:
    """What „Štampaj makroskopski opis” prints (v0.42): every answered item of the "Makroskopski opis" view
    (also those switched off in the report – the sheet goes with the material, not to the patient), by section.
    A range (case_number 11123-11128/26): the section's boxes one after another, each under its number."""
    numbers = range_numbers(protocol, case_number)
    lines: list[str] = []
    if numbers:
        lines = _section_lines(protocol, protocol.gross_range_lines(answers, numbers, include_excluded=True))
    return lines + _other_lines(protocol, answers, bool(numbers), bool(lines))


def gross_sheets(protocol, answers: dict, case_number: str = "") -> list[tuple[str, list[str]]]:
    """The grossing sheets to print, as (number, lines): one sheet for a single number; for a range one sheet per
    number (v0.82), each with that number's box between what is written once for the whole range (Fiksacija,
    Uradio/la) and the protocol's own grossing elements, so that every sheet goes with its own container."""
    numbers = range_numbers(protocol, case_number)
    if not numbers:
        return [(case_number, gross_lines(protocol, answers, case_number))]
    out = []
    for i, num in enumerate(numbers):
        sec = _section_lines(protocol, protocol.gross_range_lines(answers, numbers, include_excluded=True, only=i))
        out.append((num, sec + _other_lines(protocol, answers, True, bool(sec))))
    return out


def _section_lines(protocol, body: list[str]) -> list[str]:
    if not body:
        return []
    title = next(sec.title for sec in protocol.sections if sec.id == SECTION_ID)
    return [title.upper(), *body]


def _other_lines(protocol, answers: dict, skip_section: bool, after: bool) -> list[str]:
    """The answered items of the gross view by section (the gross section itself left out when skip_section)."""
    if applies(protocol):
        ids = gross_ids(protocol)
    else:
        ids = {it.id for sec in protocol.sections if sec.id == SECTION_ID for it in sec.items}
    lines: list[str] = []
    current = None
    for row in protocol.render_items(answers, include_excluded=True):
        if row["item_id"] not in ids or (skip_section and row["section_id"] == SECTION_ID):
            continue
        if row["section"] != current:
            current = row["section"]
            if lines or after:
                lines.append("")
            lines.append(current.upper())
        value = row["value"]
        if "\n" in value:
            value = "\n    " + value.replace("\n", "\n    ")
        lines.append(f"{row['label']}{row.get('sep', ': ')}{value}")
    return lines
