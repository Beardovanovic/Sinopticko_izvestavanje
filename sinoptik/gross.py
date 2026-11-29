"""Gross (macroscopic) template built from the CAP protocol (v0.23).

Every resection and biopsy protocol gets a first section "Makroskopski opis" (fixation, container label,
pieces, dimensions, weight, orientation, ink, description, cassette key, who grossed). The "Makroskopski opis" view
of the form shows that section plus the protocol's own elements recorded at the grossing bench – the
"Preparat" section and tumour site / focality / size / number of tumours / macroscopic findings / mesorectum /
prostate weight – with their follow-up questions. They are the same answers as in the full protocol, so what
is entered at grossing flows straight into the synoptic report.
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


def applies(protocol) -> bool:
    return protocol.kind in ("Resekcija", "Biopsija")


def _items(protocol, Item, Option) -> list:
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


def kept(answers: dict | None, protocol) -> dict:
    """What a case keeps of its Makroskopski opis when another protocol is chosen for it (v0.43): the answers of
    the shared section (fixation, label, pieces, dimensions, description, cassette key, who grossed …) that the
    new protocol has too. Elements of the old protocol itself (tumour size, site …) and items the new one has not
    (e.g. weight when a resection becomes a biopsy) are dropped, as before."""
    if not applies(protocol):
        return {}
    ids = {it.id for sec in protocol.sections if sec.id == SECTION_ID for it in sec.items}
    return {k: v for k, v in (answers or {}).items() if k in ids and v not in (None, "", [], {})}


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


def gross_lines(protocol, answers: dict) -> list[str]:
    """What „Štampaj makroskopski opis” prints (v0.42): every answered item of the "Makroskopski opis" view
    (also those switched off in the report – the sheet goes with the material, not to the patient), by section."""
    if applies(protocol):
        ids = gross_ids(protocol)
    else:
        ids = {it.id for sec in protocol.sections if sec.id == SECTION_ID for it in sec.items}
    lines: list[str] = []
    current = None
    for row in protocol.render_items(answers, include_excluded=True):
        if row["item_id"] not in ids:
            continue
        if row["section"] != current:
            current = row["section"]
            if lines:
                lines.append("")
            lines.append(current.upper())
        value = row["value"]
        if "\n" in value:
            value = "\n    " + value.replace("\n", "\n    ")
        lines.append(f"{row['label']}{row.get('sep', ': ')}{value}")
    return lines
