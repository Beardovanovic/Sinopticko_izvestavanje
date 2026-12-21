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
    # ROM: means of the pre-TIS meta-analysis (Farahani & Baloch 2019) that the International System quotes
    "cy_serous": ("Međunarodni sistem 2020, metaanaliza iz 2019; novija metaanaliza (2024): AUS 45 %, SFM 87 %", {
        "nd": ("17 %", "ponoviti uzorkovanje ako je klinički indikovano"),
        "nfm": ("21 %", "kliničko praćenje"),
        "aus": ("66 %", "kliničko-radiološka korelacija; ponovno uzorkovanje ako se tečnost ponovo nakuplja ili postoji poznat malignitet; dodatne analize ako ima materijala"),
        "sfm": ("82 %", "postupak kao kod malignog nalaza, uz potvrdu dodatnim analizama"),
        "mal": ("99 %", "nalaz je dovoljan za početak lečenja"),
    }),
    # Bethesda 2014 + ASCCP 2019 risk-based guidelines and their updates to 2025 (Perkins 2020/2024, Egemen 2020)
    "cy_cervix": ("Betezda, uz smernice ASCCP 2019 i dopune do 2025", CERVIX := {
        "unsat": (None, "ponoviti test što pre, a najkasnije za 4 meseca; HPV 16 ili 18 pozitivne – kolposkopija; posle dva uzastopna nezadovoljavajuća nalaza – kolposkopija"),
        "nilm": (None, "redovan skrining; ako je HPV pozitivan, ponoviti za 1 godinu; HPV 16 ili 18 pozitivan – kolposkopija"),
        "other_endo": (None, "procena endometrijuma samo kod žena u postmenopauzi; kod asimptomatskih žena u premenopauzi dalja obrada nije potrebna"),
        "asc_us": (None, "HPV test; HPV pozitivan – kolposkopija, HPV negativan – ponoviti za 3 godine; mlađe od 25 godina – citologija za 1 i 2 godine"),
        "asc_h": (None, "kolposkopija bez obzira na HPV"),
        "lsil": (None, "kolposkopija (HPV pozitivan ili HPV nije rađen); HPV negativan – ponoviti za 1 godinu; mlađe od 25 godina – citologija za 1 i 2 godine"),
        "hsil": (None, "kolposkopija sa biopsijom ili ekscizija bez prethodne biopsije (LEEP); ekscizija je poželjna kod žena od 25 godina ili starijih koje nisu trudne, sa HPV 16 pozitivnim HSIL ili kod retko ili nikad skriningovanih; ne kod mlađih od 25 i u trudnoći"),
        "scc": (None, "kolposkopija i biopsija bez odlaganja"),
        "agc_nos": (None, "kolposkopija sa endocervikalnim uzorkovanjem; kod žena od 35 godina ili starijih, ili mlađih sa rizikom (abnormalno krvarenje, hronična anovulacija, gojaznost), i biopsija endometrijuma; HPV trijaža i ponavljanje citologije nisu prihvatljivi"),
        "agc_fn": (None, "kolposkopija sa endocervikalnim uzorkovanjem; od 35 godina ili uz rizik i biopsija endometrijuma; dijagnostička ekscizija (intaktan uzorak, procenjive margine) i kada biopsija ne potvrdi leziju"),
        "ais": (None, "kolposkopija sa endocervikalnim uzorkovanjem; od 35 godina ili uz rizik i biopsija endometrijuma; dijagnostička ekscizija (intaktan uzorak, procenjive margine) i kada biopsija ne potvrdi leziju"),
        "adenoca": (None, "kolposkopija i biopsija; obrada prema poreklu"),
        "other_malignant": (None, "histološka potvrda i dalja obrada"),
    }),
    # Anal cytology: Bethesda 2014 terms; management IANS 2024 (Stier et al.), without HPV result
    "cy_anal": ("Betezda, uz smernice IANS 2024", ANAL := {
        "unsat": (None, "ponoviti uzorak"),
        "nilm": (None, "ponoviti skrining za 12 meseci"),
        "asc_us": (None, "anoskopija visoke rezolucije (HRA); uz HPV trijažu: hrHPV negativan – ponoviti za 12 meseci, hrHPV pozitivan – HRA"),
        "asc_h": (None, "anoskopija visoke rezolucije (HRA) bez obzira na HPV"),
        "lsil": (None, "anoskopija visoke rezolucije (HRA); ako je hrHPV negativan, HRA ili ponoviti za 12 meseci; uz ASC-H uvek HRA"),
        "hsil": (None, "anoskopija visoke rezolucije (HRA) sa biopsijom bez obzira na HPV; kod odlika suspektnih na invaziju bez odlaganja"),
        "scc": (None, "biopsija i upućivanje bez odlaganja"),
        "other_malignant": (None, "histološka potvrda i dalja obrada"),
    }),
    # Paris System 2nd ed. 2022: risk of high-grade urothelial carcinoma (ROHM), ranges from Wojcik et al. 2026 Table 3
    "cy_urine": ("Pariski sistem 2022, rizik urotelnog karcinoma visokog gradusa", {
        "nd": ("0–16 %", "ponoviti uzorak; kod jake kliničke sumnje cistoskopija"),
        "nhguc": ("8–24 %", "kliničko praćenje"),
        "auc": ("24–53 %", "ponovna citologija, cistoskopija i imidžing prema kliničkom nalazu; po potrebi dodatni test (npr. UroVysion FISH)"),
        "shguc": ("59–94 %", "cistoskopija sa biopsijom; kod negativne cistoskopije ispitati gornji urinarni trakt"),
        "hguc": ("76–100 %", "cistoskopija sa biopsijom; ispitati i gornji urinarni trakt"),
        "other_malignant": (None, "histološka potvrda i dalja obrada"),
    }),
    "cy_salivary": ("Milanski sistem 2023", {
        "i": ("15 %", "klinička i radiološka korelacija, ponovna punkcija pod kontrolom ultrazvuka"),
        "ii": ("11 %", "kliničko praćenje i imidžing"),
        "iii": ("30 %", "ponovna punkcija ili operacija"),
        "iva": ("manje od 3 %", "konzervativna operacija ili kliničko praćenje"),
        "ivb": ("35 %", "konzervativna operacija; ex tempore može pomoći u određivanju obima"),
        "v": ("83 %", "operacija; navesti suspektnu vrstu tumora ili diferencijalnu dijagnozu"),
        "vi": ("više od 98 %", "operacija ili onkološko lečenje prema vrsti tumora (limfom, metastaza); navesti gradus kada je moguće"),
    }),
    # WHO Reporting System for Breast Cytopathology 2026, Table 1.01 (successor of the IAC Yokohama System 2020)
    "cy_breast": ("SZO 2026", {
        "insufficient": ("0–60,9 %", "korelacija; ponovna punkcija ili iglena (core) biopsija; pri niskoj kliničkoj sumnji ponovni klinički i radiološki pregled za 3–6 meseci"),
        "benign": ("0–11,7 %", "korelacija; ako se nalaz ne slaže, ponovna punkcija i/ili iglena (core) biopsija; ako se slaže, praćenje u odgovarajućem razmaku"),
        "atypical": ("13,0–40,0 %", "korelacija; ponovna punkcija i/ili iglena (core) biopsija; pri niskoj kliničkoj sumnji ponovni klinički i radiološki pregled za 3–6 meseci"),
        "suspicious": ("45,8–100 %", "korelacija; iglena (core) ili hirurška (eksciziona) biopsija; kada iglena biopsija nije dostupna, ponovna punkcija ili ekscizija"),
        "malignant": ("91,1–100 %", "korelacija; ako se klinički nalaz ili imidžing ne slažu, iglena (core) biopsija; ako se slažu, lečenje prema kliničkom stadijumu (biomarkeri na ćelijskom bloku ili iglenoj biopsiji)"),
    }),
    "cy_lymph_node": ("SZO 2024, limfni čvor", LN_ADVICE := {
        "nd": ("34 % (17–67 %)", "korelacija; ponovna punkcija, po mogućstvu uz ROSE i dodatne analize, i razmotriti iglenu (core) biopsiju"),
        "benign": ("5 % (2–16 %)", "korelacija; ako se nalaz slaže, kliničko praćenje; ako se ne slaže, ponovna punkcija uz ROSE i dodatne analize i/ili iglena (core) biopsija"),
        "atypical": ("65 % (29–77 %)", "korelacija; ponovna punkcija uz ROSE i dodatne analize i/ili iglena (core) biopsija ili ekscizija; pri niskoj kliničkoj sumnji kliničko i radiološko praćenje"),
        "suspicious": ("93 % (88–100 %)", "korelacija; ponovna punkcija uz ROSE i dodatne analize i/ili iglena (core) biopsija ili ekscizija; kod sumnje na Hodžkinov ili T-ćelijski limfom preporučuje se hirurška biopsija"),
        "malignant": ("100 % (98–100 %)", "korelacija; ako se nalaz ne slaže ili je potrebno više materijala za dodatne analize, ponovna punkcija i/ili iglena (core) biopsija ili ekscizija; ekscizija čvora kod Hodžkinovog i T-ćelijskih limfoma, bez dodatnih analiza ili kada specifična dijagnoza nije moguća"),
    }),
    "cy_lung": ("SZO 2022", LUNG_FNAB_ADVICE := {
        "nd": (None, "korelacija sa kliničkim, radiološkim i mikrobiološkim nalazom, po mogućstvu na multidisciplinarnom sastanku; ponovna punkcija sa ili bez iglene (core) biopsije"),
        "benign": (None, "korelacija; ako potvrđuje benigni nalaz, praćenje za 3–6 meseci; ako se ne slaže, ponovna punkcija sa ili bez iglene (core) biopsije"),
        "atypical": (None, "korelacija, po mogućstvu na multidisciplinarnom sastanku; ako sve upućuje na benigni nalaz, praćenje za 3–6 meseci; inače ponovna punkcija uz ROSE sa ili bez iglene (core) biopsije; preporučuje se drugo mišljenje citopatologa"),
        "suspicious": (None, "korelacija, po mogućstvu na multidisciplinarnom sastanku; nalaz nije jedina osnova za lečenje; ako klinički, radiološki i citološki nalaz svi upućuju na malignitet, razmotriti definitivno lečenje, inače ponovna punkcija uz ROSE sa ili bez iglene (core) biopsije; preporučuje se drugo mišljenje citopatologa"),
        "malignant": (None, "korelacija, po mogućstvu na multidisciplinarnom sastanku; definitivno lečenje uz tipizaciju i prediktivne biomarkere; ako se nalaz ne slaže, razmotriti ponovnu punkciju uz ROSE sa ili bez iglene (core) biopsije"),
    }),
    "cy_pancreatobiliary": ("SZO 2022, punkcija pankreasa", {
        "nd": ("5–25 %", "ponoviti punkciju uz korelaciju sa imidžingom"),
        "benign": ("0–15 %", "klinička korelacija"),
        "atypical": ("30–40 %", "ponoviti punkciju; razmotriti multidisciplinarni sastanak i dodatne analize"),
        "pan_low": ("5–20 %", "klinička korelacija; praćenje prema smernicama za cistične lezije"),
        "pan_high": ("60–95 %", "hirurška resekcija kod operabilnih pacijenata; konzervativni pristup je moguć"),
        "suspicious": ("80–100 %", "ako se planira operacija, postupak kao kod malignog nalaza; ako je potrebna preoperativna terapija, ponoviti punkciju"),
        "malignant": ("99–100 %", "lečenje prema kliničkom stadijumu"),
    }),
    "cy_soft_tissue": ("SZO, meka tkiva", {
        "nd": ("30 % (9–42 %)", "korelacija; ponovna punkcija, po mogućstvu uz ROSE"),
        "benign": ("2 % (0–4 %)", "korelacija; ako se nalaz ne slaže, ponovna punkcija i/ili iglena (core) biopsija; ako se slaže, dalje prema veličini, dubini i lokalizaciji promene"),
        "atypical": ("40 %", "korelacija; multidisciplinarni sastanak; ponovna punkcija i/ili iglena (core) biopsija i/ili hirurška biopsija"),
        "stnump": ("51 %", "korelacija; multidisciplinarni sastanak; ponovna punkcija i/ili iglena (core) biopsija i/ili hirurška biopsija; u većini slučajeva kompletna resekcija"),
        "suspicious": ("68 % (71–80 %)", "korelacija; multidisciplinarni sastanak; razmotriti ponovnu punkciju radi materijala za dodatne analize, ali je obično potrebna iglena (core) i/ili hirurška biopsija; nalaz nije jedina osnova za lečenje"),
        "malignant": ("98 % (91–100 %)", "korelacija; odluka multidisciplinarnog tima; obično je potrebna iglena (core) i/ili hirurška biopsija pre definitivnog lečenja"),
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


# The WHO books give the risk of malignancy per kind of specimen (check of 14 Dec 2026, thread "Check cytology templates
# against WHO books"): the row set that applies is chosen by an answer of the case, (item, options, (system, table)),
# first match wins; no match = the main ROM row set. A table with None instead of a figure gives advice only.
VARIANTS: dict[str, list[tuple[str, frozenset, tuple[str, dict[str, tuple[str | None, str]]]]]] = {
    # WHO Lung 2022 Table 1.04 (sputum, bronchial washing BW, bronchial brushing BB) and Table 1.05 (FNAB: EBUS,
    # transthoracic; EUS taken as FNAB). BAL has no row in the book: advice only.
    "cy_lung": [
        ("procedure", frozenset({"sputum"}), ("SZO 2022, sputum", SPUTUM := {
            "nd": ("0–100 %", "razmotriti ponovno uzorkovanje ili bronhijalni lavat/četkanje i/ili punkciju, prema kliničkom, radiološkom i mikrobiološkom nalazu"),
            "benign": ("0–42 %", "korelacija sa kliničkim, radiološkim i mikrobiološkim nalazom; ako potvrđuje benigni nalaz, praćenje za 3–6 meseci; inače novo uzorkovanje"),
            "atypical": ("86–100 %", "korelacija; ako je ona benigna, ponoviti; ako je atipična ili suspektna, bronhijalni lavat/četkanje ili punkcija sa ili bez iglene (core) biopsije; preporučuje se drugo mišljenje citopatologa"),
            "suspicious": ("100 %", "korelacija i bronhijalni lavat/četkanje ili punkcija sa ili bez iglene (core) biopsije; razmatra se na multidisciplinarnom sastanku; preporučuje se drugo mišljenje citopatologa"),
            "malignant": ("100 %", "korelacija i bronhijalni lavat/četkanje ili punkcija sa ili bez iglene (core) biopsije radi potvrde pre definitivnog lečenja"),
        })),
        ("procedure", frozenset({"bronchial_wash"}), ("SZO 2022, bronhijalni lavat", {
            "nd": ("38–81 %", SPUTUM["nd"][1]), "benign": ("38–42 %", SPUTUM["benign"][1]),
            "atypical": ("62–86 %", SPUTUM["atypical"][1]), "suspicious": ("83–100 %", SPUTUM["suspicious"][1]),
            "malignant": ("98–100 %", SPUTUM["malignant"][1]),
        })),
        ("procedure", frozenset({"bronchial_brush"}), ("SZO 2022, bronhijalno četkanje", {
            "nd": ("0–75 %", SPUTUM["nd"][1]), "benign": ("32–38 %", SPUTUM["benign"][1]),
            "atypical": ("79–100 %", SPUTUM["atypical"][1]), "suspicious": ("75–100 %", SPUTUM["suspicious"][1]),
            "malignant": ("94–100 %", SPUTUM["malignant"][1]),
        })),
        ("procedure", frozenset({"ebus", "eus", "ttna"}), ("SZO 2022, punkcija (FNAB)", {
            "nd": ("43–53 %", LUNG_FNAB_ADVICE["nd"][1]), "benign": ("19–64 %", LUNG_FNAB_ADVICE["benign"][1]),
            "atypical": ("46–55 %", LUNG_FNAB_ADVICE["atypical"][1]),
            "suspicious": ("75–88 %", LUNG_FNAB_ADVICE["suspicious"][1]),
            "malignant": ("87–100 %", LUNG_FNAB_ADVICE["malignant"][1]),
        })),
    ],
    # WHO Pancreaticobiliary 2022 Table 1.02 (bile duct brushing); footnote c: no criteria for PaN-low/-high there
    "cy_pancreatobiliary": [
        ("procedure", frozenset({"bile_brush"}), ("SZO 2022, četkanje žučnih puteva", {
            "nd": ("28–69 %", "ponoviti ERCP sa holangioskopijom, četkanjem i biopsijama"),
            "benign": ("26–55 %", "klinička korelacija"),
            "atypical": ("25–77 %", "ponoviti ERCP sa holangioskopijom, četkanjem i biopsijama; razmotriti FISH i/ili NGS"),
            "pan_low": (None, "citološki kriterijumi za premaligne neoplazme žučnih puteva ne postoje; klinička korelacija"),
            "pan_high": (None, "citološki kriterijumi za premaligne neoplazme žučnih puteva ne postoje; klinička korelacija"),
            "suspicious": ("74–100 %", "ponovno uzorkovanje uz dodatne analize (FISH i/ili NGS) ili, ako drugi nalazi upućuju na malignitet, hirurško lečenje; pre neoadjuvantne terapije ponoviti ERCP sa holangioskopijom, četkanjem, biopsijama i dodatnim analizama"),
            "malignant": ("96–100 %", "lečenje prema kliničkom stadijumu"),
        })),
    ],
    # WHO Lymph Node, Spleen, and Thymus 2024, ch 1.1.1.6: the ROM of spleen and thymus FNAB cannot be defined yet
    "cy_lymph_node": [
        ("specimen_site", frozenset({"spleen", "thymus"}), ("SZO 2024, slezina i timus (rizik maligniteta nije utvrđen)",
                                                          {k: (None, advice) for k, (_rom, advice) in LN_ADVICE.items()})),
    ],
    # ASCCP 2019 / Perkins 2024: atypical endometrial cells – endometrial and endocervical sampling first
    "cy_cervix": [
        ("agc_nos_type", frozenset({"endometrial"}), ("Betezda, uz smernice ASCCP 2019 i dopune do 2025", {
            **CERVIX,
            "agc_nos": (None, "najpre biopsija endometrijuma i endocervikalno uzorkovanje (kolposkopija je prihvatljiva); ako se ne nađe patologija endometrijuma, kolposkopija; HPV trijaža i ponavljanje citologije nisu prihvatljivi"),
        })),
    ],
    # IANS 2024 (Stier et al.) Figure 2: the advice depends on the HPV result given with the cytology
    "cy_anal": [
        ("hpv", frozenset({"hpv16"}), ("Betezda, uz smernice IANS 2024, HPV 16 pozitivan", {
            **ANAL,
            "nilm": (None, "anoskopija visoke rezolucije (HRA)"),
            "asc_us": (None, "anoskopija visoke rezolucije (HRA)"),
            "lsil": (None, "anoskopija visoke rezolucije (HRA)"),
        })),
        ("hpv", frozenset({"positive", "hr_non16"}), ("Betezda, uz smernice IANS 2024, hrHPV pozitivan", {
            **ANAL,
            "nilm": (None, "anoskopija visoke rezolucije (HRA) ili ponoviti za 12 meseci"),
            "asc_us": (None, "anoskopija visoke rezolucije (HRA)"),
            "lsil": (None, "anoskopija visoke rezolucije (HRA)"),
        })),
        ("hpv", frozenset({"negative"}), ("Betezda, uz smernice IANS 2024, hrHPV negativan", {
            **ANAL,
            "nilm": (None, "ponoviti skrining za 12–24 meseca"),
            "asc_us": (None, "ponoviti za 12 meseci"),
            "lsil": (None, "anoskopija visoke rezolucije (HRA) ili ponoviti za 12 meseci"),
        })),
    ],
}


def _picked(value, options) -> bool:
    return any(v in options for v in value) if isinstance(value, (list, tuple)) else value in options


def variant_table(protocol_id: str, answers: dict | None):
    """The (system, table) for this case from VARIANTS, or None when the main ROM row set applies."""
    for item, options, table in VARIANTS.get(protocol_id, ()):
        if _picked((answers or {}).get(item), options):
            return table
    return None


def is_child_case(protocol_id: str, answers: dict | None) -> bool:
    item, option, _table = CHILD_ROM.get(protocol_id, (None, None, None))
    value = (answers or {}).get(item) if item else None
    return bool(item) and (option in value if isinstance(value, (list, tuple)) else value == option)


def is_cytology(protocol) -> bool:
    return protocol.category == CATEGORY


def rom_text(protocol_id: str, category: str | None, child: bool = False, answers: dict | None = None) -> str | None:
    if child and protocol_id in CHILD_ROM:
        system, table = CHILD_ROM[protocol_id][2]
    else:
        system, table = variant_table(protocol_id, answers) or ROM.get(protocol_id, (None, {}))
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
    text = rom_text(protocol.id, cat if isinstance(cat, str) else None, is_child_case(protocol.id, answers), answers)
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
