"""Centar za imidžing dijagnostiku: LI-RADS report of a liver CT or MRI (no Qt here, tested on its own).

Coordinator's plan /mnt/project-files/rads/plan-integracije.md, step 4 (Bojan "Go", 10 Dec 2026). The radiologist
(level "Radiolog") and the Administrator write it in its own window, opened from the imaging centre window
(„LI-RADS…”); residents have no access (Bojan: "Specialists only, no residents"). Pathologists and pathology residents
read the SIGNED reports of the case's patient in the tab „Radiologija” (imaging_view), read only.

Rules: ACR LI-RADS CT/MRI v2018 Core (the current CT/MRI diagnostic version on 10 Dec 2026), restated in our own words
– no ACR table, figure or lexicon text is copied, and every advice line is our own Serbian wording. Design decisions
of the coordinator (10 Dec 2026, 18:31-18:33 Belgrade) are noted where they are applied.

- One report is one examination of the liver with any number of observations. The exam part carries the modality
  (CT, MRI with an extracellular agent, MRI with a hepatobiliary agent), the phases done, the adequacy and the
  high-risk group with its reason. Without a high-risk reason, below 18 years, with cirrhosis due to congenital
  hepatic fibrosis or a vascular disorder, or with fewer than two contrast phases, the program gives NO LR category
  and says why (not_applicable()).
- Per observation the program CALCULATES LR-NC, LR-1 ... LR-5, LR-M or LR-TIV (evaluate_obs()): step 1 in the order
  LR-NC, LR-TIV, LR-1/LR-2, the diagnostic table, LR-M only when the table does not give LR-5 (Core p.22 "Not meeting
  LR-5 criteria"), then the optional ancillary features (one category up, never above LR-4; one down; both kinds = no
  change; not for LR-NC, LR-M, LR-TIV) and the doctor's tie-break pair (lower certainty). The doctor may set another
  category with a written reason: calculated, final and reason are stored, logged and printed.
- Threshold growth from unrounded sizes and exam dates (growth()); once present it stays present on later reports.
- AFP only, typed by hand with the Administrator's reference range, no interpretation (Bojan's card answer 10b).
- No risk percentage anywhere by default; one Administrator setting (RISK_KEY) shows the published proportions on
  the screen only, never in print. No MKB-10. Patient = hospital patient ID only (imaging.patient_id rule).
- The rules edition is stored in every report (data["rules"]); the table has a column kind so the US surveillance
  v2024 and treatment response v2024 forms can be added later as other kinds in the same table and module.

The reports live in the shared database in the tables lirads_reports and lirads_log, made when first needed, so no
schema version is needed.

Stable API:
    LiradsStore(conn): list(search, limit) / get(id) / of_patient(pid) / previous(pid, before_id) / save(report, user)
                       / finalize(report, user, names) / reopen(id, user, reason) / log(id) / stamp()
    blank(...) / new_obs(n) / observations_from(previous, exam_date) / not_applicable(report) / growth(...)
    table_category(...) / evaluate_obs(report, obs) / evaluate(report) / final_category(report, obs)
    missing(report) / report_text(report, names) / report_html(report, names)
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import escape

from .imaging import PATIENT_ID_RULE, ImagingError, date_label, number, valid_patient_id  # noqa: F401
from .imaging import patient_id as _patient_id
from . import thyroid_lab as TL

TITLE = "Centar za imidžing dijagnostiku"
KIND_CTMR = "ctmr"                         # the report kind of this form (later: "us", "tra")
EDITION = "LI-RADS CT/MR v2018"            # stored in every report (data["rules"])
RULES = "ctmr2018"
EDITIONS = {RULES: EDITION}

PERM = "lirads"                            # writes, signs and prints (radiologist, Administrator)
PERM_REOPEN, PERM_REOPEN_OWN = "lirads_reopen", "lirads_reopen_own"
REOPEN_DAYS = 3
CHILD_AGE = 18

AFP_KEY = "lirads_afp_range"               # the Administrator's AFP unit and limits (shared settings)
RISK_KEY = "lirads_show_risk"              # "1": the published proportions on the screen (never printed)


class LiradsError(Exception):
    pass


class ConflictError(LiradsError):
    """Someone saved the report since it was opened."""


def patient_id(text) -> str:
    try:
        return _patient_id(text)
    except ImagingError as e:
        raise LiradsError(str(e)) from None


# ------------------------------------------------------------------------------------------------ fields
@dataclass(frozen=True)
class Opt:
    id: str
    label: str


@dataclass(frozen=True)
class TField:
    key: str
    label: str
    kind: str                     # radio | check | bool | text | mm | num | date
    options: tuple = ()
    hint: str = ""


def _o(*rows) -> tuple:
    return tuple(Opt(*r) for r in rows)


def label_of(field: TField, value) -> str:
    for o in field.options:
        if o.id == value:
            return o.label
    return str(value or "")


# ---------------------------------------------------------------- the examination
AGE = TField("age_years", "Starost (navršene godine)", "num",
             hint="Ispod 18 godina LI-RADS se ne primenjuje: program ne daje kategoriju.")
RISK = TField("risk", "Grupa visokog rizika (razlog)", "check", _o(
    ("cirrhosis", "Ciroza jetre"),
    ("hbv", "Hronični hepatitis B (sa cirozom ili bez nje)"),
    ("hcc", "Sadašnji ili raniji hepatocelularni karcinom")),
    hint="Obavezno; ubraja se i kandidat ili primalac transplantata jetre iz ovih grupa. Bez bar jednog razloga "
         "LI-RADS se ne primenjuje i program ne daje kategoriju.")
EXCLUDED = TField("excluded", "Ciroza zbog kongenitalne fibroze jetre ili vaskularnog poremećaja", "bool",
                  hint="Budd-Chiari, nasledna hemoragijska teleangiektazija, hronična okluzija vene porte, kardijalna "
                       "kongestija, difuzna nodularna regenerativna hiperplazija: u takvoj jetri benigni "
                       "hipervaskularni nodusi liče na HCC, pa se LI-RADS ne primenjuje.")
INDICATION = TField("indication", "Indikacija / klinički podatak", "text")
MODALITY = TField("modality", "Metoda", "radio", _o(
    ("ct", "CT"),
    ("mri_eca", "MR – ekstracelularno kontrastno sredstvo"),
    ("mri_hba", "MR – hepatobilijarno kontrastno sredstvo (gadoksetat)")),
    hint="Gadobenat se ovde računa kao ekstracelularno sredstvo.")
PHASES = TField("phases", "Urađene faze i sekvence", "check", _o(
    ("pre", "Nativna (pre kontrasta)"),
    ("arterial", "Arterijska (poželjno kasna arterijska)"),
    ("pvp", "Portna venska"),
    ("delayed", "Kasna (odložena)"),
    ("transitional", "Prelazna (hepatobilijarno sredstvo)"),
    ("hbp", "Hepatobilijarna (hepatobilijarno sredstvo)"),
    ("t2", "T2"),
    ("dwi", "Difuzija (DWI)"),
    ("ipop", "T1 u fazi i van faze")),
    hint="Manje od dve faze posle kontrasta: LI-RADS se ne primenjuje (pregled sa jednom fazom).")
CONTRAST_PHASES = ("arterial", "pvp", "delayed", "transitional", "hbp")
HBP_OK = TField("hbp_ok", "Hepatobilijarna faza", "radio", _o(
    ("yes", "Adekvatna – jetra jasno svetlija od krvnih sudova"),
    ("no", "Neadekvatna")),
    hint="Samo izlučivanje u žučne puteve ne dokazuje da je faza adekvatna.")
ADEQUACY = TField("adequacy", "Kvalitet pregleda", "radio", _o(
    ("adequate", "Adekvatan"),
    ("limited", "Ograničen (razlog u komentaru)"),
    ("inadequate", "Neadekvatan (razlog u komentaru)")))
COMPARISON = TField("comparison", "Poređenje (raniji pregled)", "text")
TECH_NOTE = TField("tech_note", "Napomena o tehnici", "text")
CONCLUSION = TField("conclusion", "Zaključak (slobodan tekst)", "text")
EXAM_FIELDS = (AGE, RISK, EXCLUDED, INDICATION, MODALITY, PHASES, HBP_OK, ADEQUACY, COMPARISON, TECH_NOTE)
EXAM_BY_KEY = {f.key: f for f in EXAM_FIELDS + (CONCLUSION,)}

# ---------------------------------------------------------------- an observation
SEGMENTS = TField("segments", "Segment(i) po Couinaud-u", "check", _o(
    ("I", "I"), ("II", "II"), ("III", "III"), ("IVa", "IVa"), ("IVb", "IVb"), ("V", "V"), ("VI", "VI"),
    ("VII", "VII"), ("VIII", "VIII")))
SERIES = TField("series", "Serija / slika merenja", "text")
SIZE = TField("size_mm", "Veličina (najveći promer, mm)", "mm",
              hint="Od spoljne do spoljne ivice, uključujući kapsulu; meri se u fazi ili sekvenci u kojoj su ivice "
                   "najjasnije (izbegavati arterijsku fazu i DWI ako su ivice jasnije drugde).")
STATUS = TField("status", "Status opservacije", "radio", _o(
    ("untreated", "Nelečena, bez patohistološke dijagnoze"),
    ("path_hep", "Patohistološki regenerativni ili displastični nodus (kategorija se daje)"),
    ("path_malignant", "Patohistološki dokazan malignitet (bez kategorije)"),
    ("path_benign", "Patohistološki dokazana benigna nehepatocelularna lezija (bez kategorije)"),
    ("treated", "Lečena lezija (bez kategorije)")),
    hint="Procena odgovora na lečenje (LI-RADS TRA) nije deo ovog obrasca.")
NC = TField("nc", "Kategorija ne može da se odredi: ključne faze nedostaju ili su loše (LR-NC)", "bool",
            hint="Samo kad je moguć širok raspon (od benigne do maligne). Kad ostaju samo susedne kategorije (npr. "
                 "LR-4 ili LR-5), koristi se „Nesigurno između”, ne LR-NC.")
TIV = TField("tiv", "Tumor u veni", "radio", _o(
    ("none", "Nema"),
    ("definite", "Sigurno: tkivo koje se prebojava u lumenu vene"),
    ("suspected", "Sumnja, nije sigurno (ne daje LR-TIV)")),
    hint="Okludirana vena nejasnih zidova, restrikcija difuzije u okludiranoj veni ili zamagljena vena uz masu same "
         "po sebi nisu dovoljne.")
TIV_VESSELS = TField("tiv_vessels", "Zahvaćene vene", "check", _o(
    ("mpv", "Glavno stablo vene porte"), ("rpv", "Desna grana vene porte"), ("lpv", "Leva grana vene porte"),
    ("spv", "Segmentna grana vene porte"), ("rhv", "Desna hepatična vena"), ("mhv", "Srednja hepatična vena"),
    ("lhv", "Leva hepatična vena"), ("ivc", "Donja šuplja vena"), ("other", "Druga (navesti u napomeni)")))
TIV_CONTIG = TField("tiv_contig", "Tumor u veni se nastavlja na", "radio", _o(
    ("lr5", "masu koja ispunjava kriterijume LR-5"),
    ("targetoid", "targetoidnu masu ili masu LR-M"),
    ("other", "drugu masu ili nema vidljive mase")))
BENIGN = TField("benign", "Benigna promena", "radio", _o(
    ("none", "Nije benigna promena"),
    ("definite", "Sigurno benigna (LR-1)"),
    ("disappeared", "Spontano nestala (LR-1)"),
    ("probable", "Verovatno benigna (LR-2)"),
    ("distinctive", "Izdvojen nodus bez malignih osobina, solidan, manji od 20 mm (LR-2)")),
    hint="Regenerativni i displastični nodusi ne mogu biti LR-1.")
BENIGN_ENTITY = TField("benign_entity", "Vrsta benigne promene", "radio", _o(
    ("cyst", "Cista"), ("hemangioma", "Hemangiom"), ("perfusion", "Perfuziona promena (npr. arterioportni šant)"),
    ("fat", "Fokalna masna infiltracija"), ("sparing", "Fokalno pošteđen deo masne jetre"),
    ("pseudomass", "Hipertrofična pseudomasa"), ("fibrosis", "Konfluentna fibroza ili fokalni ožiljak"),
    ("other", "Drugo (navesti u napomeni)")))
APHE = TField("aphe", "Arterijsko pojačanje (APHE)", "radio", _o(
    ("none", "Nema"),
    ("nonrim", "Ne-rubno: ceo ili deo čvora jasno svetliji od jetre, ne kao prsten"),
    ("rim", "Rubno (prsten) – targetoidna osobina")),
    hint="Ako niste sigurni da glavna osobina postoji, smatra se da je nema.")
WASHOUT = TField("washout", "Ispiranje (washout)", "radio", _o(
    ("none", "Nema"),
    ("nonperipheral", "Ne-periferno: čvor postaje tamniji od jetre, ne samo po obodu"),
    ("peripheral", "Periferno – targetoidna osobina")),
    hint="Ocenjuje se u portnoj venskoj ili kasnoj fazi; uz gadoksetat SAMO u portnoj venskoj. Hipointenzitet u "
         "prelaznoj ili hepatobilijarnoj fazi nije ispiranje (to je pomoćna osobina).")
CAPSULE = TField("capsule", "Kapsula koja se prebojava", "bool",
                 hint="Glatki, ravnomerni, oštar prsten oko većeg dela ili celog čvora u portnoj venskoj, kasnoj ili "
                      "prelaznoj fazi, jasno deblji od fibroznog tkiva oko okolnih nodusa.")
THRESHOLD = TField("threshold", "Prag rasta (≥ 50 % za ≤ 6 meseci) – označen ručno", "bool",
                   hint="Samo za nesumnjivu masu i samo u odnosu na adekvatan raniji CT ili MR (ne ultrazvuk).")
PSEUDO = TField("pseudo", "Moguća pseudolezija – izračunat rast se ne računa", "bool")
PREV_SIZE = TField("prev_size_mm", "Raniji CT/MR: veličina (mm)", "mm")
PREV_DATE = TField("prev_date", "Raniji CT/MR: datum pregleda", "date")
TARGETOID = TField("targetoid", "Ostale targetoidne osobine", "check", _o(
    ("central", "Kasno centralno prebojavanje"),
    ("dwi", "Targetoidna restrikcija difuzije"),
    ("hbp", "Targetoidan izgled u prelaznoj ili hepatobilijarnoj fazi")),
    hint="Rubno arterijsko pojačanje i periferno ispiranje biraju se gore; svaka targetoidna osobina čini masu "
         "targetoidnom.")
NONTARGETOID = TField("nontargetoid", "Druge osobine maligniteta koji nije specifičan za HCC", "check", _o(
    ("infiltrative", "Infiltrativan izgled"),
    ("dwi", "Izražena restrikcija difuzije"),
    ("necrosis", "Nekroza ili izražena ishemija"),
    ("other", "Druga osobina (navesti u napomeni)")))
AF_MAL = TField("af_mal", "Pomoćne osobine u prilog maligniteta (uopšte)", "check", _o(
    ("us", "Vidljiv na ultrazvuku kao zaseban nodus"),
    ("subthreshold", "Rast ispod praga"),
    ("dwi", "Restrikcija difuzije"),
    ("t2", "Blag do umeren T2 hiperintenzitet"),
    ("corona", "Prebojavanje u vidu korone"),
    ("fat_sparing", "Pošteda masti u solidnoj masi"),
    ("iron_sparing", "Pošteda gvožđa u solidnoj masi"),
    ("tp", "Hipointenzitet u prelaznoj fazi"),
    ("hbp", "Hipointenzitet u hepatobilijarnoj fazi")))
AF_HCC = TField("af_hcc", "Pomoćne osobine u prilog HCC", "check", _o(
    ("capsule", "Kapsula koja se ne prebojava"),
    ("nodule", "Nodus u nodusu"),
    ("mosaic", "Mozaična građa"),
    ("fat", "Mast u masi, više nego u okolnoj jetri"),
    ("blood", "Krvni produkti u masi")))
AF_BEN = TField("af_ben", "Pomoćne osobine u prilog benigne promene", "check", _o(
    ("stable", "Nepromenjena veličina ≥ 2 godine (bez lečenja)"),
    ("smaller", "Smanjenje veličine"),
    ("blood_pool", "Prebojavanje kao krv u krvnim sudovima"),
    ("vessels", "Neizmenjeni krvni sudovi kroz promenu"),
    ("iron", "Gvožđe u masi, više nego u jetri"),
    ("t2", "Izražen T2 hiperintenzitet"),
    ("hbp", "Izointenzitet u hepatobilijarnoj fazi")))
APPLY_AF = TField("apply_af", "Primeni pomoćne osobine na kategoriju", "bool",
                  hint="Po izboru radiologa. Pomoćne osobine u prilog maligniteta podižu kategoriju za jedan stepen, "
                       "najviše do LR-4 (nikad do LR-5); u prilog benigne promene spuštaju za jedan stepen; ako ima "
                       "obe vrste, kategorija se ne menja.")
UNSURE = TField("unsure", "Nesigurno između", "radio", _o(
    ("none", "—"), ("1-2", "LR-1 i LR-2"), ("2-3", "LR-2 i LR-3"), ("3-4", "LR-3 i LR-4"), ("4-5", "LR-4 i LR-5"),
    ("5-M", "LR-5 i LR-M")),
    hint="Kad niste sigurni između dve kategorije, bira se ona koja izražava manju sigurnost.")
ETIOLOGY = TField("etiology", "Verovatna etiologija (LR-M)", "text")
NOTE = TField("note", "Napomena", "text")
OBS_FIELDS = (SEGMENTS, SERIES, SIZE, STATUS, NC, TIV, TIV_VESSELS, TIV_CONTIG, BENIGN, BENIGN_ENTITY, APHE, WASHOUT,
              CAPSULE, THRESHOLD, PSEUDO, PREV_SIZE, PREV_DATE, TARGETOID, NONTARGETOID, AF_MAL, AF_HCC, AF_BEN,
              APPLY_AF, UNSURE, ETIOLOGY, NOTE)
OBS_BY_KEY = {f.key: f for f in OBS_FIELDS}

# ------------------------------------------------------------------------------------------------ categories
CATS = ("LR-NC", "LR-1", "LR-2", "LR-3", "LR-4", "LR-5", "LR-M", "LR-TIV")
NAMES = {"LR-NC": "ne može da se kategorizuje", "LR-1": "sigurno benigna", "LR-2": "verovatno benigna",
         "LR-3": "srednja verovatnoća maligniteta", "LR-4": "verovatno HCC", "LR-5": "HCC",
         "LR-M": "verovatno ili sigurno malignitet, nije specifično za HCC", "LR-TIV": "tumor u veni"}
SEVERITY = {"LR-1": 1, "LR-2": 2, "LR-NC": 3, "LR-3": 4, "LR-4": 5, "LR-5": 6, "LR-M": 7, "LR-TIV": 8}
_NUM = {"LR-1": 1, "LR-2": 2, "LR-3": 3, "LR-4": 4, "LR-5": 5}
_CAT = {v: k for k, v in _NUM.items()}
# the tie-break pairs and the member that reflects the lower certainty (coordinator 10 Dec 2026, point 2)
UNSURE_PICK = {"1-2": ("LR-1", "LR-2", "LR-2"), "2-3": ("LR-2", "LR-3", "LR-3"), "3-4": ("LR-3", "LR-4", "LR-3"),
               "4-5": ("LR-4", "LR-5", "LR-4"), "5-M": ("LR-5", "LR-M", "LR-M")}

# advice lines – our own wording (coordinator: own Serbian wording, Bojan checks lirads-stavke.md)
ADVICE = {
    "LR-NC": "Opservacija nije mogla da se kategorizuje jer ključne faze nedostaju ili su loše. Predlaže se ponovljen "
             "ili drugi višefazni CT ili MR pregled u roku od 3 meseca.",
    "LR-1": "Sigurno benigna promena. Nastaviti redovno praćenje na hepatocelularni karcinom za 6 meseci.",
    "LR-2": "Verovatno benigna promena. Nastaviti redovno praćenje za 6 meseci; može se razmotriti ponovljen "
            "dijagnostički CT ili MR u roku od 6 meseci.",
    "LR-3": "Srednja verovatnoća maligniteta. Predlaže se ponovljen ili drugi višefazni CT ili MR za 3 do 6 meseci; "
            "po kliničkoj potrebi multidisciplinarni konzilijum.",
    "LR-4": "Verovatno hepatocelularni karcinom. Predlaže se multidisciplinarni konzilijum radi daljeg plana, koji može "
            "obuhvatiti kontrolni pregled za oko 3 meseca ili biopsiju.",
    "LR-5": "Hepatocelularni karcinom prema slikovnim kriterijumima; biopsija nije potrebna za dijagnozu. Predlaže se "
            "multidisciplinarni konzilijum radi stadijuma i plana lečenja.",
    "LR-M": "Verovatno ili sigurno maligna promena koja nije specifična za hepatocelularni karcinom (u obzir dolaze "
            "hepatocelularni karcinom, holangiokarcinom, kombinovani hepatocelularni-holangiokarcinom, metastaza). "
            "Predlaže se multidisciplinarni konzilijum; biopsija se obično savetuje.",
    "LR-TIV": "Tumor u veni ({veins}), {cause}. Predlaže se multidisciplinarni konzilijum; biopsija može biti potrebna "
              "za potvrdu vrste tumora.",
}
ADVICE_NONE = "U jetri nema opservacija. Nastaviti redovno praćenje na hepatocelularni karcinom za 6 meseci."
ADVICE_NA = ("LI-RADS kategorije se ne primenjuju ({reason}). Nalaz je opisan; po potrebi biopsija ili "
             "multidisciplinarni konzilijum.")
TIV_CAUSE = {"lr5": "sigurno poreklom od hepatocelularnog karcinoma",
             "targetoid": "moguće poreklom od maligniteta koji nije hepatocelularni karcinom",
             "other": "verovatno poreklom od hepatocelularnog karcinoma"}
NO_CAT = {"path_malignant": "patohistološki dokazan malignitet – navodi se patohistološka dijagnoza",
          "path_benign": "patohistološki dokazana benigna nehepatocelularna lezija – navodi se patohistološka dijagnoza",
          "treated": "lečena lezija – procena odgovora na lečenje nije deo ovog obrasca"}

# published proportions (on the screen only, Administrator's RISK_KEY): van der Pol et al., Gastroenterology
# 2019;156:976-986 (17 studies, 3556 observations), % HCC / % any malignancy
RISK_PCT = {"LR-1": "u objedinjenim studijama bez maligniteta", "LR-2": "HCC 13 %, malignitet 14 %",
        "LR-3": "HCC 38 %, malignitet 40 %", "LR-4": "HCC 74 %, malignitet 80 %", "LR-5": "HCC 94 %, malignitet 97 %",
        "LR-M": "HCC 36 %, malignitet 93 %", "LR-TIV": "HCC 79 %, malignitet 92 %"}
RISK_SOURCE = "van der Pol i sar., Gastroenterology 2019 (samo na ekranu, ne štampa se)"


_GROUP = {"LR-1": "benign", "LR-2": "benign", "LR-3": "probably", "LR-4": "suspicious", "LR-5": "malignant",
          "LR-M": "malignant", "LR-TIV": "malignant"}


def group(cat: str | None) -> str:
    """The colour group of the badge (theme: QLabel#biradsBadge[cat=...]); LR-NC and none: 'none'."""
    return _GROUP.get(cat or "", "none")


def risk_shown(get_setting) -> bool:
    try:
        return (get_setting(RISK_KEY) or "") == "1"
    except Exception:  # noqa: BLE001 - a missing settings table is "off"
        return False


# ------------------------------------------------------------------------------------------------ helpers
def _filled(v) -> bool:
    if isinstance(v, (list, tuple)):
        return any(_filled(x) for x in v)
    if isinstance(v, bool):
        return v
    return v is not None and str(v).strip() != ""


def as_list(x) -> list[str]:
    if isinstance(x, (list, tuple)):
        return [str(i) for i in x if i]
    return [str(x)] if x else []


def _num(x: float) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".").replace(".", ",")


def _iso(text) -> str | None:
    """An ISO date from 'YYYY-MM-DD' or 'DD.MM.YYYY.' (None otherwise)."""
    s = str(text or "").strip().rstrip(".")
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        pass
    m = re.fullmatch(r"(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})", s)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
        except ValueError:
            return None
    return None


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(y, m, day)
        except ValueError:
            continue
    return date(y, m, 28)


def age_of(report: dict) -> int | None:
    n = number((report.get("answers") or {}).get("age_years"))
    return int(n) if n is not None and 0 <= n <= 120 and n == int(n) else None


# ------------------------------------------------------------------------------------------------ the rules
def not_applicable(report: dict) -> str | None:
    """Why no LR category may be given for this examination (None: LI-RADS applies). An unknown age or no phases
    ticked yet do not block the calculation; missing() asks for them before signing."""
    a = report.get("answers") or {}
    age = age_of(report)
    if age is not None and age < CHILD_AGE:
        return "pacijent je mlađi od 18 godina"
    if not as_list(a.get("risk")):
        return "nije naveden razlog za grupu visokog rizika (ciroza, hronični hepatitis B, sadašnji ili raniji HCC)"
    if a.get("excluded"):
        return "ciroza zbog kongenitalne fibroze jetre ili vaskularnog poremećaja"
    phases = as_list(a.get("phases"))
    if phases and sum(1 for p in phases if p in CONTRAST_PHASES) < 2:
        return "pregled ima manje od dve faze posle kontrasta"
    return None


def growth(size_mm, prev_mm, exam_date, prev_date) -> dict | None:
    """Growth from the UNROUNDED sizes: {pct, days, within6, threshold, subthreshold} or None when it cannot be
    worked out. Threshold growth: at least 50 % within at most 6 months. Below that, any real growth, or 100 % over
    more than 6 months, is subthreshold growth (an ancillary feature, not a major one)."""
    now, before = number(size_mm), number(prev_mm)
    d1, d0 = _iso(exam_date), _iso(prev_date)
    if now is None or before is None or before <= 0 or d1 is None or d0 is None:
        return None
    d1, d0 = date.fromisoformat(d1), date.fromisoformat(d0)
    if d0 > d1:
        return None
    pct = (now - before) / before * 100
    within6 = d1 <= add_months(d0, 6)
    threshold = pct >= 50 and within6
    return {"pct": pct, "days": (d1 - d0).days, "within6": within6, "threshold": threshold,
            "subthreshold": not threshold and pct > 0}


def growth_text(g: dict | None) -> str:
    if not g:
        return ""
    months = g["days"] / 30.44
    return f"{'+' if g['pct'] >= 0 else ''}{round(g['pct'])} % za {_num(months)} mes."


def threshold_of(report: dict, v: dict) -> tuple[bool, dict | None, str]:
    """(threshold growth present, the calculated growth, where it comes from)."""
    g = growth(v.get("size_mm"), v.get("prev_size_mm"), report.get("exam_date"), v.get("prev_date"))
    if v.get("threshold"):
        return True, g, "označeno ručno"
    if v.get("prev_threshold"):
        return True, g, "utvrđen na ranijem pregledu (ostaje)"
    if g and g["threshold"] and not v.get("pseudo"):
        return True, g, "izračunato iz ranije veličine"
    return False, g, ""


def table_category(aphe_nonrim: bool, size: float, washout: bool, capsule: bool, threshold: bool) -> str:
    """The CT/MRI v2018 diagnostic table in our own words (research Part B 2.5): additional major features =
    nonperipheral washout, enhancing capsule, threshold growth."""
    n = int(bool(washout)) + int(bool(capsule)) + int(bool(threshold))
    if not aphe_nonrim:
        if size < 20:
            return "LR-4" if n >= 2 else "LR-3"
        return "LR-4" if n >= 1 else "LR-3"
    if size < 10:
        return "LR-4" if n >= 1 else "LR-3"
    if size < 20:
        if n == 0:
            return "LR-3"
        if n == 1 and capsule:
            return "LR-4"
        return "LR-5"
    return "LR-5" if n >= 1 else "LR-4"


def lrm_features(v: dict) -> list[str]:
    """The targetoid and other LR-M features of the observation, as words."""
    out = []
    if v.get("aphe") == "rim":
        out.append("rubno arterijsko pojačanje")
    if v.get("washout") == "peripheral":
        out.append("periferno ispiranje")
    out += [label_of(TARGETOID, x).lower() for x in as_list(v.get("targetoid"))]
    out += [label_of(NONTARGETOID, x).lower() for x in as_list(v.get("nontargetoid"))]
    return out


def evaluate_obs(report: dict, obs: dict, na: str | None = ...) -> dict:
    """{cat (calculated, None = no category), why: [steps], no_cat: reason, threshold, growth, table, notes: [screen
    notes]} for one observation."""
    v = obs.get("values") or {}
    out = {"cat": None, "why": [], "no_cat": None, "threshold": False, "growth": None, "table": None, "notes": []}
    if na is ...:
        na = not_applicable(report)
    if na:
        out["no_cat"] = na
        return out
    status = v.get("status") or "untreated"
    if status in NO_CAT:
        out["no_cat"] = NO_CAT[status]
        return out
    thr, g, src = threshold_of(report, v)
    out.update(threshold=thr, growth=g)
    if g and g["subthreshold"] and "subthreshold" not in as_list(v.get("af_mal")):
        out["notes"].append(f"Rast ispod praga ({growth_text(g)}): razmotrite pomoćnu osobinu „Rast ispod praga”.")
    if g and g["threshold"] and v.get("pseudo") and not thr:
        out["notes"].append("Izračunat prag rasta nije uračunat (moguća pseudolezija).")
    # step 1 (coordinator 10 Dec 2026, point 6 and the Core p.22: LR-M only when the table does not give LR-5)
    if v.get("nc"):
        out["cat"] = "LR-NC"
        out["why"].append("ključne faze nedostaju ili su loše")
        return out
    if v.get("tiv") == "definite":
        out["cat"] = "LR-TIV"
        out["why"].append("sigurno tkivo koje se prebojava u lumenu vene")
        return out
    benign = v.get("benign") or "none"
    if benign in ("definite", "disappeared"):
        cat = "LR-1"
        out["why"].append("sigurno benigna promena" if benign == "definite" else "promena je spontano nestala")
    elif benign in ("probable", "distinctive"):
        cat = "LR-2"
        out["why"].append("verovatno benigna promena" if benign == "probable" else "izdvojen nodus bez malignih osobina")
    else:
        size = number(v.get("size_mm"))
        if size is None:
            out["notes"].append("Upišite veličinu – bez nje tabela ne može da se primeni.")
            return out
        aphe = v.get("aphe") == "nonrim"
        wash = v.get("washout") == "nonperipheral"
        cap = bool(v.get("capsule"))
        table = table_category(aphe, size, wash, cap, thr)
        out["table"] = table
        feats = [x for x, on in (("ne-rubno arterijsko pojačanje", aphe), ("ne-periferno ispiranje", wash),
                                 ("kapsula", cap), (f"prag rasta ({src})", thr)) if on]
        band = "< 10 mm" if size < 10 else "10–19 mm" if size < 20 else "≥ 20 mm"
        lrm = lrm_features(v)
        if lrm and table != "LR-5":
            out["cat"] = "LR-M"
            out["why"].append("osobine LR-M: " + ", ".join(lrm))
            return out
        if lrm:
            out["notes"].append("Osobine LR-M su prisutne (" + ", ".join(lrm) + "), ali su ispunjeni kriterijumi "
                                "LR-5, pa je kategorija LR-5 (ACR). Ako niste sigurni, izaberite „Nesigurno između "
                                "LR-5 i LR-M”.")
        cat = table
        out["why"].append(f"tabela: veličina {band}; " + (", ".join(feats) if feats else "bez glavnih osobina"))
    # step 2: ancillary features (optional)
    if v.get("apply_af", True) is not False:
        mal = as_list(v.get("af_mal")) + as_list(v.get("af_hcc"))
        ben = as_list(v.get("af_ben"))
        n = _NUM[cat]
        if mal and not ben and n < 4:
            cat = _CAT[n + 1]
            out["why"].append("pomoćne osobine u prilog maligniteta: jedan stepen više (najviše LR-4)")
        elif ben and not mal and n > 1:
            cat = _CAT[n - 1]
            out["why"].append("pomoćne osobine u prilog benigne promene: jedan stepen niže")
        elif mal and ben:
            out["why"].append("pomoćne osobine obe vrste: bez promene")
    # step 3: tie-break
    pair = UNSURE_PICK.get(v.get("unsure") or "none")
    if pair:
        if cat in pair[:2]:
            if cat != pair[2]:
                out["why"].append(f"nesigurno između {pair[0]} i {pair[1]}: manja sigurnost")
            cat = pair[2]
        else:
            out["notes"].append(f"„Nesigurno između {pair[0]} i {pair[1]}” ne odnosi se na izračunatu kategoriju "
                                f"{cat} i nije primenjeno.")
    out["cat"] = cat
    return out


def final_category(report: dict, obs: dict, ev: dict | None = None) -> str | None:
    """The doctor's category when set (and a category may be given at all), else the calculated one."""
    ev = ev if ev is not None else evaluate_obs(report, obs)
    if ev["no_cat"]:
        return None
    fin = obs.get("cat_final")
    return fin if fin in CATS else ev["cat"]


def evaluate(report: dict) -> dict:
    """{n: evaluate_obs + final, advice} for every observation, plus 'na' (the reason no category applies)."""
    na = not_applicable(report)
    out = {"na": na}
    for o in report.get("observations") or []:
        ev = evaluate_obs(report, o, na)
        ev["final"] = final_category(report, o, ev)
        ev["advice"] = advice(o, ev["final"])
        out[o.get("n")] = ev
    return out


def tiv_cause(v: dict) -> str:
    return TIV_CAUSE.get(v.get("tiv_contig") or "other", TIV_CAUSE["other"])


def advice(obs: dict, cat: str | None) -> str:
    if cat is None:
        return ""
    v = obs.get("values") or {}
    if cat == "LR-TIV":
        veins = ", ".join(label_of(TIV_VESSELS, x).lower() for x in as_list(v.get("tiv_vessels"))) or "vena nije navedena"
        return ADVICE["LR-TIV"].format(veins=veins, cause=tiv_cause(v))
    return ADVICE.get(cat, "")


def highest(report: dict, ev: dict | None = None) -> str | None:
    ev = ev if ev is not None else evaluate(report)
    cats = [ev[o.get("n")]["final"] for o in report.get("observations") or [] if ev.get(o.get("n"))]
    cats = [c for c in cats if c]
    return max(cats, key=lambda c: SEVERITY[c]) if cats else None


# ------------------------------------------------------------------------------------------------ AFP
def afp_setting(get_setting) -> dict:
    """{unit, low, high} of the Administrator (defaults: µg/L, no limits – the program invents none)."""
    try:
        raw = json.loads(get_setting(AFP_KEY) or "{}")
    except (TypeError, ValueError):
        raw = {}
    raw = raw if isinstance(raw, dict) else {}
    return {"unit": str(raw.get("unit") or "µg/L").strip(), "low": str(raw.get("low") or "").strip(),
            "high": str(raw.get("high") or "").strip()}


def save_afp_setting(set_setting, user, unit: str, low: str, high: str) -> dict:
    if not (user is None or user.can("settings")):
        raise LiradsError("Referentni opseg AFP menja samo administrator.")
    rows = TL.validate([{"id": "afp", "name": "AFP", "unit": unit, "low": low, "high": high}])
    r = {"unit": rows[0]["unit"] or "µg/L", "low": rows[0]["low"], "high": rows[0]["high"]}
    set_setting(AFP_KEY, json.dumps(r, ensure_ascii=False))
    return r


def save_risk_setting(set_setting, user, on: bool) -> None:
    if not (user is None or user.can("settings")):
        raise LiradsError("Ovo podešavanje menja samo administrator.")
    set_setting(RISK_KEY, "1" if on else "0")


def afp_row(saved: dict | None, setting: dict) -> dict:
    """The AFP row of the form: a filled saved row keeps its own unit and range; else a new row from the setting."""
    if isinstance(saved, dict) and TL.filled(saved):
        return dict(saved)
    return TL.row_from({"id": "afp", "name": "AFP", **setting})


def afp_line(report: dict) -> str:
    row = report.get("afp")
    if not isinstance(row, dict) or not TL.filled(row):
        return ""
    return f"AFP: {TL.row_text(dict(row, name='')).strip()}."


# ------------------------------------------------------------------------------------------------ a report
def blank(patient: str = "", exam_date: str | None = None, doctor: str = "") -> dict:
    return {"id": None, "patient_id": patient, "exam_date": exam_date or date.today().isoformat(), "doctor": doctor,
            "status": "draft", "kind": KIND_CTMR, "answers": {}, "comments": {}, "observations": [],
            "no_obs": False, "advice_none": True, "afp": None, "report_text": None, "lr_max": None, "version": 0,
            "rules": RULES}


def new_obs(n: int) -> dict:
    """cat_final: the doctor's category (None = the calculated one); reason: why; advice_print: print the advice."""
    return {"n": n, "values": {"status": "untreated", "apply_af": True}, "cat_final": None, "reason": "",
            "advice_print": True}


def next_n(observations: list[dict]) -> int:
    """Observation numbers stay fixed across examinations: a new one takes the next free number."""
    return max((int(o.get("n") or 0) for o in observations), default=0) + 1


def observations_from(previous: dict, exam_date: str | None = None) -> list[dict]:
    """„Preuzmi lezije”: the observations of the previous signed report with the same numbers and segments; the old
    size and date become the previous size and date (threshold growth, unrounded), threshold growth already found
    stays (Core: once present it stays present); the features and the category are described anew. Observations
    without a category there (treated, proven by pathology) keep their status."""
    out = []
    prev_ev = evaluate(previous)
    for o in previous.get("observations") or []:
        v = o.get("values") or {}
        no = new_obs(o.get("n") or next_n(out))
        nv = no["values"]
        for k in ("segments", "series"):
            if _filled(v.get(k)):
                nv[k] = v[k] if not isinstance(v[k], list) else list(v[k])
        if v.get("status") in NO_CAT or v.get("status") == "path_hep":
            nv["status"] = v["status"]
        if number(v.get("size_mm")) is not None:
            nv["prev_size_mm"] = v["size_mm"]
            nv["prev_date"] = previous.get("exam_date")
        e = prev_ev.get(o.get("n")) or {}
        if e.get("threshold"):
            nv["prev_threshold"] = True
        if e.get("final"):
            nv["prev_cat"] = e["final"]
        nv["prev_report"] = previous.get("id")
        out.append(no)
    return out


def missing(report: dict) -> list[tuple[str, str]]:
    """What must be filled (or is contradictory) before signing: (key or 'o<n>.<key>', text)."""
    out = []
    a = report.get("answers") or {}
    if not valid_patient_id(report.get("patient_id")):
        out.append(("patient_id", "ID pacijenta (broj od 1 do 999999)"))
    if _iso(report.get("exam_date")) is None:
        out.append(("exam_date", "Datum pregleda"))
    if age_of(report) is None:
        out.append(("age_years", "Starost pacijenta (navršene godine)"))
    if not as_list(a.get("risk")):
        out.append(("risk", "Grupa visokog rizika (razlog)"))
    if not _filled(a.get("modality")):
        out.append(("modality", "Metoda (CT ili MR i kontrastno sredstvo)"))
    phases = as_list(a.get("phases"))
    if not phases:
        out.append(("phases", "Urađene faze"))
    if a.get("modality") == "mri_hba" and "hbp" in phases and not _filled(a.get("hbp_ok")):
        out.append(("hbp_ok", "Hepatobilijarna faza: adekvatna ili ne"))
    if a.get("modality") != "mri_hba" and any(p in phases for p in ("transitional", "hbp")):
        out.append(("phases", "Prelazna i hepatobilijarna faza postoje samo uz hepatobilijarno sredstvo"))
    if not _filled(a.get("adequacy")):
        out.append(("adequacy", "Kvalitet pregleda"))
    elif a.get("adequacy") in ("limited", "inadequate") and not _filled((report.get("comments") or {}).get("adequacy")):
        out.append(("adequacy", "Kvalitet pregleda: razlog ograničenja u komentaru"))
    obs = report.get("observations") or []
    if not obs and not report.get("no_obs"):
        out.append(("observations", "Opservacije: dodajte opservaciju ili označite „Bez opservacija u jetri”"))
    ev = evaluate(report)
    ns = [o.get("n") for o in obs]
    for o in obs:
        v, n = o.get("values") or {}, o.get("n")
        e = ev.get(n) or {}
        if ns.count(n) > 1:
            out.append((f"o{n}.n", f"Opservacija {n}: broj se ponavlja"))
        if not as_list(v.get("segments")):
            out.append((f"o{n}.segments", f"Opservacija {n}: segment"))
        if number(v.get("size_mm")) is None and v.get("benign") != "disappeared":
            out.append((f"o{n}.size_mm", f"Opservacija {n}: veličina u mm"))
        if e.get("no_cat"):
            continue
        if v.get("tiv") == "definite":
            if not as_list(v.get("tiv_vessels")):
                out.append((f"o{n}.tiv_vessels", f"Opservacija {n}: zahvaćene vene (tumor u veni)"))
            if not _filled(v.get("tiv_contig")):
                out.append((f"o{n}.tiv_contig", f"Opservacija {n}: na šta se nastavlja tumor u veni"))
        if (v.get("benign") or "none") != "none" and v.get("benign") != "distinctive" \
                and not _filled(v.get("benign_entity")) and v.get("benign") != "disappeared":
            out.append((f"o{n}.benign_entity", f"Opservacija {n}: vrsta benigne promene"))
        if v.get("benign") == "distinctive":
            if (number(v.get("size_mm")) or 0) >= 20:
                out.append((f"o{n}.benign", f"Opservacija {n}: izdvojen nodus bez malignih osobina mora biti manji "
                                            "od 20 mm (20 mm i više: LR-3 ili više)"))
            if as_list(v.get("af_mal")) or as_list(v.get("af_hcc")) or lrm_features(v) \
                    or v.get("aphe") == "nonrim" or v.get("washout") == "nonperipheral" or v.get("capsule"):
                out.append((f"o{n}.benign", f"Opservacija {n}: izdvojen nodus bez malignih osobina ne sme imati "
                                            "glavne osobine, osobine LR-M ni pomoćne osobine u prilog maligniteta"))
        if v.get("washout") == "nonperipheral" and a.get("modality") == "mri_hba" and "pvp" not in phases:
            out.append((f"o{n}.washout", f"Opservacija {n}: uz gadoksetat ispiranje se ocenjuje samo u portnoj "
                                         "venskoj fazi, a ona nije označena kao urađena"))
        if a.get("modality") != "mri_hba":
            bad = [x for x in as_list(v.get("af_mal")) if x in ("tp", "hbp")] + \
                  [x for x in as_list(v.get("af_ben")) if x == "hbp"] + \
                  [x for x in as_list(v.get("targetoid")) if x == "hbp"]
            if bad:
                out.append((f"o{n}.af_mal", f"Opservacija {n}: osobine prelazne i hepatobilijarne faze postoje samo "
                                            "uz hepatobilijarno sredstvo"))
        if "other" in as_list(v.get("nontargetoid")) and not _filled(v.get("note")):
            out.append((f"o{n}.note", f"Opservacija {n}: navedite drugu osobinu maligniteta u napomeni"))
        fin = e.get("final")
        if fin is None:
            out.append((f"o{n}.cat", f"Opservacija {n}: kategorija"))
            continue
        if o.get("cat_final") in CATS and o["cat_final"] != e.get("cat") and not (o.get("reason") or "").strip():
            out.append((f"o{n}.reason", f"Opservacija {n}: razlog promene {e.get('cat') or 'izračunate kategorije'} "
                                        f"u {o['cat_final']}"))
        if fin == "LR-5" and (number(v.get("size_mm")) or 0) < 10:
            out.append((f"o{n}.cat", f"Opservacija {n}: LR-5 nije moguća ispod 10 mm"))
        if fin == "LR-M" and not _filled(v.get("etiology")):
            out.append((f"o{n}.etiology", f"Opservacija {n}: verovatna etiologija (LR-M)"))
        if fin == "LR-TIV" and v.get("tiv") != "definite" and not as_list(v.get("tiv_vessels")):
            out.append((f"o{n}.tiv_vessels", f"Opservacija {n}: zahvaćene vene (LR-TIV)"))
    return out


# ------------------------------------------------------------------------------------------------ the report text
def _lc(s: str) -> str:
    s = str(s or "")
    return s[0].lower() + s[1:] if len(s) > 1 and s[0].isupper() and s[1].islower() else s


def _with_comment(text: str, comment: str | None) -> str:
    c = (comment or "").strip()
    if not c:
        return text
    return f"{text} ({c})" if text else f"({c})"


def heading(report: dict) -> str:
    return f"CT/MR JETRE – {EDITIONS.get(report.get('rules') or RULES, EDITION)}"


def _labels(field: TField, values) -> str:
    return ", ".join(_lc(label_of(field, x)) for x in as_list(values))


def segments_text(v: dict) -> str:
    segs = as_list(v.get("segments"))
    if not segs:
        return ""
    return ("segment " if len(segs) == 1 else "segmenti ") + ", ".join(segs)


def obs_text(report: dict, o: dict, ev: dict) -> list[str]:
    v, n = o.get("values") or {}, o.get("n")
    head = [x for x in (segments_text(v),
                        f"serija/slika {v['series'].strip()}" if _filled(v.get("series")) else "") if x]
    size = number(v.get("size_mm"))
    line = f"Opservacija {n}" + (f" ({'; '.join(head)})" if head else "") + ":"
    parts = []
    if size is not None:
        parts.append(f"{_num(size)} mm")
    status = v.get("status") or "untreated"
    if status != "untreated":
        parts.append(_lc(label_of(STATUS, status).split(" (")[0]))
    if v.get("benign") and v["benign"] != "none":
        b = _lc(label_of(BENIGN, v["benign"]).split(" (LR")[0])
        if _filled(v.get("benign_entity")):
            b += f" – {_lc(label_of(BENIGN_ENTITY, v['benign_entity']))}"
        parts.append(b)
    major = []
    if v.get("aphe") == "nonrim":
        major.append("ne-rubno arterijsko pojačanje")
    if v.get("washout") == "nonperipheral":
        major.append("ne-periferno ispiranje")
    if v.get("capsule"):
        major.append("kapsula koja se prebojava")
    if ev.get("threshold"):
        g = ev.get("growth")
        major.append("prag rasta" + (f" ({_num(number(v.get('prev_size_mm')))} mm {date_label(_iso(v.get('prev_date')))}"
                                     f" → {growth_text(g)})" if g else ""))
    elif ev.get("growth"):
        g = ev["growth"]
        parts.append(f"ranije {_num(number(v.get('prev_size_mm')))} mm ({date_label(_iso(v.get('prev_date')))}), "
                     f"promena {growth_text(g)}")
    if major:
        parts.append("glavne osobine: " + ", ".join(major))
    elif not ev.get("no_cat") and (v.get("benign") or "none") == "none" and v.get("tiv") != "definite" \
            and not v.get("nc"):
        parts.append("bez glavnih osobina")
    lrm = lrm_features(v)
    if lrm:
        parts.append("osobine LR-M: " + ", ".join(lrm))
    if v.get("tiv") == "definite":
        veins = _labels(TIV_VESSELS, v.get("tiv_vessels"))
        parts.append("tumor u veni" + (f" ({veins})" if veins else "") + f", {tiv_cause(v)}")
    elif v.get("tiv") == "suspected":
        parts.append("sumnja na tumor u veni, nije sigurno")
    afs = []
    for fld, word in ((AF_MAL, "u prilog maligniteta"), (AF_HCC, "u prilog HCC"), (AF_BEN, "u prilog benigne promene")):
        if as_list(v.get(fld.key)):
            afs.append(f"{word}: {_labels(fld, v.get(fld.key))}")
    if afs:
        parts.append("pomoćne osobine " + "; ".join(afs)
                     + (" (nisu primenjene na kategoriju)" if v.get("apply_af", True) is False else ""))
    if v.get("nc"):
        parts.append("ključne faze nedostaju ili su loše")
    if _filled(v.get("etiology")):
        parts.append(f"verovatna etiologija: {v['etiology'].strip()}")
    if _filled(v.get("note")):
        parts.append(v["note"].strip())
    out = [line + " " + ("; ".join(parts) + "." if parts else "")]
    if ev.get("no_cat"):
        out.append(f"Bez LI-RADS kategorije: {ev['no_cat']}.")
        return [x.rstrip() for x in out]
    fin = ev.get("final")
    if fin:
        t = f"Kategorija: {fin} ({NAMES[fin]})"
        if o.get("cat_final") in CATS and o["cat_final"] != ev.get("cat"):
            t += f"; izračunata {ev.get('cat') or '—'}, razlog lekara: {(o.get('reason') or '').strip()}"
        out.append(t + ".")
        if o.get("advice_print", True) is not False and ev.get("advice"):
            out.append(f"Preporuka: {ev['advice']}")
    return out


def report_text(report: dict, names: dict | None = None) -> str:
    """The report as plain text (shown, copied, stored at the signature). No risk percentage, no code."""
    names = names or {}
    a, c = report.get("answers") or {}, report.get("comments") or {}
    who = report.get("finalized_by") or report.get("doctor") or ""
    age = age_of(report)
    lines = [heading(report),
             (f"ID pacijenta: {report.get('patient_id') or '—'}      "
              f"Datum pregleda: {date_label(report.get('exam_date'))}"
              + (f"      Starost: {age} god." if age is not None else "")),
             f"Lekar: {names.get(who, who) or '—'}", ""]
    if _filled(a.get("indication")):
        lines.append(_with_comment(f"Indikacija: {a['indication'].strip()}", c.get("indication")).rstrip(".") + ".")
    risk = _labels(RISK, a.get("risk"))
    if risk or a.get("excluded"):
        t = "Grupa visokog rizika: " + (risk or "nije navedena")
        if a.get("excluded"):
            t += f"; {_lc(EXCLUDED.label)}"
        lines.append(_with_comment(t, c.get("risk")) + ".")
    tech = []
    if _filled(a.get("modality")):
        tech.append(label_of(MODALITY, a["modality"]))
    if as_list(a.get("phases")):
        tech.append("faze i sekvence: " + _labels(PHASES, a.get("phases")))
    if _filled(a.get("hbp_ok")) and "hbp" in as_list(a.get("phases")):
        tech.append("hepatobilijarna faza " + _lc(label_of(HBP_OK, a["hbp_ok"]).split(" –")[0]))
    if _filled(a.get("adequacy")):
        tech.append(_with_comment("kvalitet " + _lc(label_of(ADEQUACY, a["adequacy"]).split(" (")[0]), c.get("adequacy")))
    if _filled(a.get("tech_note")):
        tech.append(a["tech_note"].strip())
    if tech:
        lines.append("Tehnika: " + "; ".join(tech) + ".")
    if _filled(a.get("comparison")):
        lines.append(f"Poređenje: {a['comparison'].strip().rstrip('.')}.")
    if afp_line(report):
        lines.append(afp_line(report))
    lines.append("")
    ev = evaluate(report)
    na = ev.get("na")
    if na:
        lines += [ADVICE_NA.format(reason=na), ""]
    obs = report.get("observations") or []
    if obs:
        for o in obs:
            lines += obs_text(report, o, ev.get(o.get("n")) or {})
            lines.append("")
    elif report.get("no_obs"):
        lines.append("U jetri nema opservacija.")
        if report.get("advice_none", True) is not False and not na:
            lines.append(f"Preporuka: {ADVICE_NONE}")
        lines.append("")
    summary = [f"opservacija {o.get('n')}: {ev[o.get('n')]['final']}" for o in obs
               if (ev.get(o.get("n")) or {}).get("final")]
    concl = _with_comment(str(a.get("conclusion") or "").strip(), c.get("conclusion"))
    if concl or summary:
        tail = "; ".join(summary) + "." if summary else ""
        text = (concl.rstrip(".") + ". " if concl else "") + (tail[:1].upper() + tail[1:] if concl else tail)
        lines.append("ZAKLJUČAK: " + text[0].upper() + text[1:])
    text = "\n".join(lines).rstrip() + "\n"
    if report.get("status") == "final" and report.get("finalized_at"):
        at = datetime.fromisoformat(report["finalized_at"])
        text += f"\nElektronski potpisao: {names.get(who, who)}, {at:%d.%m.%Y. %H:%M}\n"
    return text


def report_html(report: dict, names: dict | None = None) -> str:
    """The page for the printer and the PDF: black on white, like every printed page of the program."""
    text = report.get("report_text") if report.get("status") == "final" and report.get("report_text") \
        else report_text(report, names)
    lines = text.splitlines()
    title, rest = (lines[0], lines[1:]) if lines else ("", [])
    draft = "" if report.get("status") == "final" else "<p><b>NACRT – izveštaj nije potpisan</b></p>"
    body = "".join(f"<p>{escape(x).replace('  ', '&nbsp; ')}</p>" if x.strip() else "<p>&nbsp;</p>" for x in rest)
    return f"<html><body><p>{escape(TITLE)}</p><h3>{escape(title)}</h3>{draft}{body}</body></html>"


def short_title(r: dict, names: dict | None = None) -> str:
    """„CT/MR jetre 10.12.2026. · dr X · LI-RADS LR-5” (lists, the Radiologija tab)."""
    names = names or {}
    who = r.get("finalized_by") or r.get("doctor") or ""
    m = {"ct": "CT", "mri_eca": "MR", "mri_hba": "MR"}.get((r.get("answers") or {}).get("modality"), "CT/MR")
    cat = r.get("lr_max")
    return (f"{m} jetre {date_label(r.get('exam_date'))} · {names.get(who, who)}"
            + (f" · LI-RADS {cat}" if cat else " · LI-RADS"))


# ------------------------------------------------------------------------------------------------ the database
SCHEMA = """
CREATE TABLE IF NOT EXISTS lirads_reports (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    kind         TEXT NOT NULL DEFAULT 'ctmr',  -- ctmr (CT/MRI diagnosis); later us, tra
    patient_id   TEXT NOT NULL,                 -- hospital patient ID, 1-999999 (never a name)
    exam_date    TEXT NOT NULL,                 -- ISO date of the examination
    doctor       TEXT,                          -- username of the doctor reporting it
    status       TEXT NOT NULL DEFAULT 'draft', -- draft | final
    lr_max       TEXT,                          -- the most serious final category of the report (list, tab)
    data         TEXT NOT NULL,                 -- JSON: rules, answers, comments, observations, afp, no_obs
    report_text  TEXT,                          -- the signed text
    created_by   TEXT, created_at TEXT, updated_by TEXT, updated_at TEXT,
    finalized_by TEXT, finalized_at TEXT,
    version      INTEGER NOT NULL DEFAULT 1     -- every save adds one (a save over a newer version is refused)
);
CREATE INDEX IF NOT EXISTS lirads_reports_patient ON lirads_reports (patient_id);
CREATE INDEX IF NOT EXISTS lirads_reports_date ON lirads_reports (exam_date);
CREATE INDEX IF NOT EXISTS lirads_reports_updated ON lirads_reports (updated_at);
CREATE TABLE IF NOT EXISTS lirads_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL,
    at        TEXT NOT NULL,
    user      TEXT,
    action    TEXT NOT NULL,                    -- created | saved | finalized | reopened
    reason    TEXT,
    snapshot  TEXT                              -- the report as it was after the action (JSON)
);
CREATE INDEX IF NOT EXISTS lirads_log_report ON lirads_log (report_id);
"""


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def may_edit(user) -> bool:
    return user is None or user.can(PERM)


def may_reopen(user, report: dict, now: datetime | None = None) -> bool:
    """A signed report back to a draft: the Administrator always; the doctor who signed it, for REOPEN_DAYS days."""
    if report.get("status") != "final":
        return False
    if user is None or user.can(PERM_REOPEN):
        return True
    if not user.can(PERM_REOPEN_OWN) or report.get("finalized_by") != user.username:
        return False
    try:
        limit = datetime.fromisoformat(report.get("finalized_at") or "") + timedelta(days=REOPEN_DAYS)
    except ValueError:
        return False
    return (now or datetime.now()) <= limit


def _stamped(report: dict) -> dict:
    """The observations with what was calculated at this save (cat_calc), so the log keeps the calculated value
    beside the doctor's own."""
    ev = evaluate(report)
    obs = []
    for o in report.get("observations") or []:
        e = ev.get(o.get("n")) or {}
        obs.append(dict(o, cat_calc=e.get("cat"), no_cat=e.get("no_cat")))
    afp = report.get("afp")
    return {"rules": report.get("rules") or RULES, "answers": report.get("answers") or {},
            "comments": report.get("comments") or {}, "observations": obs, "no_obs": bool(report.get("no_obs")),
            "advice_none": report.get("advice_none", True) is not False,
            "afp": dict(afp) if isinstance(afp, dict) and TL.filled(afp) else None}


class LiradsStore:
    def __init__(self, conn):
        self.conn = conn
        conn.executescript(SCHEMA)

    # ---------------------------------------------------------------- reading
    def _row(self, r) -> dict | None:
        if r is None:
            return None
        d = dict(r)
        try:
            data = json.loads(d.pop("data") or "{}")
        except ValueError:
            data = {}
        d["rules"] = data.get("rules") or RULES
        for k in ("answers", "comments"):
            d[k] = data.get(k) or {}
        d["observations"] = data.get("observations") or []
        d["no_obs"] = bool(data.get("no_obs"))
        d["advice_none"] = data.get("advice_none", True) is not False
        d["afp"] = data.get("afp") if isinstance(data.get("afp"), dict) else None
        return d

    def get(self, report_id: int) -> dict | None:
        return self._row(self.conn.execute("SELECT * FROM lirads_reports WHERE id=?", (report_id,)).fetchone())

    def list(self, search: str = "", limit: int = 300) -> list[dict]:
        """The newest examinations first; search = a patient ID (or its start)."""
        s = re.sub(r"\D", "", search or "")
        sql = "SELECT id, kind, patient_id, exam_date, doctor, status, lr_max, updated_at FROM lirads_reports"
        args: list = []
        if s:
            sql += " WHERE patient_id LIKE ?"
            args.append(f"{int(s)}%" if s.strip("0") else s + "%")
        sql += " ORDER BY exam_date DESC, id DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self.conn.execute(sql, args)]

    def of_patient(self, patient: str) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM lirads_reports WHERE patient_id=? ORDER BY exam_date DESC, id DESC",
                                 (patient_id(patient),))
        return [self._row(r) for r in rows]

    def previous(self, patient: str, before_id: int | None = None, exam_date: str | None = None) -> dict | None:
        """The newest SIGNED CT/MRI report of the patient other than before_id, on or before exam_date."""
        for r in self.of_patient(patient):
            if r["id"] == before_id or r.get("status") != "final" or r.get("kind") != KIND_CTMR:
                continue
            if exam_date and (r.get("exam_date") or "") > exam_date:
                continue
            return r
        return None

    def stamp(self) -> tuple:
        return tuple(self.conn.execute("SELECT COUNT(*), MAX(updated_at), MAX(id) FROM lirads_reports").fetchone())

    def log(self, report_id: int) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT at, user, action, reason, snapshot FROM lirads_log WHERE report_id=? ORDER BY id", (report_id,))]

    # ---------------------------------------------------------------- writing
    def _log(self, report_id: int, user, action: str, reason: str | None = None) -> None:
        snap = self.get(report_id)
        self.conn.execute("INSERT INTO lirads_log (report_id, at, user, action, reason, snapshot)"
                          " VALUES (?,?,?,?,?,?)",
                          (report_id, _now(), getattr(user, "username", None), action, reason,
                           json.dumps(snap, ensure_ascii=False, default=str)))

    @staticmethod
    def _check(report: dict) -> tuple[str, str]:
        pid = patient_id(report.get("patient_id"))
        day = _iso(report.get("exam_date"))
        if day is None:
            raise LiradsError("Unesite datum pregleda.")
        return pid, day

    def save(self, report: dict, user=None) -> dict:
        """A draft: new (id None) or over the version that was opened. Returns the stored report."""
        if not may_edit(user):
            raise LiradsError("LI-RADS izveštaj piše radiolog specijalista (ili administrator).")
        pid, day = self._check(report)
        report = dict(report, exam_date=day)
        data = _stamped(report)
        top = highest(report)
        now, who = _now(), getattr(user, "username", None)
        doctor = report.get("doctor") or who
        blob = json.dumps(data, ensure_ascii=False)
        kind = report.get("kind") or KIND_CTMR
        with self.conn:
            if report.get("id") is None:
                cur = self.conn.execute(
                    "INSERT INTO lirads_reports (kind, patient_id, exam_date, doctor, status, lr_max, data,"
                    " created_by, created_at, updated_by, updated_at, version)"
                    " VALUES (?,?,?,?,'draft',?,?,?,?,?,?,1)",
                    (kind, pid, day, doctor, top, blob, who, now, who, now))
                rid = cur.lastrowid
                self._log(rid, user, "created")
            else:
                rid = report["id"]
                old = self.get(rid)
                if old is None:
                    raise LiradsError("Izveštaj više ne postoji.")
                if old["status"] == "final":
                    raise ConflictError("Izveštaj je u međuvremenu potpisan – izmene nisu sačuvane.")
                if old["version"] != report.get("version"):
                    raise ConflictError(f"Izveštaj je u međuvremenu sačuvao {old.get('updated_by') or 'drugi korisnik'}"
                                        f" ({old.get('updated_at') or ''}) – vaše izmene nisu sačuvane.")
                self.conn.execute(
                    "UPDATE lirads_reports SET patient_id=?, exam_date=?, doctor=?, lr_max=?, data=?, updated_by=?,"
                    " updated_at=?, version=version+1 WHERE id=?",
                    (pid, day, doctor, top, blob, who, now, rid))
                self._log(rid, user, "saved")
        return self.get(rid)

    def finalize(self, report: dict, user=None, names: dict | None = None) -> dict:
        """Saves and signs: the report must be complete (missing()); the signer becomes the doctor."""
        if not may_edit(user):
            raise LiradsError("LI-RADS izveštaj potpisuje radiolog specijalista (ili administrator).")
        gaps = missing(report)
        if gaps:
            raise LiradsError("Nedostaje: " + "; ".join(t for _k, t in gaps[:6]) + ("…" if len(gaps) > 6 else ""))
        who = getattr(user, "username", None)
        stored = self.save(dict(report, doctor=who or report.get("doctor")), user)
        now = _now()
        stored.update(status="final", finalized_by=who, finalized_at=now)
        text = report_text(stored, names)
        with self.conn:
            cur = self.conn.execute("UPDATE lirads_reports SET status='final', finalized_by=?, finalized_at=?,"
                                    " report_text=?, updated_by=?, updated_at=?, version=version+1"
                                    " WHERE id=? AND version=?",
                                    (who, now, text, who, now, stored["id"], stored["version"]))
            if cur.rowcount != 1:
                raise ConflictError("Izveštaj je u međuvremenu promenjen – potpis nije sačuvan.")
            self._log(stored["id"], user, "finalized")
        return self.get(stored["id"])

    def reopen(self, report_id: int, user=None, reason: str = "") -> dict:
        """A signed report back to a draft (may_reopen); the signed text stays in lirads_log."""
        r = self.get(report_id)
        if r is None:
            raise LiradsError("Izveštaj više ne postoji.")
        if not may_reopen(user, r):
            raise LiradsError(f"Potpisan izveštaj menja radiolog koji ga je potpisao (do {REOPEN_DAYS} dana) ili "
                              "administrator.")
        if not reason.strip():
            raise LiradsError("Navedite razlog izmene potpisanog izveštaja.")
        who = getattr(user, "username", None)
        with self.conn:
            self.conn.execute("UPDATE lirads_reports SET status='draft', finalized_by=NULL, finalized_at=NULL,"
                              " report_text=NULL, updated_by=?, updated_at=?, version=version+1 WHERE id=?",
                              (who, _now(), report_id))
            self._log(report_id, user, "reopened", reason.strip())
        return self.get(report_id)
