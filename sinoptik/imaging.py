"""Centar za imidžing dijagnostiku: BI-RADS reports of the breast (no Qt here, so it can be tested on its own).

The radiologist (auth.RAD_ROLE) works only in the imaging window (ui/imaging_window.py). One report is one breast:
a bilateral examination makes two reports, each with its own final category, linked to each other (pair_id;
„Izveštaj za drugu dojku”). The form follows the ACR BI-RADS® Atlas v2025 in the order of its report –
indication, comparison, technique, breast composition, findings, assessment, management – for mammography,
ultrasound and MRI (contrast-enhanced mammography, CEM, comes later). Every field has its own comment.

The reports live in the shared database in the table imaging_reports, made when it is first needed (like the
shared slide index of v0.53 and the third-reading queue of v0.60), so no schema version is needed: an older
program on another PC simply does not look at it. Every change is written to imaging_log with a snapshot.

Privacy (v0.32): only the hospital patient ID – the same number in pathology, radiology and the LIS BirPIS, digits
only, 1 to 999999 – never a name. Lengths in mm (v0.57).

Stable API for the windows:
    ImagingStore(conn): list(search, limit) / get(id) / new(...) / save(report, user) / finalize(id, user, version)
                        / reopen(id, user, reason) / pair(id, user) / log(id)
    missing(report) / report_text(report, names) / report_html(report, names) / patient_id(text)
    sections(modality) / finding_kinds(modality) / finding_fields(modality, kind)
    clock_hours(label) / clock_label(hours) / quadrant_for(side, hours, mm) / marker_kind(kind) / cat_key(label)
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import escape

EDITION = "ACR BI-RADS® v2025"

# ------------------------------------------------------------------------------------------------ categories
CATEGORIES = [
    ("0a", "0 – Nepotpuna procena: potrebna dodatna slikovna obrada"),
    ("0b", "0 – Nepotpuna procena: potrebni prethodni snimci za poređenje"),
    ("1", "1 – Negativan nalaz"),
    ("2", "2 – Benigni nalaz"),
    ("3", "3 – Verovatno benigni nalaz (> 0 % do ≤ 2 %)"),
    ("4A", "4A – Niska sumnja na malignitet (> 2 % do ≤ 10 %)"),
    ("4B", "4B – Umerena sumnja na malignitet (> 10 % do ≤ 50 %)"),
    ("4C", "4C – Visoka sumnja na malignitet (> 50 % do < 95 %)"),
    ("5", "5 – Visoko suspektno na malignitet (≥ 95 %)"),
    ("6", "6 – Biopsijom dokazan malignitet"),
    # breast MRI: category 4 is not divided (BI-RADS MRI p.141; v2025 MRI form) - Bojan 12 Dec 2026 (card)
    ("4", "4 – Suspektan nalaz (> 2 % do < 95 %)"),
]
CATEGORY_LABELS = [c[1] for c in CATEGORIES]
_MR_KEYS = ("0a", "0b", "1", "2", "3", "4", "5", "6")
_SUB4 = ("4A", "4B", "4C")


def category_labels(modality: str | None) -> list[str]:
    """The categories offered for one method: MRI has a single category 4, mammography and ultrasound 4A-4C."""
    keys = _MR_KEYS if modality == "mr" else [k for k, _l in CATEGORIES if k != "4"]
    labels = dict(CATEGORIES)
    return [labels[k] for k in keys]
_CAT_BY_LABEL = {label: key for key, label in CATEGORIES}
# the order of suspicion: the final category of the breast is its most suspicious finding (0 stands apart).
# A known cancer (6) ranks just above 3: a separate suspicious finding in the same breast makes the breast 4 or 5
# (BI-RADS MRI 2013 p.142), while a final 6 may also cover additional close findings (v2025 What's New p.8), so a
# final 6 is never blocked (rules audit, 11 Dec 2026).
CAT_RANK = {"1": 1, "2": 2, "3": 3, "6": 3.5, "4": 4, "4A": 4, "4B": 5, "4C": 6, "5": 7}


def cat_key(label: str | None) -> str | None:
    """'4C – Visoka sumnja…' -> '4C'; None for nothing chosen."""
    return _CAT_BY_LABEL.get(label or "")


def cat_short(key: str | None) -> str:
    """'0a' -> '0', '4C' -> '4C' (what the report and the list show)."""
    return "0" if key in ("0a", "0b") else (key or "")


def cat_group(key: str | None) -> str:
    """The colour group of a category (theme tokens mk_*): benign, probably, suspicious, malignant, known, none."""
    if key in ("1", "2"):
        return "benign"
    if key == "3":
        return "probably"
    if key in ("0a", "0b", "4", "4A", "4B", "4C"):
        return "suspicious"
    if key == "5":
        return "malignant"
    if key == "6":
        return "known"
    return "none"


# ------------------------------------------------------------------------------------------------ fields
@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str                  # radio | check | combo | text | mm | mm3 | num
    options: tuple = ()


def _f(key, label, kind, options=()):
    return Field(key, label, kind, tuple(options))


INDICATION = [
    _f("ind_kind", "Indikacija (vrsta)", "radio",
       ["Skrining bez simptoma", "Dijagnostička obrada", "Aktivni karcinom dojke"]),
    _f("ind_sub", "Indikacija (podvrsta)", "combo",
       ["— Skrining: prosečan rizik", "— Skrining: povišen rizik (genetska mutacija, zračenje grudnog koša, "
        "porodična ili lična anamneza)", "— Skrining: dopunski skrining zbog gustih dojki",
        "— Dijagnostička: palpabilna promena", "— Dijagnostička: iscedak iz bradavice",
        "— Dijagnostička: bol / promene kože ili bradavice", "— Dijagnostička: dodatna obrada posle skrininga "
        "(BI-RADS 0)", "— Dijagnostička: kontrola u kratkom intervalu (posle BI-RADS 3)",
        "— Dijagnostička: korelacija s nalazom druge metode", "— Dijagnostička: procena implantata",
        "— Aktivni karcinom: proširenost bolesti pre lečenja", "— Aktivni karcinom: odgovor na neoadjuvantnu "
        "terapiju", "— Aktivni karcinom: navođenje biopsije / lokalizacija", "— Aktivni karcinom: praćenje posle "
        "lečenja", "Drugo (navesti)"]),
    _f("ind_clinical", "Klinički podaci", "text"),
]
COMPARISON = [
    _f("cmp", "Poređenje s prethodnim pregledom", "radio",
       ["Nema prethodnih pregleda", "Upoređeno s prethodnim", "Prethodni snimci traženi, nisu dostupni"]),
    _f("cmp_date", "Datum i metoda prethodnog pregleda", "text"),
]
ASSESSMENT = [
    _f("cat_final", "Konačna kategorija (ova dojka)", "combo", CATEGORY_LABELS),
]
RECOMMENDATION = [
    _f("rec", "Preporuka", "check",
       ["Redovni skrining", "Kontrola u kratkom intervalu", "Dodatna slikovna obrada",
        "Poređenje s prethodnim snimcima", "Biopsija (tkivna dijagnoza)",
        "Klinička kontrola i konačno lokalno lečenje (BI-RADS 6)", "Drugo (navesti)"]),
    _f("rec_when", "Rok kontrole", "combo", ["6 meseci", "12 meseci", "Navesti"]),
    _f("rec_method", "Metoda dodatne obrade / kontrole", "check",
       ["Mamografija (dopunske projekcije)", "Ultrazvuk", "MR", "CEM"]),
    _f("rec_biopsy", "Vrsta biopsije (ako se preporučuje)", "combo",
       ["Iglena biopsija pod ultrazvukom", "Stereotaksijska / tomosintezom vođena vakuumska biopsija",
        "MR vođena biopsija", "Biopsija limfnog čvora pod ultrazvukom", "Hirurška biopsija"]),
]

QUADRANTS = ["Gornji spoljašnji kvadrant (GSK)", "Gornji unutrašnji kvadrant (GUK)", "Donji spoljašnji kvadrant (DSK)",
             "Donji unutrašnji kvadrant (DUK)", "Gornje centralno (12 h)", "Donje centralno (6 h)",
             "Spoljašnje centralno", "Unutrašnje centralno", "Retroareolarno / centralno", "Aksilarni produžetak",
             "Aksila"]
CLOCKS = [f"{h}{'' if m == 0 else ':30'} h" for h in range(1, 13) for m in (0, 30)]
DEPTHS = ["Prednja trećina", "Srednja trećina", "Zadnja trećina"]
LOCATION = [
    _f("quadrant", "Kvadrant / područje", "combo", QUADRANTS),
    _f("clock", "Položaj na satu", "combo", CLOCKS),
    _f("depth", "Dubina", "radio", DEPTHS),
    _f("nipple_mm", "Udaljenost od bradavice", "mm"),
    _f("size_mm", "Veličina (najveća tri promera)", "mm3"),
    _f("change", "Promena u odnosu na prethodni", "radio", ["Novo", "Povećano", "Stabilno", "Smanjeno", "Nije poređeno"]),
    _f("finding_cat", "Kategorija ovog nalaza", "combo", CATEGORY_LABELS),
]
LOCATION_US_EXTRA = [
    _f("layer", "Sloj tkiva", "radio", ["Koža", "Potkožno masno tkivo", "Žlezdano tkivo", "Retromamarno",
                                        "Pektoralni mišić / zid grudnog koša"]),
]
LN_BASINS = ["Intramamarni", "Aksilarni, nivo I", "Aksilarni, nivo II", "Aksilarni, nivo III (infraklavikularni)",
             "Unutrašnji mamarni (parasternalni)", "Supraklavikularni"]
# a lymph node has its region instead of the clock face, and its own category
LN_LOCATION = [
    _f("size_mm", "Veličina (najveća tri promera)", "mm3"),
    _f("change", "Promena u odnosu na prethodni", "radio", ["Novo", "Povećano", "Stabilno", "Smanjeno", "Nije poređeno"]),
    _f("finding_cat", "Kategorija ovog nalaza", "combo", CATEGORY_LABELS),
]
LYMPH_NODE = [
    _f("ln_basin", "Limfni čvor – regija", "combo", LN_BASINS),
    _f("ln_cortex", "Debljina korteksa", "mm"),
    _f("ln_morph", "Morfologija čvora", "check",
       ["Normalan (masni hilus, korteks ≤ 3 mm)", "Difuzno zadebljan korteks", "Ekscentrično zadebljan korteks",
        "Potisnut / izbrisan masni hilus", "Okrugao oblik"]),
    _f("ln_count", "Broj suspektnih čvorova", "num"),
]
LN_KIND = "Limfni čvor"

# ---------------------------------------------------------------- mammography (also the low-energy images of CEM)
MG_TECHNIQUE = [
    _f("mg_tech", "Tehnika", "check", ["Digitalna mamografija (DM)", "Tomosinteza (DBT)", "Sintetska mamografija (SM)"]),
    _f("mg_views", "Projekcije", "check", ["CC", "MLO", "ML / LM", "Ciljana kompresija", "Uvećanje", "Druge (navesti)"]),
]
MG_COMPOSITION = [
    _f("mg_density", "Gustina dojke", "radio",
       ["A – Dojke su skoro u potpunosti masne", "B – Raštrkane oblasti fibroglandularne gustine",
        "C – Dojke su heterogeno guste, što može prikriti male mase",
        "D – Dojke su izrazito guste, što smanjuje osetljivost mamografije"]),
]
MG_FINDINGS = {
    "Masa": [
        _f("mg_shape", "Oblik", "radio", ["Ovalan", "Lobuliran", "Okrugao", "Nepravilan"]),
        _f("mg_margin", "Ivica", "radio", ["Ograničena (cirkumskriptna)", "Prikrivena", "Nejasna", "Spikulisana"]),
        _f("mg_dens", "Gustina mase", "radio", ["Sadrži mast", "Niska", "Jednaka", "Visoka"]),
    ],
    "Kalcifikacije": [
        _f("mg_calc_benign", "Tipično benigne", "check",
           ["Kožne", "Vaskularne", "Grube", "Velike štapićaste", "Okrugle", "Ivične (rim)", "Slojevite (layering)",
            "Kalcifikovani konci"]),
        _f("mg_calc_susp", "Suspektna morfologija", "radio",
           ["Amorfne", "Grube heterogene", "Fine pleomorfne", "Fine linearne ili fine linearno-granajuće"]),
        _f("mg_calc_dist", "Raspored", "radio", ["Difuzni", "Regionalni", "Grupisani (≤ 20 mm)", "Linearni", "Segmentni"]),
    ],
    "Asimetrija": [
        _f("mg_asym", "Vrsta asimetrije", "radio", ["Asimetrija (jedna projekcija)", "Globalna asimetrija",
                                                    "Fokalna asimetrija"]),
    ],
    "Arhitektonska distorzija": [
        _f("mg_ad", "Arhitektonska distorzija", "radio", ["Bez pridružene mase", "Uz masu / asimetriju"]),
    ],
    "Proširen duktus": [
        _f("mg_duct", "Proširen duktus", "radio", ["Solitarni", "Multipli"]),
    ],
    "Lezija kože": [_f("mg_skin", "Lezija kože", "text")],
    LN_KIND: LYMPH_NODE,
    "Poseban slučaj": [
        _f("mg_special", "Poseban slučaj", "radio", ["Ginekomastija", "Implantat / drugi vid augmentacije",
                                                     "Stanje posle mastektomije"]),
    ],
}
MG_COMMON = [
    _f("mg_assoc", "Pridružene osobine", "check",
       ["Retrakcija kože", "Retrakcija bradavice", "Zadebljanje kože", "Zadebljanje trabekula"]),
    _f("mg_secondary", "Sekundarni nalazi (uz glavni nalaz)", "check",
       ["Arhitektonska distorzija", "Kalcifikacije", "Limfni čvor"]),
]

# ---------------------------------------------------------------- ultrasound
US_TECHNIQUE = [
    _f("us_kind", "Način pregleda", "radio", ["Ručni ultrazvuk", "Automatski ultrazvuk cele dojke (ABUS)"]),
    _f("us_by", "Pregled izveo", "radio", ["Lekar", "Tehničar (lekar tumači)"]),
    _f("us_scope", "Obim", "check", ["Ciljano", "Cela dojka", "Aksila", "Supra/infraklavikularno"]),
]
US_COMPOSITION = [
    _f("us_pattern", "Sastav tkiva – tkivni obrazac", "radio",
       ["Homogen – masni", "Homogen – fibroglandularni", "Heterogen"]),
    _f("us_gtc", "Žlezdana komponenta tkiva (GTC)", "radio", ["Minimalna", "Blaga", "Umerena", "Izražena"]),
]
US_FINDINGS = {
    "Masa": [
        _f("us_shape", "Oblik", "radio", ["Ovalan", "Lobuliran", "Okrugao", "Nepravilan"]),
        _f("us_orient", "Orijentacija", "radio", ["Paralelna", "Neparalelna"]),
        _f("us_margin", "Ivica", "radio", ["Ograničena (cirkumskriptna)", "Neograničena: nejasna",
                                           "Neograničena: uglasta", "Neograničena: mikrolobulisana",
                                           "Neograničena: spikulisana"]),
        _f("us_echo", "Eho obrazac", "radio", ["Anehogen", "Hiperehogen", "Mešovit solidno-cistični", "Heterogen",
                                               "Izoehogen", "Hipoehogen"]),
        _f("us_post", "Zadnje akustične osobine", "radio", ["Bez", "Pojačanje", "Senka"]),
    ],
    "Nemasena lezija": [
        # v2025 ultrasound summary form C (rules audit, 11 Dec 2026): no "diffuse", no "anechoic"; posterior features
        _f("us_nml_dist", "Raspored", "radio", ["Fokalni", "Linearni", "Segmentni", "Regionalni"]),
        _f("us_nml_echo", "Eho obrazac", "radio", ["Hipoehogen", "Heterogen", "Hiperehogen"]),
        _f("us_nml_post", "Zadnje akustične osobine", "radio", ["Bez", "Pojačanje", "Senka"]),
    ],
    "Kalcifikacije": [
        _f("us_calc_size", "Veličina", "radio", ["Makrokalcifikacije", "Mikrokalcifikacije"]),
        _f("us_calc_where", "Položaj", "radio", ["U masi ili nemasenoj leziji", "Van mase / nemasene lezije",
                                                 "Intraduktalne"]),
    ],
    "Poseban slučaj": [
        _f("us_special", "Poseban slučaj", "radio",
           ["Prosta cista", "Grupisane mikrociste", "Komplikovana cista", "Masa u koži ili na koži", "Strano telo",
            "Implantat", "Postoperativne promene (uklj. kolekcije)", "Masna nekroza", "Posttraumatske promene",
            "Apsces", "Vaskularna anomalija"]),
    ],
    LN_KIND: LYMPH_NODE,
}
US_COMMON = [
    _f("us_assoc", "Pridružene osobine", "check",
       ["Ehogena pseudokapsula", "Ehogeni obod (rind)", "Arhitektonska distorzija", "Promene duktusa",
        "Zadebljanje kože", "Retrakcija kože", "Edem"]),
    _f("us_vasc", "Vaskularizacija", "radio", ["Avaskularno", "Unutrašnja", "Periferna"]),
    _f("us_elast", "Elastičnost", "radio", ["Meko", "Srednje", "Tvrdo", "Nije rađeno"]),
]

# ---------------------------------------------------------------- MRI
MR_TECHNIQUE = [
    _f("mr_field", "Jačina polja", "radio", ["1,5 T", "3 T"]),
    _f("mr_protocol", "Protokol", "radio", ["Potpuni", "Skraćeni (abbreviated)"]),
    _f("mr_seq", "Sekvence", "check", ["T1 pre kontrasta", "T2", "Dinamske T1 posle kontrasta", "Difuzija (DWI)",
                                       "Implantatni protokol"]),
    _f("mr_contrast", "Kontrast (naziv, doza)", "text"),
]
MR_COMPOSITION = [
    _f("mr_fgt", "Količina fibroglandularnog tkiva (FGT)", "radio",
       ["A – Skoro u potpunosti masno", "B – Raštrkano fibroglandularno tkivo", "C – Heterogeno fibroglandularno",
        "D – Izrazito fibroglandularno"]),
    _f("mr_bpe", "Pozadinsko pojačanje parenhima (BPE)", "radio",
       ["Minimalno (uključuje bez pojačanja)", "Blago", "Umereno", "Izraženo"]),
    _f("mr_bpe_sym", "Simetrija BPE", "radio", ["Simetrično", "Asimetrično"]),
]
MR_FINDINGS = {
    "Masa": [
        _f("mr_shape", "Oblik", "radio", ["Ovalan", "Lobuliran", "Okrugao", "Nepravilan"]),
        _f("mr_margin", "Ivica", "radio", ["Ograničena (cirkumskriptna)", "Neograničena: nejasna",
                                           "Neograničena: spikulisana"]),
        _f("mr_int", "Unutrašnje pojačanje", "radio", ["Homogeno", "Heterogeno", "Debeo prstenast obod",
                                                       "Tamne unutrašnje septe"]),
        _f("mr_t2", "T2 signal", "radio", ["Hiperintenzivan", "Nije hiperintenzivan"]),
    ],
    "Nemaseno pojačanje (NME)": [
        _f("mr_nme_dist", "Raspored", "radio", ["Fokalni", "Linearni", "Segmentni", "Regionalni", "Difuzni"]),
        _f("mr_nme_int", "Unutrašnji obrazac", "radio", ["Homogen", "Heterogen", "Zrnast (clumped)",
                                                         "Grupisani prstenovi (clustered ring)"]),
    ],
    "Ostali tipično benigni nalaz": [
        _f("mr_other", "Nalaz", "radio",
           ["Visok T1 signal duktusa", "Cista", "Postoperativna kolekcija (hematom / serom)",
            "Zadebljanje kože i trabekula posle terapije", "Masa bez pojačanja", "Odsustvo signala (klips, strano "
            "telo)", "Masna nekroza", "Hamartom", "Lezija kože s pojačanjem"]),
    ],
    LN_KIND: LYMPH_NODE,
    "Implantat": [
        _f("mr_impl_mat", "Materijal i lumen", "combo", ["Fiziološki rastvor", "Silikon", "Drugo", "Jedan lumen",
                                                         "Dvostruki lumen"]),
        _f("mr_impl_pos", "Položaj", "radio", ["Prepektoralni", "Retropektoralni"]),     # v2025 MRI form J
        _f("mr_impl_intra", "Intrakapsularni znaci", "check",
           ["Radijalni nabori", "Subkapsularna linija", "Znak ključaonice", "Znak lingvine", "Kapljice vode"]),
        _f("mr_impl_extra", "Ekstrakapsularni silikon", "check", ["U dojci", "U limfnim čvorovima"]),
        _f("mr_impl_fluid", "Tečnost oko implantata / ispupčenje", "check", ["Tečnost oko implantata",
                                                                             "Fokalno ispupčenje"]),
    ],
}
MR_COMMON = [
    _f("mr_kin_early", "Kinetika – rana faza", "radio", ["Spora", "Srednja", "Brza"]),
    _f("mr_kin_late", "Kinetika – kasna faza", "radio", ["Perzistentna", "Plato", "Ispiranje (washout)"]),
    _f("mr_assoc", "Pridružene osobine", "check",
       ["Retrakcija bradavice", "Zahvatanje bradavice", "Retrakcija kože", "Zadebljanje kože", "Zahvatanje kože",
        "Zahvatanje pektoralnog mišića", "Zahvatanje zida grudnog koša", "Peritumorski edem"]),
]


@dataclass(frozen=True)
class Modality:
    key: str
    label: str
    title: str                 # the first word of the report's heading
    composition_title: str
    technique: list
    composition: list
    findings: dict
    common: list
    required_composition: tuple


MODALITIES = {
    "mg": Modality("mg", "Mamografija", "MAMOGRAFIJA", "Gustina dojke", MG_TECHNIQUE, MG_COMPOSITION, MG_FINDINGS,
                   MG_COMMON, ("mg_density",)),
    "us": Modality("us", "Ultrazvuk", "ULTRAZVUK", "Sastav tkiva", US_TECHNIQUE, US_COMPOSITION, US_FINDINGS,
                   US_COMMON, ("us_pattern",)),
    "mr": Modality("mr", "MR dojki", "MR", "FGT i BPE", MR_TECHNIQUE, MR_COMPOSITION, MR_FINDINGS, MR_COMMON,
                   ("mr_fgt", "mr_bpe")),
}
LATER_MODALITIES = {"cem": "CEM"}     # contrast-enhanced mammography: shown greyed, comes later
SIDES = {"R": "Desna", "L": "Leva"}
SIDE_GENITIVE = {"R": "DESNE", "L": "LEVE"}
SIDE_ADVERB = {"R": "desno", "L": "levo"}
STATUS_LABELS = {"draft": "nacrt", "final": "finalizovan"}
SECTION_TITLES = ("1. Indikacija", "2. Poređenje", "3. Tehnika", "4. ", "5. Nalazi", "6. Procena", "7. Preporuka")


def _cats_for(fields: list, modality: str) -> list:
    """The fields with the category combos (finding_cat, cat_final) offering only this method's categories."""
    opts = tuple(category_labels(modality))
    return [Field(f.key, f.label, f.kind, opts) if f.key in ("finding_cat", "cat_final") else f for f in fields]


def sections(modality: str) -> list[tuple[str, str, list]]:
    """The report's sections except the findings: (key, title, fields)."""
    m = MODALITIES[modality]
    return [("indication", "1. Indikacija", INDICATION), ("comparison", "2. Poređenje", COMPARISON),
            ("technique", "3. Tehnika", m.technique), ("composition", f"4. {m.composition_title}", m.composition),
            ("assessment", "6. Procena (konačna kategorija = najsuspektniji nalaz u ovoj dojci)",
             _cats_for(ASSESSMENT, modality)),
            ("management", "7. Preporuka", RECOMMENDATION)]


def finding_kinds(modality: str) -> list[str]:
    return list(MODALITIES[modality].findings)


def finding_fields(modality: str, kind: str) -> tuple[list, list, list]:
    """(location and size, description of the kind, associated features) of one finding."""
    m = MODALITIES[modality]
    desc = m.findings.get(kind, [])
    if kind == LN_KIND:
        return _cats_for(LN_LOCATION, modality), desc, []
    loc = LOCATION + (LOCATION_US_EXTRA if modality == "us" else [])
    return _cats_for(loc, modality), desc, m.common


def all_fields(modality: str) -> dict[str, Field]:
    out = {}
    for _k, _t, fields in sections(modality):
        out.update({f.key: f for f in fields})
    return out


# ------------------------------------------------------------------------------------------------ small rules
class ImagingError(Exception):
    pass


PATIENT_ID_RULE = "ID pacijenta je broj od 1 do 999999 (isti u patologiji, radiologiji i BirPIS-u)."


def patient_id(text) -> str:
    """The hospital patient ID: digits only, 1 to 999999 (leading zeros are dropped). Raises ImagingError."""
    s = str(text or "").strip()
    if not re.fullmatch(r"\d{1,6}", s) or int(s) == 0:
        raise ImagingError(PATIENT_ID_RULE)
    return str(int(s))


def valid_patient_id(text) -> bool:
    try:
        patient_id(text)
        return True
    except ImagingError:
        return False


def clock_hours(label: str | None) -> float | None:
    """'10:30 h' -> 10.5; None when not set."""
    m = re.fullmatch(r"\s*(\d{1,2})(?::(\d{2}))?\s*h?\s*", label or "")
    if not m:
        return None
    h = int(m.group(1)) + (int(m.group(2) or 0) / 60)
    return h if 1 <= h < 13 else None


def clock_label(hours: float) -> str:
    """The nearest half hour on the clock face: 10.4 -> '10:30 h', 0.1 -> '12 h'."""
    half = round(hours * 2) % 24
    h, m = divmod(half, 2)
    h = h or 12
    return f"{h}{':30' if m else ''} h"


def quadrant_for(side: str, hours: float | None, mm: float | None = None) -> str | None:
    """The quadrant of a point given by the clock face (as the radiologist faces the patient) and the distance from
    the nipple. The outer (lateral) half of the right breast is 6 to 12 h through 9, of the left 12 to 6 h
    through 3."""
    if hours is None:
        return None
    if mm is not None and mm < 10:
        return "Retroareolarno / centralno"
    h = hours % 12
    if h == 0:
        return "Gornje centralno (12 h)"
    if h == 6:
        return "Donje centralno (6 h)"
    outer_clock = 9 if side == "R" else 3
    if h == outer_clock:
        return "Spoljašnje centralno"
    if h == (3 if side == "R" else 9):
        return "Unutrašnje centralno"
    upper = h > 9 or h < 3
    lateral = (6 < h < 12) if side == "R" else (0 < h < 6)
    if upper:
        return QUADRANTS[0] if lateral else QUADRANTS[1]
    return QUADRANTS[2] if lateral else QUADRANTS[3]


_MARKERS = {"Masa": "mass", "Kalcifikacije": "calc", "Nemasena lezija": "nme", "Nemaseno pojačanje (NME)": "nme",
            "Asimetrija": "asym", "Arhitektonska distorzija": "asym", LN_KIND: "ln"}


def marker_kind(kind: str) -> str:
    """The shape on the diagram: mass (circle), calc (dots), nme (hatched), asym (triangle), ln (ellipse)."""
    return _MARKERS.get(kind, "mass")


BASIN_ZONES = {"Aksilarni, nivo I": "I", "Aksilarni, nivo II": "II", "Aksilarni, nivo III (infraklavikularni)": "III",
               "Supraklavikularni": "SC", "Unutrašnji mamarni (parasternalni)": "IM", "Intramamarni": "intra"}


_NUMBER_RE = re.compile(r"[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)")      # NUM1: ASCII digits only, never „١٢” or „１２”
MAX_MM = 999.0                  # the longest length the size fields take (the same 999 their entry boxes allowed)
SIZE_RULE = "upišite broj veći od 0, najviše 999 mm (npr. 12 ili 12,5)"


def number(text) -> float | None:
    """A plain decimal number („12”, „12,5”, „-3”); None for anything else, „nan”, „inf”, „1e3” and digits of other
    scripts included (C44, NUM1)."""
    if text is None or isinstance(text, bool):
        return None
    t = str(text).replace(",", ".").strip()
    if not _NUMBER_RE.fullmatch(t):
        return None
    return float(t)


def size_mm(text) -> float | None:
    """A length in mm the rules may use: a plain number above 0 and at most MAX_MM; None otherwise (C44)."""
    v = number(text)
    return v if v is not None and 0 < v <= MAX_MM else None


def bad_size(value) -> bool:
    """True when something is typed in a size field (one value or the three diameters) that is not a size."""
    parts = value if isinstance(value, (list, tuple)) else [value]
    return any(p is not None and str(p).strip() != "" and size_mm(p) is None for p in parts)


def mm_fields(*groups) -> dict[str, str]:
    """{key: label} of the size fields (kind "mm" or "mm3") among field lists or {key: field} maps."""
    out: dict[str, str] = {}
    for g in groups:
        for f in (g.values() if isinstance(g, dict) else g):
            if getattr(f, "kind", "") in ("mm", "mm3"):
                out.setdefault(f.key, f.label)
    return out


def size_gaps(report: dict, mm: dict[str, str], items: tuple = ()) -> list[tuple[str, str]]:
    """C44: one gap per size field holding something that is not a size (zero, negative, „nan”, letters...).
    items: (list key, key prefix, Serbian word) of the report's numbered items, e.g. ("findings", "f", "Nalaz")."""
    out = []
    a = report.get("answers") or {}
    for k, label in mm.items():
        if bad_size(a.get(k)):
            out.append((k, f"{label}: {SIZE_RULE}"))
    for list_key, prefix, word in items:
        for it in report.get(list_key) or []:
            v, n = it.get("values") or {}, it.get("n")
            for k, label in mm.items():
                if bad_size(v.get(k)):
                    out.append((f"{prefix}{n}.{k}", f"{word} {n}: {label[:1].lower()}{label[1:]}: {SIZE_RULE}"))
    return out


def _filled(v) -> bool:
    if isinstance(v, (list, tuple)):
        return any(str(x).strip() for x in v)
    return v is not None and str(v).strip() != ""


def map_point(report: dict, finding: dict) -> dict | None:
    """What the diagram draws for a finding: {n, kind, cat, clock, mm, depth, basin}; None when it has no place."""
    v = finding.get("values") or {}
    kind = marker_kind(finding.get("kind", ""))
    cat = cat_key(v.get("finding_cat"))
    if kind == "ln":
        basin = BASIN_ZONES.get(v.get("ln_basin") or "")
        if basin is None:
            return None
        out = {"n": finding.get("n"), "kind": kind, "cat": cat, "basin": basin}
        h = clock_hours(v.get("clock")) if basin == "intra" else None
        if h is not None:                        # TH2: an intramammary node is drawn on the breast, at its clock
            mm = number(v.get("nipple_mm"))
            out.update(clock=h, mm=40.0 if mm is None else mm)
        return out
    h = clock_hours(v.get("clock"))
    if h is None:
        return None
    mm = number(v.get("nipple_mm"))
    depth = DEPTHS.index(v["depth"]) if v.get("depth") in DEPTHS else None
    return {"n": finding.get("n"), "kind": kind, "cat": cat, "clock": h, "mm": 40.0 if mm is None else mm,
            "depth": depth, "basin": None}


# ------------------------------------------------------------------------------------------------ a report
def blank(patient: str = "", modality: str = "us", side: str = "R", exam_date: str | None = None,
          radiologist: str = "") -> dict:
    return {"id": None, "patient_id": patient, "modality": modality, "side": side, "axilla": False,
            "exam_date": exam_date or date.today().isoformat(), "radiologist": radiologist, "status": "draft",
            "category": None, "answers": {}, "comments": {}, "findings": [], "no_findings": False,
            "report_text": None, "pair_id": None, "version": 0}


def new_finding(n: int, kind: str = "Masa") -> dict:
    return {"n": n, "kind": kind, "values": {}, "comments": {}}


def renumber(findings: list[dict]) -> list[dict]:
    for i, f in enumerate(findings, 1):
        f["n"] = i
    return findings


def most_suspicious(report: dict) -> str | None:
    """The highest category among the findings (0 and nothing chosen left out)."""
    best = None
    for f in report.get("findings") or []:
        k = cat_key((f.get("values") or {}).get("finding_cat"))
        if k in CAT_RANK and (best is None or CAT_RANK[k] > CAT_RANK[best]):
            best = k
    return best


def missing(report: dict) -> list[tuple[str, str]]:
    """What must be filled before the report is finalized: (field key or 'f<n>.<key>', text)."""
    out = []
    a = report.get("answers") or {}
    if not valid_patient_id(report.get("patient_id")):
        out.append(("patient_id", "ID pacijenta (broj od 1 do 999999)"))
    try:
        date.fromisoformat(report.get("exam_date") or "")
    except ValueError:
        out.append(("exam_date", "Datum pregleda"))
    m = MODALITIES.get(report.get("modality"))
    if m is None:
        return out + [("modality", "Metoda pregleda")]
    if report.get("side") not in SIDES:
        out.append(("side", "Strana (desna ili leva dojka)"))
    if not _filled(a.get("ind_kind")):
        out.append(("ind_kind", "Indikacija (vrsta)"))
    if not _filled(a.get("cmp")):
        out.append(("cmp", "Poređenje s prethodnim pregledom"))
    fields = all_fields(m.key)
    for k in m.required_composition:
        if not _filled(a.get(k)):
            out.append((k, fields[k].label))
    findings = report.get("findings") or []
    if not findings and not report.get("no_findings"):
        out.append(("findings", "Nalazi: dodajte nalaz ili označite „Bez značajnih nalaza”"))
    for f in findings:
        v, n = f.get("values") or {}, f.get("n")
        if f.get("kind") not in m.findings:
            out.append((f"f{n}.kind", f"Nalaz {n}: vrsta nalaza"))
            continue
        if f["kind"] == LN_KIND:
            if not _filled(v.get("ln_basin")):
                out.append((f"f{n}.ln_basin", f"Nalaz {n}: regija limfnog čvora"))
        elif not _filled(v.get("clock")) and not _filled(v.get("quadrant")):
            out.append((f"f{n}.clock", f"Nalaz {n}: položaj (sat ili kvadrant)"))
        if not _filled(v.get("finding_cat")):
            out.append((f"f{n}.finding_cat", f"Nalaz {n}: kategorija ovog nalaza"))
    allowed = {cat_key(x) for x in category_labels(m.key)}
    for f in findings:
        k = cat_key((f.get("values") or {}).get("finding_cat"))
        if k is not None and k not in allowed:
            out.append((f"f{f.get('n')}.finding_cat", f"Nalaz {f.get('n')}: kategorija {k} ne postoji za ovu metodu"))
    final = cat_key(a.get("cat_final"))
    if final is not None and final not in allowed:
        out.append(("cat_final", f"Konačna kategorija {final} ne postoji za ovu metodu (MR: samo 4)"))
    if final is None:
        out.append(("cat_final", "Konačna kategorija (ova dojka)"))
    else:
        top = most_suspicious(report)
        if final in CAT_RANK and final != "6" and top is not None and CAT_RANK[top] > CAT_RANK[final]:
            out.append(("cat_final", f"Konačna kategorija je niža od najsuspektnijeg nalaza (BI-RADS {top})"))
        if report.get("no_findings") and not findings and final not in ("1", "0b"):
            out.append(("cat_final", "Bez značajnih nalaza: konačna kategorija je 1"))
    if not _filled(a.get("rec")):
        out.append(("rec", "Preporuka"))
    mm = mm_fields(*(g for kind in m.findings for g in finding_fields(m.key, kind)), fields)
    return out + size_gaps(report, mm, (("findings", "f", "Nalaz"),))


# Bojan 12 Dec 2026 (card): warn, never block, when the recommendation does not match the final category
# (BI-RADS: "assessment categories are designed to be concordant with specific management recommendations";
# v2025 forms: 0 additional imaging / prior images, 1-2 routine screening, 3 short-interval follow-up,
# 4-5 tissue diagnosis, 6 clinical follow-up and definitive local therapy)
CONCORDANT = {"0a": "Dodatna slikovna obrada", "0b": "Poređenje s prethodnim snimcima", "1": "Redovni skrining",
              "2": "Redovni skrining", "3": "Kontrola u kratkom intervalu", "4": "Biopsija (tkivna dijagnoza)",
              "4A": "Biopsija (tkivna dijagnoza)", "4B": "Biopsija (tkivna dijagnoza)",
              "4C": "Biopsija (tkivna dijagnoza)", "5": "Biopsija (tkivna dijagnoza)",
              "6": "Klinička kontrola i konačno lokalno lečenje (BI-RADS 6)"}


def warnings(report: dict) -> list[tuple[str, str]]:
    """[(field key, Serbian text)] worth a look before signing, which never stop the signature."""
    a = report.get("answers") or {}
    final = cat_key(a.get("cat_final"))
    rec = [x for x in (a.get("rec") or []) if x]
    want = CONCORDANT.get(final or "")
    if not want or not rec or want in rec:
        return []
    return [("rec", f"Upozorenje: za BI-RADS {cat_short(final)} preporuka po ACR je „{want}”")]


# ------------------------------------------------------------------------------------------------ the report text
# how a field is named inside a sentence of the report, where its form label is too long
SAY = {"rec_biopsy": "vrsta biopsije", "rec_method": "metoda", "mg_secondary": "sekundarni nalazi",
       "cat_final": "konačna kategorija", "us_pattern": "tkivni obrazac", "ln_count": "broj suspektnih čvorova"}


def _lc(s: str) -> str:
    """A word inside a sentence: 'Nepravilan' -> 'nepravilan'; 'CC', 'T2', 'A – …', 'MLO' stay as they are."""
    s = str(s or "")
    return s[0].lower() + s[1:] if len(s) > 1 and s[0].isupper() and s[1].islower() else s


def _value(field: Field, v) -> str:
    if field.kind == "check":
        return ", ".join(_lc(x) for x in (v or []) if x)
    if field.kind in ("radio", "combo"):
        return _lc(str(v or "").strip())
    if field.kind == "mm":
        return f"{v} mm" if _filled(v) else ""
    if field.kind == "mm3":
        dims = [str(x).strip() for x in (v or []) if str(x).strip()]
        return f"{' × '.join(dims)} mm" if dims else ""
    if field.kind == "num":
        return str(v) if v not in (None, "", 0) else ""
    return str(v or "").strip()


def _with_comment(text: str, comment: str | None) -> str:
    c = (comment or "").strip()
    if not c:
        return text
    return f"{text} ({c})" if text else f"({c})"


def _pairs(fields, values: dict, comments: dict, skip=(), title: str = "") -> list[str]:
    """'label: value (comment)' for every field with something in it; a label that only repeats the title of its
    section (Tehnika: tehnika: …) is left out."""
    out = []
    for f in fields:
        if f.key in skip:
            continue
        val = _value(f, values.get(f.key))
        com = comments.get(f.key)
        if not val and not (com or "").strip():
            continue
        label = SAY.get(f.key) or _lc(f.label)
        if title and label.lower().startswith(title.lower()):
            label = label[len(title):].lstrip(" –-:")
        out.append(f"{label}: {_with_comment(val, com)}" if label else _with_comment(val, com))
    return out


def _short_quadrant(q: str) -> str:
    m = re.search(r"\(([A-ZČĆŠĐŽ]{3})\)", q or "")
    return m.group(1) if m else (q or "").lower()


def finding_text(report: dict, f: dict) -> str:
    """One finding as a sentence: „Nalaz 1 – masa, desno, 10 h, GSK, 30 mm od bradavice, srednja trećina,
    14 × 11 × 12 mm: oblik: nepravilan; … Novo. BI-RADS 4C.”"""
    m = MODALITIES[report["modality"]]
    v, c = f.get("values") or {}, f.get("comments") or {}
    kind = f.get("kind") or ""
    where = [kind.lower()]
    if kind == LN_KIND:
        if _filled(v.get("ln_basin")):
            where.append(_with_comment(_lc(v["ln_basin"]), c.get("ln_basin")))
    else:
        where.append(SIDE_ADVERB.get(report.get("side"), ""))
        if _filled(v.get("clock")):
            where.append(_with_comment(v["clock"], c.get("clock")))
        if _filled(v.get("quadrant")):
            where.append(_with_comment(_short_quadrant(v["quadrant"]), c.get("quadrant")))
        if _filled(v.get("nipple_mm")):
            where.append(_with_comment(f"{v['nipple_mm']} mm od bradavice", c.get("nipple_mm")))
        if _filled(v.get("depth")):
            where.append(_with_comment(_lc(v["depth"]), c.get("depth")))
        if _filled(v.get("layer")):
            where.append(_with_comment(_lc(v["layer"]), c.get("layer")))
    size = _value(LOCATION[4], v.get("size_mm"))
    if size or (c.get("size_mm") or "").strip():
        where.append(_with_comment(size, c.get("size_mm")))
    loc, desc, common = finding_fields(m.key, kind)
    parts = _pairs(desc, v, c, skip=("ln_basin",), title=kind) + _pairs(common, v, c)
    text = f"Nalaz {f.get('n')} – " + ", ".join(w for w in where if w)
    if parts:
        text += ": " + "; ".join(parts)
    text += "."
    if _filled(v.get("change")):
        text += " " + _with_comment(v["change"], c.get("change")).rstrip(".") + "."
    k = cat_key(v.get("finding_cat"))
    if k:
        text += " " + _with_comment(f"BI-RADS {cat_short(k)}", c.get("finding_cat")) + "."
    return text


def heading(report: dict) -> str:
    m = MODALITIES.get(report.get("modality"))
    side = SIDE_GENITIVE.get(report.get("side"), "")
    return (f"{m.title if m else ''} {side} DOJKE" + (" I AKSILE" if report.get("axilla") else "")
            + f" – {EDITION}").strip()


def date_label(iso: str | None) -> str:
    try:
        return f"{date.fromisoformat(iso or ''):%d.%m.%Y}."
    except ValueError:
        return iso or ""


def _body(report: dict) -> list[str]:
    m = MODALITIES[report["modality"]]
    a, c = report.get("answers") or {}, report.get("comments") or {}
    lines = []
    ind = a.get("ind_kind") or ""
    sub = re.sub(r"^—\s*[^:]+:\s*", "", a.get("ind_sub") or "")
    ind_text = _with_comment(ind, c.get("ind_kind"))
    if sub:
        ind_text += (" – " if ind_text else "") + _with_comment(sub.lower() if ind else sub, c.get("ind_sub"))
    ind_text = ind_text + "." if ind_text else ""
    if _filled(a.get("ind_clinical")) or (c.get("ind_clinical") or "").strip():
        ind_text += " " + _with_comment(a.get("ind_clinical") or "", c.get("ind_clinical")).strip()
    if ind_text.strip():
        lines.append(f"Indikacija: {ind_text.strip()}")
    cmp = _with_comment(a.get("cmp") or "", c.get("cmp"))     # the first word of a sentence: as it is
    if _filled(a.get("cmp_date")):
        cmp += f" ({_with_comment(a['cmp_date'], c.get('cmp_date'))})" if cmp else a["cmp_date"]
    if cmp.strip():
        lines.append(f"Poređenje: {cmp.strip()}.")
    tech = "; ".join(_pairs(m.technique, a, c, title="Tehnika"))
    if tech:
        lines.append(f"Tehnika: {tech}.")
    comp = "; ".join(_pairs(m.composition, a, c, title=m.composition_title))
    if comp:
        lines.append(f"{m.composition_title}: {comp}.")
    lines.append("")
    findings = report.get("findings") or []
    if findings:
        lines += [finding_text(report, f) for f in findings]
    elif report.get("no_findings"):
        lines.append("Bez značajnih nalaza.")
    lines.append("")
    final = cat_key(a.get("cat_final"))
    if final:
        # never the likelihood of malignancy on the report (Bojan 9 Dec 2026); the screen keeps it
        label = re.sub(r"\s*\([^)]*%[^)]*\)", "", dict(CATEGORIES)[final].split(" – ", 1)[1])
        lines.append(f"PROCENA: {_with_comment(f'BI-RADS {cat_short(final)} – {label}', c.get('cat_final'))}.")
    rec = _pairs(RECOMMENDATION, a, c, title="Preporuka")
    if rec:
        text = "; ".join(rec)
        lines.append("PREPORUKA: " + text[0].upper() + text[1:] + ".")
    if report.get("pair_id"):
        other = "Leva" if report.get("side") == "R" else "Desna"
        lines.append(f"({other} dojka: zaseban izveštaj.)")
    return lines


def report_text(report: dict, names: dict | None = None) -> str:
    """The report as plain text (shown, copied, stored at the signature). names: username -> display name."""
    names = names or {}
    if report.get("modality") not in MODALITIES:
        return ""
    rad = report.get("finalized_by") or report.get("radiologist") or ""
    head = [heading(report),
            f"ID pacijenta: {report.get('patient_id') or '—'}      Datum pregleda: {date_label(report.get('exam_date'))}",
            f"Radiolog: {names.get(rad, rad) or '—'}", ""]
    text = "\n".join(head + _body(report)).rstrip() + "\n"
    if report.get("status") == "final" and report.get("finalized_at"):
        at = datetime.fromisoformat(report["finalized_at"])
        text += f"\nElektronski potpisao: {names.get(rad, rad)}, {at:%d.%m.%Y. %H:%M}\n"
    return text


def report_html(report: dict, names: dict | None = None) -> str:
    """The page for the printer and the PDF: black on white, like every printed page of the program."""
    text = report.get("report_text") if report.get("status") == "final" and report.get("report_text") \
        else report_text(report, names)
    lines = text.splitlines()
    title, rest = (lines[0], lines[1:]) if lines else ("", [])
    draft = "" if report.get("status") == "final" else "<p><b>NACRT – izveštaj nije potpisan</b></p>"
    body = "".join(f"<p>{escape(x)}</p>" if x.strip() else "<p>&nbsp;</p>" for x in rest)
    return (f"<html><body><p>Centar za imidžing dijagnostiku</p><h3>{escape(title)}</h3>{draft}{body}"
            "</body></html>")


# ------------------------------------------------------------------------------------------------ the database
SCHEMA = """
CREATE TABLE IF NOT EXISTS imaging_reports (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id   TEXT NOT NULL,                 -- hospital patient ID, 1-999999 (never a name)
    modality     TEXT NOT NULL,                 -- mg | us | mr  (MODALITIES)
    side         TEXT NOT NULL,                 -- R | L: one report is one breast
    axilla       INTEGER NOT NULL DEFAULT 0,    -- the axilla was examined with it
    exam_date    TEXT NOT NULL,                 -- ISO date of the examination
    radiologist  TEXT,                          -- username of the radiologist reporting it
    status       TEXT NOT NULL DEFAULT 'draft', -- draft | final
    category     TEXT,                          -- final BI-RADS category of this breast (CATEGORIES key)
    data         TEXT NOT NULL,                 -- JSON: answers, comments, findings, no_findings
    report_text  TEXT,                          -- the signed text
    pair_id      INTEGER,                       -- the other breast of the same examination
    created_by   TEXT, created_at TEXT, updated_by TEXT, updated_at TEXT,
    finalized_by TEXT, finalized_at TEXT,
    version      INTEGER NOT NULL DEFAULT 1     -- every save adds one (a save over a newer version is refused)
);
CREATE INDEX IF NOT EXISTS imaging_reports_patient ON imaging_reports (patient_id);
CREATE INDEX IF NOT EXISTS imaging_reports_date ON imaging_reports (exam_date);
CREATE INDEX IF NOT EXISTS imaging_reports_updated ON imaging_reports (updated_at);  -- stamp(): MAX without a scan
CREATE TABLE IF NOT EXISTS imaging_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL,
    at        TEXT NOT NULL,
    user      TEXT,
    action    TEXT NOT NULL,                    -- created | saved | finalized | reopened | paired
    reason    TEXT,
    snapshot  TEXT                              -- the report as it was after the action (JSON)
);
CREATE INDEX IF NOT EXISTS imaging_log_report ON imaging_log (report_id);
"""
REOPEN_DAYS = 3


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def may_edit(user) -> bool:
    return user is None or user.can("imaging")


def may_reopen(user, report: dict, now: datetime | None = None) -> bool:
    """„Izmeni izveštaj” of a signed report: the administrator always; the radiologist who signed it, up to
    REOPEN_DAYS days after the signature (as the pathologist's own report)."""
    if report.get("status") != "final":
        return False
    if user is None or user.can("imaging_reopen"):
        return True
    if not user.can("imaging_reopen_own") or report.get("finalized_by") != user.username:
        return False
    try:
        limit = datetime.fromisoformat(report.get("finalized_at") or "") + timedelta(days=REOPEN_DAYS)
    except ValueError:
        return False
    return (now or datetime.now()) <= limit


class ConflictError(ImagingError):
    """Someone saved the report since it was opened."""


class ImagingStore:
    def __init__(self, conn):
        self.conn = conn
        from .order_reception import run_schema     # RO3: never commits a reception half-way
        run_schema(conn, SCHEMA, "imaging_log")

    # ---------------------------------------------------------------- reading
    def _row(self, r) -> dict | None:
        if r is None:
            return None
        d = dict(r)
        try:
            data = json.loads(d.pop("data") or "{}")
        except ValueError:
            data = {}
        d["axilla"] = bool(d.get("axilla"))
        d["answers"] = data.get("answers") or {}
        d["comments"] = data.get("comments") or {}
        d["findings"] = data.get("findings") or []
        d["no_findings"] = bool(data.get("no_findings"))
        return d

    def get(self, report_id: int) -> dict | None:
        return self._row(self.conn.execute("SELECT * FROM imaging_reports WHERE id=?", (report_id,)).fetchone())

    def list(self, search: str = "", limit: int = 300) -> list[dict]:
        """The newest examinations first; search = a patient ID (or its start)."""
        s = re.sub(r"\D", "", search or "")
        sql = ("SELECT id, patient_id, modality, side, exam_date, status, category, radiologist, pair_id, "
               "updated_at FROM imaging_reports")
        args: list = []
        if s:
            sql += " WHERE patient_id LIKE ?"
            args.append(f"{int(s)}%" if s.strip("0") else s + "%")
        sql += " ORDER BY exam_date DESC, id DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self.conn.execute(sql, args)]

    def of_patient(self, patient: str) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM imaging_reports WHERE patient_id=? ORDER BY exam_date DESC, id DESC",
                                 (patient_id(patient),))
        return [self._row(r) for r in rows]

    def stamp(self) -> tuple:
        """Something changed in the centre (for the list's refresh): a cheap read."""
        return tuple(self.conn.execute("SELECT COUNT(*), MAX(updated_at), MAX(id) FROM imaging_reports").fetchone())

    def log(self, report_id: int) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT at, user, action, reason FROM imaging_log WHERE report_id=? ORDER BY id", (report_id,))]

    # ---------------------------------------------------------------- writing
    @staticmethod
    def _data(report: dict) -> str:
        return json.dumps({"answers": report.get("answers") or {}, "comments": report.get("comments") or {},
                           "findings": renumber(list(report.get("findings") or [])),
                           "no_findings": bool(report.get("no_findings"))}, ensure_ascii=False)

    def _log(self, report_id: int, user, action: str, reason: str | None = None) -> None:
        snap = self.get(report_id)
        self.conn.execute("INSERT INTO imaging_log (report_id, at, user, action, reason, snapshot) VALUES (?,?,?,?,?,?)",
                          (report_id, _now(), getattr(user, "username", None), action, reason,
                           json.dumps(snap, ensure_ascii=False, default=str)))

    @staticmethod
    def _check(report: dict) -> tuple[str, str, str, str]:
        pid = patient_id(report.get("patient_id"))
        if report.get("modality") not in MODALITIES:
            raise ImagingError("Izaberite metodu pregleda (mamografija, ultrazvuk ili MR).")
        if report.get("side") not in SIDES:
            raise ImagingError("Izaberite stranu: jedan izveštaj je jedna dojka.")
        try:
            day = date.fromisoformat(report.get("exam_date") or "").isoformat()
        except ValueError:
            raise ImagingError("Unesite datum pregleda.") from None
        return pid, report["modality"], report["side"], day

    def _changed(self, rid: int) -> str:
        """Why a save over the version that was opened was refused (C42): signed, deleted or saved by someone else."""
        old = self.get(rid)
        if old is None:
            return "Izveštaj više ne postoji."
        if old["status"] == "final":
            return "Izveštaj je u međuvremenu potpisan – izmene nisu sačuvane."
        return (f"Izveštaj je u međuvremenu sačuvao {old.get('updated_by') or 'drugi korisnik'} "
                f"({old.get('updated_at') or ''}) – vaše izmene nisu sačuvane.")

    def save(self, report: dict, user=None) -> dict:
        """A draft: new (id None) or over the version that was opened. Returns the stored report."""
        if not may_edit(user):
            raise ImagingError("BI-RADS izveštaje piše radiolog (ili administrator).")
        pid, modality, side, day = self._check(report)
        cat = cat_key((report.get("answers") or {}).get("cat_final"))
        now, who = _now(), getattr(user, "username", None)
        with self.conn:
            if report.get("id") is None:
                cur = self.conn.execute(
                    "INSERT INTO imaging_reports (patient_id, modality, side, axilla, exam_date, radiologist, status,"
                    " category, data, pair_id, created_by, created_at, updated_by, updated_at, version)"
                    " VALUES (?,?,?,?,?,?,'draft',?,?,?,?,?,?,?,1)",
                    (pid, modality, side, int(bool(report.get("axilla"))), day, report.get("radiologist") or who,
                     cat, self._data(report), report.get("pair_id"), who, now, who, now))
                rid = cur.lastrowid
                self._log(rid, user, "created")
            else:
                rid = report["id"]
                old = self.get(rid)
                if old is None:
                    raise ImagingError("Izveštaj više ne postoji.")
                if old["status"] == "final":
                    raise ConflictError("Izveštaj je u međuvremenu potpisan – izmene nisu sačuvane.")
                if old["version"] != report.get("version"):
                    raise ConflictError(f"Izveštaj je u međuvremenu sačuvao {old.get('updated_by') or 'drugi korisnik'}"
                                        f" ({old.get('updated_at') or ''}) – vaše izmene nisu sačuvane.")
                if old.get("pair_id"):
                    pair = self.get(old["pair_id"])
                    if pair and (pair["patient_id"] != pid or pair["side"] == side):
                        raise ImagingError("Izveštaj za drugu dojku već postoji: ID pacijenta i strana moraju ostati "
                                           "u paru (desna i leva dojka istog pacijenta).")
                cur = self.conn.execute(
                    "UPDATE imaging_reports SET patient_id=?, modality=?, side=?, axilla=?, exam_date=?, radiologist=?,"
                    " category=?, data=?, updated_by=?, updated_at=?, version=version+1"
                    " WHERE id=? AND version=? AND status='draft'",
                    (pid, modality, side, int(bool(report.get("axilla"))), day, report.get("radiologist") or who,
                     cat, self._data(report), who, now, rid, report.get("version")))
                if cur.rowcount != 1:            # C42: another PC saved or signed it at the same moment
                    raise ConflictError(self._changed(rid))
                self._log(rid, user, "saved")
        return self.get(rid)

    def finalize(self, report: dict, user=None, names: dict | None = None) -> dict:
        """Saves and signs: the report must be complete (missing()); the signer becomes the radiologist."""
        if not may_edit(user):
            raise ImagingError("BI-RADS izveštaj potpisuje radiolog (ili administrator).")
        gaps = missing(report)
        if gaps:
            raise ImagingError("Nedostaje: " + "; ".join(t for _k, t in gaps[:6]) + ("…" if len(gaps) > 6 else ""))
        who = getattr(user, "username", None)
        stored = self.save(dict(report, radiologist=who or report.get("radiologist")), user)
        now = _now()
        stored.update(status="final", finalized_by=who, finalized_at=now)
        text = report_text(stored, names)
        with self.conn:
            cur = self.conn.execute("UPDATE imaging_reports SET status='final', finalized_by=?, finalized_at=?,"
                                    " report_text=?, updated_by=?, updated_at=?, version=version+1"
                                    " WHERE id=? AND version=? AND status='draft'",
                                    (who, now, text, who, now, stored["id"], stored["version"]))
            if cur.rowcount != 1:      # C43: nothing signed – nothing logged as signed
                raise ConflictError("Izveštaj je u međuvremenu promenjen – potpis nije sačuvan.")
            self._log(stored["id"], user, "finalized")
        return self.get(stored["id"])

    def reopen(self, report_id: int, user=None, reason: str = "") -> dict:
        """A signed report back to a draft (may_reopen); the signed text stays in imaging_log."""
        r = self.get(report_id)
        if r is None:
            raise ImagingError("Izveštaj više ne postoji.")
        if not may_reopen(user, r):
            raise ImagingError(f"Potpisan izveštaj menja radiolog koji ga je potpisao (do {REOPEN_DAYS} dana) ili "
                               "administrator.")
        if not reason.strip():
            raise ImagingError("Navedite razlog izmene potpisanog izveštaja.")
        who = getattr(user, "username", None)
        with self.conn:
            cur = self.conn.execute("UPDATE imaging_reports SET status='draft', finalized_by=NULL, finalized_at=NULL,"
                                    " report_text=NULL, updated_by=?, updated_at=?, version=version+1"
                                    " WHERE id=? AND status='final'", (who, _now(), report_id))
            if cur.rowcount != 1:      # another PC opened it for a change at the same moment
                raise ConflictError("Izveštaj je u međuvremenu već otvoren za izmenu.")
            self._log(report_id, user, "reopened", reason.strip())
        return self.get(report_id)

    def pair(self, report_id: int, user=None) -> dict:
        """„Izveštaj za drugu dojku”: the other breast of the same examination – same patient, method, date and
        radiologist, the indication, comparison and technique copied; its own findings and category. An existing
        one is returned as it is."""
        if not may_edit(user):
            raise ImagingError("BI-RADS izveštaje piše radiolog (ili administrator).")
        r = self.get(report_id)
        if r is None:
            raise ImagingError("Prvo sačuvajte izveštaj.")
        if r.get("pair_id"):
            other = self.get(r["pair_id"])
            if other is not None:
                return other
        keep = {f.key for f in INDICATION + COMPARISON + MODALITIES[r["modality"]].technique}
        other = blank(r["patient_id"], r["modality"], "L" if r["side"] == "R" else "R", r["exam_date"],
                      r.get("radiologist") or "")
        other["axilla"] = r["axilla"]
        other["answers"] = {k: v for k, v in r["answers"].items() if k in keep}
        other["comments"] = {k: v for k, v in r["comments"].items() if k in keep}
        other["pair_id"] = r["id"]
        new = self.save(other, user)
        with self.conn:
            self.conn.execute("UPDATE imaging_reports SET pair_id=? WHERE id=?", (new["id"], r["id"]))
            self._log(r["id"], user, "paired")
        return self.get(new["id"])
