"""Cytology templates (protocols/cy_*.json, category "Citologija").

Every cytology template has one required item "category" (the diagnostic category of its reporting system:
Bethesda, Paris, Milan, the International System for serous fluids, the WHO cytopathology systems …) and a text
item "rom_note" whose suggestion is the risk of malignancy (ROM) and the usual management of the chosen
category. Like every suggestion it is applied only when the pathologist accepts it, and the line can be left
out of the report with „u izveštaju”.

ROM figures are given only where they were checked against overview papers of the current edition; for a
system whose published figures disagree, ROM is None and only the management advice is suggested.
The texts are short Serbian paraphrases, not quotations from the books.

Bojan, 2 Dec 2026: no risk of malignancy and no MKB-10 codes in the cytology reports. The data stays here and
in the templates, behind two shared Administrator settings that are OFF unless an Administrator turns them on:
ROM_KEY shows the section „Rizik maligniteta i preporuka” (and its suggestion), ICD10_KEY shows the section
„Šifre (MKB-10)”. A hidden section is neither suggested, required nor printed.
"""
from __future__ import annotations

from . import nt_codes

CATEGORY = "Citologija"
CATEGORY_ITEM = "category"

# protocol id -> (name of the system for the line, {category option id: (ROM or None, management)})
ROM: dict[str, tuple[str, dict[str, tuple[str | None, str]]]] = {
    "cy_thyroid": ("Betezda 2023, odrasli", {
        "i": ("13 % (5–20 %)", "ponoviti punkciju pod kontrolom ultrazvuka"),
        "ii": ("4 % (2–7 %)", "kliničko i ultrazvučno praćenje"),
        "iii": ("22 % (13–30 %)", "ponovna punkcija, molekularno testiranje, dijagnostička lobektomija ili praćenje"),
        "iv": ("30 % (23–34 %)", "molekularno testiranje ili dijagnostička lobektomija"),
        "v": ("74 % (67–83 %)", "molekularno testiranje, lobektomija ili skoro totalna tireoidektomija"),
        "vi": ("97 % (97–100 %)", "lobektomija ili skoro totalna tireoidektomija"),
    }),
    "cy_serous": ("Međunarodni sistem 2020", {
        "nd": ("17 %", "ponoviti uzorkovanje ako je klinički indikovano"),
        "nfm": ("21 %", "kliničko praćenje"),
        "aus": ("66 %", "praćenje ili ponovno uzorkovanje, uz dodatne analize"),
        "sfm": ("82 %", "postupak kao kod malignog nalaza, uz potvrdu dodatnim analizama"),
        "mal": ("99 %", "nalaz je dovoljan za početak lečenja"),
    }),
    "cy_cervix": ("Betezda, uz smernice ASCCP 2019", {
        "unsat": (None, "ponoviti test za 2–4 meseca"),
        "nilm": (None, "redovan skrining prema nacionalnom programu"),
        "asc_us": (None, "HPV test; dalji postupak prema riziku"),
        "asc_h": (None, "kolposkopija"),
        "lsil": (None, "kolposkopija ili postupak prema riziku uz HPV test"),
        "hsil": (None, "kolposkopija; razmotriti eksciziju (LEEP)"),
        "scc": (None, "kolposkopija i biopsija bez odlaganja"),
        "agc_nos": (None, "kolposkopija sa endocervikalnim uzorkovanjem; kod žena od 35 godina ili rizika i biopsija endometrijuma"),
        "agc_fn": (None, "kolposkopija sa endocervikalnim uzorkovanjem i dijagnostička ekscizija"),
        "ais": (None, "kolposkopija i dijagnostička ekscizija"),
        "adenoca": (None, "kolposkopija i biopsija; obrada prema poreklu"),
        "other_malignant": (None, "histološka potvrda i dalja obrada"),
    }),
    "cy_anal": ("Betezda, uz smernice IANS 2024", {
        "unsat": (None, "ponoviti uzorak"),
        "nilm": (None, "skrining prema riziku"),
        "asc_us": (None, "anoskopija visoke rezolucije (HRA) ili postupak prema HPV testu"),
        "asc_h": (None, "anoskopija visoke rezolucije (HRA)"),
        "lsil": (None, "anoskopija visoke rezolucije (HRA)"),
        "hsil": (None, "anoskopija visoke rezolucije (HRA) sa biopsijom"),
        "scc": (None, "biopsija i upućivanje bez odlaganja"),
        "other_malignant": (None, "histološka potvrda i dalja obrada"),
    }),
    "cy_urine": ("Pariski sistem 2022", {
        "nd": (None, "ponoviti uzorak"),
        "nhguc": (None, "kliničko praćenje"),
        "auc": (None, "ponovna citologija, cistoskopija i imidžing prema kliničkom nalazu"),
        "shguc": (None, "cistoskopija sa biopsijom; kod negativne cistoskopije ispitati gornji urinarni trakt"),
        "hguc": (None, "cistoskopija sa biopsijom; ispitati i gornji urinarni trakt"),
        "other_malignant": (None, "histološka potvrda i dalja obrada"),
    }),
    "cy_salivary": ("Milanski sistem 2023", {
        "i": ("15 %", "klinička i radiološka korelacija, ponovna punkcija pod kontrolom ultrazvuka"),
        "ii": ("11 %", "kliničko praćenje i imidžing"),
        "iii": ("30 %", "ponovna punkcija ili operacija"),
        "iva": ("manje od 3 %", "operacija ili kliničko praćenje"),
        "ivb": ("35 %", "operacija (konzervativna) ili dalja obrada"),
        "v": ("83 %", "operacija"),
        "vi": ("više od 98 %", "operacija"),
    }),
    "cy_breast": ("Jokohama sistem, meta-analize", {
        "insufficient": ("10–28 %", "korelacija; ponovna punkcija ili iglena (core) biopsija"),
        "benign": ("1–3 %", "kod benignog trostrukog testa redovno praćenje"),
        "atypical": ("približno 17–23 %", "iglena (core) biopsija, ponovna punkcija ili kratkoročno praćenje"),
        "suspicious": ("približno 79–92 %", "obavezna histološka potvrda (iglena biopsija)"),
        "malignant": ("99–100 %", "iglena (core) biopsija za potvrdu i biomarkere pre lečenja"),
    }),
    "cy_lymph_node": ("SZO 2024, limfni čvor", {
        "nd": ("34 % (17–67 %)", "ponovna punkcija uz ROSE i dodatne analize, ili iglena (core) biopsija"),
        "benign": ("5 % (2–16 %)", "kliničko praćenje ako se nalaz slaže sa kliničkim; inače ponovna punkcija ili biopsija"),
        "atypical": ("65 % (29–77 %)", "ponovna punkcija uz protočnu citometriju, iglena (core) biopsija ili ekscizija"),
        "suspicious": ("93 % (88–100 %)", "iglena (core) biopsija ili ekscizija prema suspektnom entitetu"),
        "malignant": ("100 % (98–100 %)", "dodatni materijal za klasifikaciju (ćelijski blok, protočna citometrija, molekularno)"),
    }),
    "cy_lung": ("SZO 2022", {
        "nd": (None, "korelacija sa kliničkim nalazom i imidžingom, multidisciplinarni sastanak, ponovno uzorkovanje"),
        "benign": (None, "korelacija; praćenje imidžingom; ponovno uzorkovanje ako se nalaz ne slaže"),
        "atypical": (None, "ponovna punkcija uz ROSE ili iglena (core) biopsija"),
        "suspicious": (None, "ponovna punkcija ili biopsija pre lečenja"),
        "malignant": (None, "tipizacija tumora i prediktivni biomarkeri"),
    }),
    "cy_pancreatobiliary": ("SZO 2022", {
        "nd": ("5–25 %", "ponovno uzorkovanje uz korelaciju sa imidžingom"),
        "benign": ("0–15 %", "praćenje prema kliničkom nalazu i imidžingu"),
        "atypical": ("0–14 % (četkanje žučnih puteva 25–77 %)", "ponovno uzorkovanje ili dalja obrada"),
        "pan_low": ("5–20 %", "praćenje prema smernicama za cistične lezije"),
        "pan_high": ("60–95 %", "razmotriti hiruršku resekciju"),
        "suspicious": ("80–100 %", "potvrda ili lečenje prema odluci multidisciplinarnog tima"),
        "malignant": ("97–100 %", "lečenje; tipizacija i dodatne analize"),
    }),
    "cy_soft_tissue": ("SZO 2026", {
        "nd": (None, "ponovna punkcija uz ROSE ili iglena (core) biopsija"),
        "benign": (None, "kliničko i radiološko praćenje"),
        "atypical": (None, "korelacija, ponovna punkcija ili iglena (core) biopsija, dodatne analize"),
        "stnump": (None, "multidisciplinarni sastanak i iglena (core) biopsija; duboke ili rastuće promene ekscizija"),
        "suspicious": (None, "imunocitohemija i molekularno testiranje, biopsija ili ekscizija"),
        "malignant": (None, "upućivanje onkologu radi određivanja stadijuma i lečenja"),
    }),
    "cy_other_fluid": ("opšti citološki šablon", {
        "nd": (None, "ponoviti uzorak ako je klinički indikovano"),
        "negative": (None, "kliničko praćenje"),
        "atypical": (None, "ponovni uzorak ili dodatne analize"),
        "suspicious": (None, "ponovni uzorak i dodatne analize radi potvrde"),
        "malignant": (None, "dalja obrada i lečenje prema poreklu tumora"),
    }),
}


# Bethesda 2023 Table 1.3 (paediatric patients; Bojan 13 Dec 2026, card S3): used instead of the adult row when the
# case is ticked „Uzrast pacijenta: Mlađi od 18 godina” (item, option) – filled from the Nuklearna medicina order.
CHILD_ROM: dict[str, tuple[str, str, tuple[str, dict[str, tuple[str | None, str]]]]] = {
    "cy_thyroid": ("age_group", "child", ("Betezda 2023, deca", {
        "i": ("14 % (0–33 %)", "ponoviti punkciju pod kontrolom ultrazvuka"),
        "ii": ("6 % (0–27 %)", "kliničko i ultrazvučno praćenje"),
        "iii": ("28 % (11–54 %)", "ponovna punkcija ili hirurška resekcija"),
        "iv": ("50 % (28–100 %)", "hirurška resekcija"),
        "v": ("81 % (40–100 %)", "hirurška resekcija"),
        "vi": ("98 % (86–100 %)", "hirurška resekcija"),
    })),
}


def is_child_case(protocol_id: str, answers: dict | None) -> bool:
    item, option, _table = CHILD_ROM.get(protocol_id, (None, None, None))
    value = (answers or {}).get(item) if item else None
    return bool(item) and (option in value if isinstance(value, (list, tuple)) else value == option)


def is_cytology(protocol) -> bool:
    return protocol.category == CATEGORY


def rom_text(protocol_id: str, category: str | None, child: bool = False) -> str | None:
    system, table = CHILD_ROM[protocol_id][2] if child and protocol_id in CHILD_ROM else ROM.get(protocol_id, (None, {}))
    row = table.get(category or "")
    if not row:
        return None
    rom, advice = row
    advice = advice[0].upper() + advice[1:]
    if rom:
        return f"Rizik maligniteta ({system}): {rom}. Preporuka: {advice}."
    return f"Preporuka ({system}): {advice}."


def suggest_rom(answers: dict, protocol):
    if not ENABLED[ROM_KEY]:
        return None
    cat = answers.get(CATEGORY_ITEM)
    text = rom_text(protocol.id, cat if isinstance(cat, str) else None, is_child_case(protocol.id, answers))
    if not text:
        return None
    return text, "prema dijagnostičkoj kategoriji"


suggest_rom.wants_protocol = True

SUGGESTERS = {"cyto_rom": suggest_rom}


# ---------------------------------------------------------------- Administrator settings (shared by all PCs)
ROM_KEY = "cyto_print_rom"            # "1": risk of malignancy and recommendation offered and printed
ICD10_KEY = "cyto_suggest_icd10"      # "1": MKB-10 section offered and printed
ENABLED = {ROM_KEY: False, ICD10_KEY: False}
SECTIONS = {ROM_KEY: "rom_sec", ICD10_KEY: nt_codes.SECTION_ID}
OFF = {"any": []}                     # a condition that never holds: the section is hidden


def apply(protocol) -> None:
    """Shows or hides the ROM and the codes section of a cytology template (Protocol.load and load_settings), and the
    risk of malignancy in its explanatory notes (v0.126.0, Bojan 9 Dec 2026 "Code D12": the notes follow ROM_KEY too,
    so with it off, the default, no percentage is shown; with it on the original note text comes back)."""
    if not is_cytology(protocol):
        return
    for key, sid in SECTIONS.items():
        for sec in protocol.sections:
            if sec.id == sid:
                sec.show_if = None if ENABLED[key] else OFF
    notes = getattr(protocol, "notes", None)
    if not notes:
        return
    full = protocol.__dict__.setdefault("_notes_with_rom", {k: dict(n) for k, n in notes.items()})
    shown = full if ENABLED[ROM_KEY] else notes_without_rom(full)
    for k, n in shown.items():                   # the same dict object: an open notes panel keeps its reference
        notes[k] = dict(n)


ROM_COLUMN = "rizik maligniteta"


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def note_without_rom(note: dict) -> dict:
    """The note without the risk of malignancy: the table column whose heading begins „Rizik maligniteta”, the
    paragraphs that speak of the risk or its ranges, and „rizik maligniteta” in the title („Kategorije, rizik
    maligniteta i preporuke” -> „Kategorije i preporuke”). The management column and the rest stay; a note without
    such a column is returned as it is."""
    lines = str(note.get("text") or "").split("\n")
    if not any(line.lstrip().startswith("|") and any(c.lower().startswith(ROM_COLUMN) for c in _cells(line))
               for line in lines):
        return note
    out, col = [], None
    for line in lines:
        if line.lstrip().startswith("|"):
            cells = _cells(line)
            if col is None and any(c.lower().startswith(ROM_COLUMN) for c in cells):
                col = next(i for i, c in enumerate(cells) if c.lower().startswith(ROM_COLUMN))
            if col is not None and col < len(cells):
                cells = cells[:col] + cells[col + 1:]
                rule = all(set(c) <= set("-: ") for c in cells)
                line = "|" + "|".join(cells) + "|" if rule else "| " + " | ".join(cells) + " |"
            out.append(line)
            continue
        col = None
        low = line.lower()
        if ROM_COLUMN in low or low.startswith("rasponi su"):
            continue
        out.append(line)
    title = str(note.get("title") or "").replace(", rizik maligniteta i ", " i ")
    return dict(note, title=title, text="\n".join(out).strip("\n"))


def notes_without_rom(notes: dict) -> dict:
    return {k: note_without_rom(n) for k, n in notes.items()}


def load_settings(db, protocols: dict | None = None) -> None:
    """Reads the two shared settings (default off) and applies them to the loaded templates."""
    for key in ENABLED:
        ENABLED[key] = (db.setting(key, "0") if db is not None else "0") == "1"
    for p in (protocols if protocols is not None else getattr(db, "protocols", None) or {}).values():
        apply(p)


def set_enabled(db, key: str, on: bool, protocols: dict | None = None) -> None:
    """Administrator: turns one of the two settings on or off for every PC (others see it at their next start)."""
    if key not in ENABLED:
        raise KeyError(key)
    db.set_setting(key, "1" if on else "0")
    load_settings(db, protocols)


# ---------------------------------------------------------------- Bethesda thyroid result for other windows
THYROID = "cy_thyroid"
BETHESDA = {"i": ("I", "Nedijagnostički"), "ii": ("II", "Benigno"),
            "iii": ("III", "Atipija neodređenog značaja (AUS)"), "iv": ("IV", "Folikularna neoplazma"),
            "v": ("V", "Suspektno na malignitet"), "vi": ("VI", "Maligno")}


def bethesda_result(answers: dict | None, protocol=None) -> dict | None:
    """The Bethesda (2023) category of a cy_thyroid case, for windows that link to it (e.g. Nuklearna medicina):
    {"category": "iii", "roman": "III", "label": "Atipija neodređenog značaja (AUS)"}, or None when no category
    is chosen. Category only (Bojan, 2 Dec 2026): no sub-category, risk of malignancy or code. `protocol` is
    accepted for callers written against the first version and is not used."""
    cat = (answers or {}).get(CATEGORY_ITEM)
    if cat not in BETHESDA:
        return None
    roman, label = BETHESDA[cat]
    return {"category": cat, "roman": roman, "label": label}
