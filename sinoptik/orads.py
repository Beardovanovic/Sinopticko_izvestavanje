"""O-RADS ultrasound (ovaries and adnexa), edition US v2022: the form, the calculation and the store (no Qt here).

Bojan, 10 Dec 2026: reports are written by radiologists (the imaging centre window) and gynaecologists (their own level
„Ginekolog” and workplace, whose window opens only this report). Coordinator's plan /mnt/project-files/rads/
plan-integracije.md, step 2; research /mnt/project-files/rads/orads-lirads-istrazivanje.md Part A (sections 1, 6, 7).

- One report is one pelvic ultrasound examination: once per report the menopausal status and age, an optional
  pregnancy tick, CA-125 and HE4 typed with the Administrator's reference ranges (LAB_KEY, thyroid_lab model; never
  interpreted, they change no category or advice line), technique, adequacy (inadequate = O-RADS 0), ascites
  and peritoneal nodules; then any number of lesions, each with side, kind and the descriptors its kind needs.
- The program CALCULATES the category 0-5 of each lesion (category()); the report category is the highest. The doctor
  may change a lesion's category only with a written reason; the calculated and the final value are both stored,
  logged and printed.
- Advice lines (offered(), report_offered()) come from category x menopausal status x size x kind of lesion, each
  with a tick to print. Our own Serbian wording: no ACR table, figure or lexicon text is copied (copyright).
- No risk percentages shown or printed by default (RISK_KEY, Administrator, on screen only); no MKB-10 code; under 18
  no scoring, a note instead. Patient = hospital patient ID only (imaging.patient_id), never a name.
- The edition the report was scored with is stored in every report (data["rules"] = RULES); a signed report keeps its
  stored text, so later rule changes never alter it.

Sources (content, paraphrased): ACR O-RADS US v2022 Assessment Categories (Nov 2022), Governing Concepts, Lexicon
(rev. Jan 2023), v2022 Updates; Strachowski et al., Radiology 2023;308:e230685.

Stable API:
    OradsStore(conn): list(search, limit) / get(id) / of_patient(pid) / save(report, user) / finalize(report, user)
                      / reopen(id, user, reason) / log(id) / stamp()
    blank() / new_lesion(n) / meno_class(answers) / category(values, report) / report_category(report)
    offered(report, lesion) / report_offered(report) / evaluate(report) / missing(report) / report_text(report, names)
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import escape

from . import storage
from . import thyroid_lab as TL
from .imaging import PATIENT_ID_RULE, ImagingError, date_label, number, valid_patient_id  # noqa: F401
from .imaging import mm_fields, size_gaps, size_mm
from .imaging import patient_id as _patient_id

RULES = "US v2022"                 # the edition every report is scored with (stored in data["rules"])
EDITION = "O-RADS US v2022"
TITLE = "O-RADS ultrazvuk"
HEADING = "ULTRAZVUK MALE KARLICE – JAJNICI I ADNEKSE (O-RADS US v2022)"

PERM_EDIT, PERM_SIGN = "orads_report", "orads_sign"
PERM_REOPEN, PERM_REOPEN_OWN = "orads_reopen", "orads_reopen_own"
PERM_PRINT = "orads_print"         # Bojan, 10 Dec 2026: specialists only, residents have no access at all
REOPEN_DAYS = 3
CHILD_AGE = 18                     # under 18: no scoring (O-RADS is not validated for children)
RISK_KEY = "orads_show_risk"       # Administrator: "1" shows the risk bands on screen (never printed); default off


class OradsError(Exception):
    pass


class ConflictError(OradsError):
    """Someone saved the report since it was opened."""


def patient_id(text) -> str:
    try:
        return _patient_id(text)
    except ImagingError as e:
        raise OradsError(str(e)) from None


# ------------------------------------------------------------------------------------------------ fields
@dataclass(frozen=True)
class Opt:
    id: str
    label: str
    legacy: bool = False


@dataclass(frozen=True)
class TField:
    key: str
    label: str
    kind: str                      # radio | check | combo | text | mm | num
    options: tuple = ()
    hint: str = ""


def _o(*rows) -> tuple:
    return tuple(Opt(*r) for r in rows)


# ---------------------------------------------------------------- the examination
# Bojan, 10 Dec 2026 ("From date of last period"): the doctor types the date of the last period (month and year are
# enough) and the program works out the status against the exam date (meno_class); a tick switches to the age rule.
LMP = TField("lmp", "Poslednja menstruacija", "text", (),
             "Mesec i godina (npr. 03.2024), dan nije obavezan (15.03.2024). Program određuje menopauzni status: "
             "manje od 12 meseci = premenopauza; 1 do manje od 5 godina = rana postmenopauza; 5 godina ili više = "
             "kasna postmenopauza.")
MENO_UNKNOWN = TField("meno_unknown", "Menopauzni status", "check", _o(
    ("yes", "Nepoznato / materica uklonjena")),
    "Tada odlučuju godine: preko 50 godina = postmenopauza (51–54 rana, 55 i više kasna); 50 i manje = premenopauza.")
MENO = LMP                          # the field the missing list points to
AGE = TField("age", "Starost (godine)", "num", (),
             "Kod nepoznatog statusa: preko 50 godina = postmenopauza (51–54 rana, 55 i više kasna). "
             "Mlađe od 18 godina: kategorija se ne određuje.")
PREGNANT = TField("pregnant", "Trudnoća", "check", _o(("yes", "Pacijentkinja je trudna")))
INDICATION = TField("indication", "Indikacija / klinički podaci", "text")
TECHNIQUE = TField("technique", "Tehnika pregleda", "radio", _o(
    ("tv", "Transvaginalno"), ("ta", "Transabdominalno"), ("both", "Transvaginalno i transabdominalno")))
ADEQUACY = TField("adequacy", "Tehnička procena", "radio", _o(
    ("adequate", "Pregled adekvatan"),
    ("limited", "Ograničen, ali promene se mogu opisati"),
    ("inadequate", "Neadekvatan – jajnici / promene se ne mogu pouzdano prikazati")),
    "Neadekvatan pregled (gasovi, konstitucija, odbijen transvaginalni pregled, prevelika promena…): bez opisane "
    "promene ukupna kategorija je O-RADS 0. Promena koja se jasno vidi ipak dobija svoju kategoriju; promenu čija "
    "se obeležja ne mogu opisati označite u njoj – samo ona dobija O-RADS 0. Razlog upišite u komentar.")
# Bojan 12 Dec 2026 (card), ACR GC 2: "Most nonvisualized and all absent ovaries are classified as 'O-RADS: not
# applicable'". Empty = the ovary was seen.
_OVARY = _o(("not_seen", "Nije prikazan"), ("absent", "Odsutan (hirurški odstranjen)"))
OVARY_HINT = ("Samo kad se jajnik ne vidi ili ga nema: za tu stranu „O-RADS: ne primenjuje se”. Ako je prikaz jajnika "
              "bio neophodan zbog indikacije, izaberite i „Neadekvatan” (O-RADS 0).")
OVARY_R = TField("ovary_r", "Desni jajnik", "radio", _OVARY, OVARY_HINT)
OVARY_L = TField("ovary_l", "Levi jajnik", "radio", _OVARY, OVARY_HINT)
OVARY_WORD = {"ovary_r": "Desni jajnik", "ovary_l": "Levi jajnik"}
NA_TEXT = "O-RADS: ne primenjuje se"
EXAM = (AGE, LMP, MENO_UNKNOWN, PREGNANT, INDICATION, TECHNIQUE, ADEQUACY, OVARY_R, OVARY_L)

# Tumour markers (Bojan's card 10 Dec 2026: optional, typed, Administrator's reference ranges, no interpretation):
# the rows live in report["lab"] like the thyroid report's (thyroid_lab), with this report kind's own list and key.
LAB_KEY = "orads_lab_ranges"
LAB_ANALYTES = (("ca125", "CA-125", "U/mL"), ("he4", "HE4", "pmol/L"))
LAB_TITLE = "Tumorski markeri (po potrebi)"
LAB_HINT = ("CA-125 i HE4 – samo za opis; vrednosti ne menjaju kategoriju O-RADS ni preporuku. Prazni redovi se ne "
            "štampaju. Decimalni zarez; prihvata se i „<5” ili „>1000”.")
LAB_RANGES_TITLE = "Referentni opsezi (tumorski markeri)"


def lab_ranges(get_setting) -> list[dict]:
    """The Administrator's list of markers in force (CA-125 and HE4 with empty limits until the Administrator fills them)."""
    return TL.ranges(get_setting, LAB_KEY, LAB_ANALYTES)

# ---------------------------------------------------------------- peritoneum (once per report)
ASCITES = TField("ascites", "Slobodna tečnost", "radio", _o(
    ("none", "Nema"),
    ("physiologic", "Fiziološka (samo u Daglasovom prostoru)"),
    ("ascites", "Ascites (tečnost van Daglasovog prostora)")),
    "Ascites: tečnost izvan Daglasovog prostora, odnosno iznad fundusa materice.")
NODULES = TField("peritoneal", "Peritonealni čvorovi ili zadebljanja", "radio", _o(
    ("no", "Nema"), ("yes", "Prisutni")),
    "Čvorasta ili žarišna zadebljanja peritoneuma ili seroze creva.")
OTHER_CAUSE = TField("other_cause", "Ascites / čvorovi objašnjeni drugim uzrokom", "radio", _o(
    ("no", "Ne (ili nije poznato)"), ("yes", "Da – drugi uzrok")),
    "Npr. ciroza, srčana insuficijencija, drugi malignitet, infekcija. Kod „Da” upišite uzrok.")
CAUSE_TEXT = TField("cause_text", "Drugi uzrok (koji)", "text")
PERITONEUM = (ASCITES, NODULES, OTHER_CAUSE, CAUSE_TEXT)
CONCLUSION = TField("conclusion", "Zaključak (slobodan tekst, opciono)", "text")

# ---------------------------------------------------------------- one lesion
SIDE = TField("side", "Strana", "radio", _o(("R", "Desno"), ("L", "Levo"), ("mid", "Središnje / nejasno")))
KINDS = _o(
    ("follicle", "Folikul (prosta cista do 30 mm)"),
    ("corpus_luteum", "Žuto telo"),
    ("haemorrhagic", "Tipična hemoragična cista"),
    ("dermoid", "Tipična dermoidna cista"),
    ("endometrioma", "Tipičan endometriom"),
    ("paraovarian", "Tipična paraovarijalna cista"),
    ("inclusion", "Tipična peritonealna inkluziona cista"),
    ("hydrosalpinx", "Tipičan hidrosalpinks"),
    ("uni", "Unilokularna cista bez solidne komponente"),
    ("bi", "Bilokularna cista bez solidne komponente"),
    ("multi", "Multilokularna cista bez solidne komponente"),
    ("uni_solid", "Unilokularna cista sa solidnom komponentom"),
    ("bi_solid", "Bilokularna cista sa solidnom komponentom"),
    ("multi_solid", "Multilokularna cista sa solidnom komponentom"),
    ("solid", "Solidna promena (80 % ili više solidnog tkiva)"))
KIND = TField("kind", "Vrsta promene", "radio", KINDS,
              "Lokulus: šupljina ciste; bilokularna = jedna potpuna pregrada, multilokularna = dve ili više. "
              "Solidna komponenta: tkivo koje strči 3 mm ili više u šupljinu (ugrušak i sadržaj dermoida se ne "
              "računaju). Tipična (klasična) benigna promena: sva tipična obeležja prisutna, nijedno atipično, "
              "bez protoka u unutrašnjosti; inače je opišite kao cistu ili solidnu promenu.")
SIZE = TField("size_mm", "Najveći prečnik", "mm", (), "Najveća dimenzija promene u bilo kojoj ravni.")
# Bojan 12 Dec 2026 (card "Build it now"): three dimensions and the average linear dimension for interval change
# (ACR O-RADS US v2022 GC 7: "Reporting three dimensions is helpful to assess interval change, for which average
# linear dimension ([L+W+H]/3) should be used"; Report Template: "Size: # x # x #; average linear dimension: #,
# previously #"). The largest diameter alone still decides the category.
DIMS = TField("dims_mm", "Tri dimenzije (opciono)", "mm3", (),
              "Dužina × širina × visina. Iz njih se računa prosečna linearna dimenzija (D+Š+V)/3 za praćenje promene "
              "veličine (ACR); kategoriju određuje samo najveći prečnik.")
FLUID = TField("fluid", "Sadržaj ciste", "radio", _o(
    ("simple", "Prosta (anehogena)"),
    ("nonsimple", "Nije prosta (unutrašnji eho i/ili nepotpune pregrade)")))
WALL = TField("wall", "Unutrašnji zid i pregrade", "radio", _o(
    ("smooth", "Glatki"), ("irregular", "Neravni (izbočine manje od 3 mm)")),
    "Kad niste sigurni, izaberite nepravilno (veći rizik).")
PAPILLARY = TField("papillary", "Papilarne projekcije", "radio", _o(
    ("pp_1_3", "1 do 3"), ("pp_4", "4 ili više"), ("none", "Nema – solidna komponenta nije papilarna projekcija")),
    "Papilarna projekcija: solidna komponenta okružena tečnošću sa tri strane.")
CONTOUR = TField("contour", "Spoljašnja kontura", "radio", _o(
    ("smooth", "Glatka"), ("irregular", "Nepravilna ili režnjevita")),
    "Kad niste sigurni, izaberite nepravilno (veći rizik).")
SHADOW = TField("shadow", "Akustična senka", "radio", _o(
    ("no", "Nema"), ("yes", "Široka ili difuzna senka iza promene")),
    "Samo široka ili difuzna senka; tanka ivična senka se ne računa.")
COLOUR = TField("colour", "Kolor skor (protok u promeni)", "radio", _o(
    ("1", "1 – bez protoka"), ("2", "2 – minimalan protok"), ("3", "3 – umeren protok"),
    ("4", "4 – veoma jak protok")),
    "Procena protoka unutar promene (kolor ili power dopler); protok u okolnom jajniku se ne računa. "
    "Kad ste između dve ocene, izaberite višu.")
SUGGESTIVE = TField("suggestive", "Procena tipične promene", "check", _o(
    ("yes", "Obeležja su samo sugestivna, procena nesigurna")))
# Bojan 12 Dec 2026 (card): O-RADS 0 belongs to the lesion whose features cannot be characterized (ACR table p.1),
# not to the whole examination
UNSEEN = TField("unseen", "Tehnička procena promene", "check", _o(
    ("yes", "Obeležja se ne mogu pouzdano opisati (tehnički razlozi) – O-RADS 0")),
    "Samo za ovu promenu: daje O-RADS 0 (ponoviti ultrazvuk ili MR). Ostale promene se kategorišu normalno.")
LESION_FIELDS = (SIDE, KIND, SIZE, DIMS, FLUID, WALL, PAPILLARY, CONTOUR, SHADOW, COLOUR, SUGGESTIVE, UNSEEN)
FIELDS = {f.key: f for f in EXAM + PERITONEUM + (CONCLUSION,) + LESION_FIELDS}

PHYSIOLOGIC = ("follicle", "corpus_luteum")
CLASSIC_OVARIAN = ("haemorrhagic", "dermoid", "endometrioma")
CLASSIC_EXTRA = ("paraovarian", "inclusion", "hydrosalpinx")
CLASSIC = CLASSIC_OVARIAN + CLASSIC_EXTRA
CYST_PLAIN = ("uni", "bi", "multi")
CYST_SOLID = ("uni_solid", "bi_solid", "multi_solid")


def needs(kind: str | None) -> tuple[str, ...]:
    """The descriptor keys a lesion of this kind needs (the form shows only these; missing() asks for them)."""
    base = ("side", "kind", "size_mm", "dims_mm", "unseen")
    if kind in CLASSIC:
        return base + ("suggestive",)
    if kind == "uni":
        return base + ("fluid", "wall")
    if kind == "bi":
        return base + ("wall",)
    if kind == "multi":
        return base + ("wall", "colour")
    if kind == "uni_solid":
        return base + ("papillary",)
    if kind in ("bi_solid", "multi_solid"):
        return base + ("colour",)
    if kind == "solid":
        return base + ("contour", "shadow", "colour")
    return base


OPTIONAL = {"suggestive", "shadow", "unseen", "dims_mm"}      # never asked for (shadow only matters with colour score 2-3: see missing())


def label_of(field: TField, value) -> str:
    by = {o.id: o.label for o in field.options}
    if isinstance(value, (list, tuple)):
        return ", ".join(by.get(v, str(v)) for v in value if v)
    return by.get(value, "" if value in (None, "") else str(value))


def as_list(v) -> list:
    if isinstance(v, (list, tuple)):
        return [x for x in v if x]
    return [v] if v else []


def ticked(v) -> bool:
    return "yes" in as_list(v)


# ------------------------------------------------------------------------------------------------ categories
LABELS = {0: "Nepotpuna procena", 1: "Normalan jajnik", 2: "Gotovo sigurno benigna promena", 3: "Nizak rizik",
          4: "Srednji rizik", 5: "Visok rizik"}
# risk bands (ACR, IOTA-based): shown on screen only when the Administrator turned RISK_KEY on, never printed
RISK = {2: "rizik maligniteta < 1 %", 3: "rizik maligniteta 1 % do < 10 %", 4: "rizik maligniteta 10 % do < 50 %",
        5: "rizik maligniteta ≥ 50 %"}
_GROUP = {0: "none", 1: "benign", 2: "benign", 3: "probably", 4: "suspicious", 5: "malignant"}
NOT_SCORED = "Mlađe od 18 godina: O-RADS se ne primenjuje kod dece i adolescenata, kategorija se ne određuje."
PAED_NOTE = ("NAPOMENA: Pacijentkinja je mlađa od 18 godina. O-RADS nije namenjen za decu i adolescente, pa kategorija "
             "nije određena; nalaz se tumači klinički.")


def cat_text(cat: int | None, risk: bool = False, report: dict | None = None) -> str:
    if is_mri(report):
        if cat is None:
            return "O-RADS MRI –"
        return f"O-RADS MRI {cat} – {MR_LABELS[cat]}" + (f" ({MR_RISK[cat]})" if risk and cat in MR_RISK else "")
    if cat is None:
        return "O-RADS –"
    text = f"O-RADS {cat} – {LABELS[cat]}"
    return text + (f" ({RISK[cat]})" if risk and cat in RISK else "")


def group(cat: int | None) -> str:
    """Colour group of the badge (theme mk_* tokens, as BI-RADS and TI-RADS)."""
    return _GROUP.get(cat, "none") if cat is not None else "none"


def age_of(answers: dict) -> int | None:
    try:
        return int(str(answers.get("age") or "").strip())
    except ValueError:
        return None


def is_child(report: dict) -> bool:
    a = age_of(report.get("answers") or {})
    return a is not None and a < CHILD_AGE


MENO_WORDS = {"pre": "premenopauza", "post_early": "rana postmenopauza (manje od 5 godina)",
              "post_late": "kasna postmenopauza (5 godina ili više)"}


def parse_lmp(text) -> tuple[int, int, int | None] | None:
    """(year, month, day or None) from „03.2024”, „3.2024.”, „15.03.2024”, „03/2024”; None when it is not a date."""
    parts = [p for p in re.split(r"[./\-\s]+", str(text or "").strip()) if p]
    if not parts or not all(p.isdigit() for p in parts) or len(parts) not in (2, 3):
        return None
    nums = [int(p) for p in parts]
    d, m, y = (nums if len(nums) == 3 else [None] + nums)
    if y < 100:
        return None
    try:
        date(y, m, d or 1)
    except ValueError:
        return None
    return y, m, d


def months_since(lmp: tuple[int, int, int | None], exam: date) -> int:
    """Whole months from the last period to the exam (with only month and year: counted by calendar months)."""
    y, m, d = lmp
    n = (exam.year - y) * 12 + (exam.month - m)
    if d is not None and exam.day < d:
        n -= 1
    return n


def meno_class(report: dict) -> tuple[str | None, str]:
    """(pre | post_early | post_late | None, how it was decided – a Serbian sentence, printed). From the date of the
    last period against the exam date: under 12 months premenopausal (ACR: postmenopausal = amenorrhoea of 1 year or
    more), 12-59 months early, 60 and more late postmenopause (our reading: the 5 years count from the last period, as
    menopause is dated to the final period). With „Nepoznato / materica uklonjena” the ACR age rule: older than 50
    postmenopausal (51-54 early, 55 and older late); 50 or younger treated as premenopausal (our reading; ACR is
    silent). A signed report keeps the status stored at signing (data["meno"])."""
    if report.get("status") == "final" and isinstance(report.get("meno"), dict):
        m = report["meno"]
        return m.get("class"), m.get("text") or ""
    a = report.get("answers") or {}
    if ticked(a.get("meno_unknown")):
        age = age_of(a)
        if age is None:
            return None, "Za nepoznat menopauzni status upišite starost."
        if age > 50:
            cls = "post_early" if age < 55 else "post_late"
            return cls, f"Menopauzni status nepoznat, starost {age} god.: {MENO_WORDS[cls]} (pravilo prema godinama)."
        return "pre", (f"Menopauzni status nepoznat, starost {age} god.: smatra se premenopauzom (pravilo prema "
                       "godinama).")
    text = str(a.get("lmp") or "").strip()
    if not text:
        return None, ""
    lmp = parse_lmp(text)
    if lmp is None:
        return None, "Poslednja menstruacija: upišite mesec i godinu, npr. 03.2024."
    try:
        exam = date.fromisoformat(report.get("exam_date") or "")
    except ValueError:
        return None, "Upišite datum pregleda."
    n = months_since(lmp, exam)
    if n < 0:
        return None, "Poslednja menstruacija je posle datuma pregleda – proverite datum."
    cls = "pre" if n < 12 else "post_early" if n < 60 else "post_late"
    ago = f"{n} {'mesec' if n % 10 == 1 and n % 100 != 11 else 'meseca' if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else 'meseci'}"
    return cls, f"Poslednja menstruacija {text} (pre {ago}): {MENO_WORDS[cls]}."


def _cs(v: dict) -> int | None:
    try:
        return int(v.get("colour") or 0) or None
    except ValueError:
        return None


def category(values: dict, report: dict) -> tuple[int | None, str]:
    """(calculated category 0-5 or None, why / what is missing) of one lesion."""
    if is_mri(report):
        return mr_category(values, report)
    if is_child(report):
        return None, NOT_SCORED
    if ticked(values.get("unseen")):
        return 0, "Obeležja promene se ne mogu pouzdano opisati iz tehničkih razloga."
    cat, why = _us_category(values, report)
    # Bojan 12 Dec 2026 (card), ACR algorithm and report template: unexplained ascites / peritoneal nodules
    # "upgrades O-RADS 3 and 4 lesions to O-RADS 5"
    if cat in (3, 4) and peritoneal_five(report):
        return 5, (f"Izračunato O-RADS {cat}; ascites / peritonealni čvorovi bez drugog uzroka podižu kategoriju "
                   "na O-RADS 5.")
    return cat, why


def _us_category(values: dict, report: dict) -> tuple[int | None, str]:
    """category() of an ultrasound lesion before the ascites / peritoneal-nodule upgrade."""
    kind = values.get("kind") or ""
    if not kind:
        return None, "Izaberite vrstu promene."
    size = number(values.get("size_mm"))
    meno, _how = meno_class(report)
    cs = _cs(values)
    if kind in PHYSIOLOGIC:
        if meno is None:
            return None, "Upišite poslednju menstruaciju (ili označite da je status nepoznat)."
        if meno != "pre":
            return None, "Folikul i žuto telo su fiziološki samo u premenopauzi – opišite promenu kao cistu."
        if kind == "follicle":
            if size is None:
                return None, "Upišite najveći prečnik."
            if size > 30:
                return None, "Folikul je prosta cista do 30 mm – veću opišite kao unilokularnu cistu."
        return 1, "Fiziološki nalaz."
    if kind in CLASSIC_EXTRA:
        return 2, "Tipična benigna promena van jajnika, bilo koje veličine."
    if size is None:
        return None, "Upišite najveći prečnik."
    big = size >= 100
    if kind in CLASSIC_OVARIAN:
        if kind == "haemorrhagic" and meno == "post_late":
            return None, ("Tipična hemoragična cista ne bi trebalo da postoji 5 i više godina posle menopauze – "
                          "opišite promenu kao cistu ili solidnu promenu.")
        return (3, "Tipična benigna promena jajnika 100 mm ili veća.") if big else \
            (2, "Tipična benigna promena jajnika manja od 100 mm.")
    if kind == "solid":
        if values.get("contour") == "irregular":
            return 5, "Solidna promena nepravilne konture."
        if not values.get("contour"):
            return None, "Izaberite spoljašnju konturu."
        if cs is None:
            return None, "Izaberite kolor skor."
        if cs == 4:
            return 5, "Solidna promena glatke konture, kolor skor 4."
        if cs == 1:
            return 3, "Solidna promena glatke konture, kolor skor 1."
        if not values.get("shadow"):
            return None, "Označite da li postoji akustična senka."
        return (3, f"Solidna promena glatke konture sa senkom, kolor skor {cs}.") if values.get("shadow") == "yes" \
            else (4, f"Solidna promena glatke konture bez senke, kolor skor {cs}.")
    if kind == "uni_solid":
        pp = values.get("papillary")
        if not pp:
            return None, "Izaberite broj papilarnih projekcija."
        return (5, "Unilokularna cista sa 4 ili više papilarnih projekcija.") if pp == "pp_4" else \
            (4, "Unilokularna cista sa solidnom komponentom (manje od 4 papilarne projekcije).")
    if kind in ("bi_solid", "multi_solid"):
        if cs is None:
            return None, "Izaberite kolor skor."
        return (5, f"Cista sa više lokulusa i solidnom komponentom, kolor skor {cs}.") if cs >= 3 else \
            (4, f"Cista sa više lokulusa i solidnom komponentom, kolor skor {cs}.")
    wall = values.get("wall")
    if not wall:
        return None, "Izaberite izgled unutrašnjeg zida."
    if kind == "uni":
        if wall == "irregular":
            return 3, "Unilokularna cista neravnog zida."
        fluid = values.get("fluid")
        if not fluid:
            return None, "Izaberite sadržaj ciste."
        if fluid == "simple" and meno == "pre" and size <= 30:
            return 1, "Prosta cista do 30 mm u premenopauzi (folikul)."
        if fluid == "simple" and meno is None:
            return None, "Upišite poslednju menstruaciju (ili označite da je status nepoznat)."
        return (3, "Unilokularna cista glatkog zida 100 mm ili veća.") if big else \
            (2, "Unilokularna cista glatkog zida manja od 100 mm.")
    if kind == "bi":
        if wall == "irregular":
            return 4, "Bilokularna cista neravnog zida."
        return (3, "Bilokularna cista glatkog zida 100 mm ili veća.") if big else \
            (2, "Bilokularna cista glatkog zida manja od 100 mm.")
    if kind == "multi":
        if wall == "irregular":
            return 4, "Multilokularna cista neravnog zida."
        if cs is None:
            return None, "Izaberite kolor skor."
        if cs == 4:
            return 4, "Multilokularna cista glatkog zida, kolor skor 4."
        return (4, "Multilokularna cista glatkog zida 100 mm ili veća.") if big else \
            (3, "Multilokularna cista glatkog zida manja od 100 mm, kolor skor ispod 4.")
    return None, "Nepoznata vrsta promene."


def final_category(lesion: dict, report: dict) -> int | None:
    """The doctor's category when chosen, otherwise the calculated one."""
    if is_child(report):
        return None
    f = lesion.get("final")
    if isinstance(f, int) and 0 <= f <= 5:
        return f
    return category(lesion.get("values") or {}, report)[0]


def ovaries_na(report: dict) -> list[str]:
    """The sides ("ovary_r", "ovary_l") whose ovary was not seen or is absent (O-RADS: not applicable there)."""
    a = report.get("answers") or {}
    return [k for k in ("ovary_r", "ovary_l") if a.get(k) in ("not_seen", "absent")]


def not_applicable(report: dict) -> bool:
    """Neither ovary seen or present, nothing else to score: the whole report is 'O-RADS: not applicable'."""
    a = report.get("answers") or {}
    return (not is_mri(report) and len(ovaries_na(report)) == 2 and not report.get("lesions")
            and a.get("adequacy") != "inadequate" and not peritoneal_five(report))


def peritoneal_finding(report: dict) -> bool:
    """Ascites and/or peritoneal nodules present (the O-RADS 5 descriptor, unless another cause explains them)."""
    a = report.get("answers") or {}
    return a.get("ascites") == "ascites" or a.get("peritoneal") == "yes"


def peritoneal_five(report: dict) -> bool:
    a = report.get("answers") or {}
    return peritoneal_finding(report) and a.get("other_cause") != "yes" and not is_child(report)


def report_category(report: dict) -> int | None:
    """The highest category of the report: the lesions' final categories, O-RADS 1 with no lesion, 0 for an
    inadequate examination, 5 for ascites / peritoneal nodules not explained by another cause."""
    if is_mri(report):
        return mr_report_category(report)
    if is_child(report):
        return None
    a = report.get("answers") or {}
    cats = [c for c in (final_category(x, report) for x in report.get("lesions") or []) if c is not None]
    if a.get("adequacy") == "inadequate" and not cats:
        cats.append(0)
    if report.get("no_lesions") and a.get("adequacy") != "inadequate" and len(ovaries_na(report)) < 2:
        cats.append(1)                    # a seen ovary without a lesion is normal; none seen = not applicable
    if peritoneal_five(report):
        cats.append(5)
    return max(cats) if cats else None


def peritoneal_note(report: dict) -> str:
    """On screen: ascites / nodules with lesions that alone are O-RADS 0-2 (ACR: consider another cause there)."""
    if is_mri(report) or not peritoneal_five(report):
        return ""
    cats = [c for c in (final_category(x, report) for x in report.get("lesions") or []) if c is not None]
    if max(cats, default=0) <= 2:
        return ("Ascites ili peritonealni čvorovi uz promene kategorije 0–2: razmotrite drugi uzrok (ciroza, srčana "
                "insuficijencija, drugi malignitet…). Ako postoji, označite „Da – drugi uzrok” i upišite ga; "
                "inače je ukupna kategorija O-RADS 5.")
    return ""


# ------------------------------------------------------------------------------------------------ advice lines
# Our own wording of the ACR management (content, not text). Code -> line.
ADV = {
    "0": "Procena nepotpuna iz tehničkih razloga: ponoviti ultrazvuk male karlice kada se tehnički uslovi poprave ili "
         "uraditi MR male karlice.",
    "1": "Normalan jajnik ili fiziološki nalaz: kontrolni ultrazvuk nije potreban.",
    "2_none": "Gotovo sigurno benigna promena: kontrolni ultrazvuk nije potreban; ginekolog po kliničkoj potrebi.",
    "2_fu12": "Gotovo sigurno benigna promena: kontrolni ultrazvuk za 12 meseci (ranije ako klinički razlozi to "
              "nalažu).",
    "2_fu6": "Gotovo sigurno benigna promena: kontrolni ultrazvuk za 6 meseci (ranije ako klinički razlozi to nalažu).",
    "2_surv": "Na kontroli: ako se prosečni prečnik smanji za 10–15 % ili više, dalje praćenje nije potrebno; ako je "
              "promena nepromenjena, još jedan ultrazvuk 24 meseca od prvog pregleda; ako se poveća za 10–15 % ili "
              "više, ultrazvuk 12 i 24 meseca od prvog pregleda, zatim ginekolog; ako se izgled promeni, ponovo "
              "odrediti kategoriju.",
    "haem_small": "Tipična hemoragična cista: kontrolni ultrazvuk nije potreban.",
    "haem_large": "Tipična hemoragična cista: kontrolni ultrazvuk za 2–3 meseca radi potvrde povlačenja.",
    "haem_post": "Izgled hemoragične ciste, neuobičajen posle menopauze: potvrditi jednim od sledećeg – kontrolni "
                 "ultrazvuk za 2–3 meseca, pregled kod ultrasonografiste sa iskustvom u adneksalnim promenama ili MR "
                 "male karlice sa O-RADS MR skorom.",
    "dermoid_small": "Tipična dermoidna cista: može se razmotriti kontrolni ultrazvuk za 12 meseci; ginekolog po "
                     "kliničkoj potrebi.",
    "dermoid": "Tipična dermoidna cista: ako se ne odstrani hirurški, kontrolni ultrazvuk za 12 meseci; ginekolog po "
               "kliničkoj potrebi.",
    "endo_pre": "Tipičan endometriom: ako se ne odstrani hirurški, kontrolni ultrazvuk za 12 meseci; ginekolog po "
                "kliničkoj potrebi (endometrioza, bol, plodnost).",
    "endo_post": "Izgled endometrioma posle menopauze: pri prvom nalazu potvrditi kontrolnim ultrazvukom za 2–3 meseca, "
                 "pregledom kod ultrasonografiste sa iskustvom u adneksalnim promenama ili MR male karlice; zatim, "
                 "ako se ne odstrani hirurški, kontrolni ultrazvuk za 12 meseci.",
    "endo_note": "Verovatnoća maligne alteracije endometrioma je veća posle menopauze i kod endometrioma prisutnih duže "
                 "od 10 godina.",
    "classic_surv": "Ako je promena nepromenjena, razmotriti još jedan ultrazvuk 24 meseca od prvog pregleda, zatim po "
                    "kliničkoj potrebi.",
    "extra": "Tipična benigna promena van jajnika: kontrolni ultrazvuk nije potreban; ginekolog po kliničkoj potrebi.",
    "suggestive": "Obeležja su samo sugestivna: razmotriti kontrolni ultrazvuk u roku od 3 meseca.",
    "3": "Nizak rizik od maligniteta: ginekolog. Ako se promena ne odstrani hirurški, razmotriti kontrolni ultrazvuk "
         "u roku od 6 meseci.",
    "3_solid": "Solidna promena: radi bliže karakterizacije razmotriti pregled kod ultrasonografiste sa iskustvom u "
               "adneksalnim promenama ili MR male karlice sa kontrastom i O-RADS MR skorom.",
    "3_surv": "Ako se promena prati i ostane nepromenjena: ultrazvuk 12 i 24 meseca od prvog pregleda, zatim po "
              "kliničkoj potrebi; ako se izgled promeni, ponovo odrediti kategoriju.",
    "4": "Srednji rizik od maligniteta: dalja karakterizacija pregledom kod ultrasonografiste sa iskustvom u "
         "adneksalnim promenama, MR male karlice sa O-RADS MR skorom ili snimanjem po protokolu ginekologa onkologa. "
         "Lečenje: ginekolog uz konsultaciju ginekologa onkologa, ili ginekolog onkolog.",
    "5": "Visok rizik od maligniteta: uputiti ginekologu onkologu; dalja snimanja (npr. CT ili MR radi procene "
         "proširenosti bolesti) prema njegovom protokolu.",
    "modifier": "Preporuka podrazumeva prosečan rizik i odsustvo akutnih tegoba; prilagoditi kliničkom kontekstu "
                "(trudnoća).",
    "peritoneal": "Ascites i/ili peritonealni čvorovi bez drugog objašnjenja: uputiti ginekologu onkologu; dalja "
                  "snimanja prema njegovom protokolu.",
}


def offered(report: dict, lesion: dict) -> list[tuple[str, str]]:
    """[(code, line)] the doctor may tick for one lesion (from its final category, menopause, size and kind)."""
    if is_child(report) or is_mri(report):           # O-RADS MRI: no advice lines (ACR has none), free text only
        return []
    v = lesion.get("values") or {}
    cat = final_category(lesion, report)
    if cat is None:
        return []
    kind = v.get("kind") or ""
    size = number(v.get("size_mm"))
    meno, _ = meno_class(report)
    post = meno in ("post_early", "post_late")
    codes: list[str] = []
    if cat == 0:
        codes = ["0"]
    elif cat == 1:
        codes = ["1"]
    elif cat == 2:
        if kind in CLASSIC_EXTRA:
            codes = ["extra"]
        elif kind == "haemorrhagic":
            codes = ["haem_post"] if post else (["haem_small"] if size is not None and size <= 50 else ["haem_large"])
        elif kind == "dermoid":
            # footnote † of the Classic Benign Lesions table belongs to both dermoid lines (audit 11 Dec 2026)
            codes = ["dermoid_small" if size is not None and size <= 30 else "dermoid", "classic_surv"]
        elif kind == "endometrioma":
            # † also carries "present greater than 10 years", true before menopause too (audit 11 Dec 2026)
            codes = ["endo_post" if post else "endo_pre", "classic_surv", "endo_note"]
        elif kind == "uni" and v.get("fluid") == "simple":
            if size is None:
                codes = []
            elif post:
                codes = ["2_none"] if size <= 30 else ["2_fu12", "2_surv"]
            else:
                codes = ["2_none"] if size <= 50 else ["2_fu12", "2_surv"]
        elif kind in ("uni", "bi"):
            if size is not None and size <= 30:
                codes = ["2_fu12", "2_surv"] if post else ["2_none"]
            else:
                codes = ["2_fu6", "2_surv"]
        else:
            codes = ["2_none"]
        if kind in CLASSIC and ticked(v.get("suggestive")):
            codes.append("suggestive")
    elif cat == 3:
        codes = ["3"] + (["3_solid"] if kind == "solid" else []) + ["3_surv"]
    elif cat == 4:
        codes = ["4"]
    elif cat == 5:
        codes = ["5"]
    if codes and ticked((report.get("answers") or {}).get("pregnant")):
        codes.append("modifier")
    return [(c, ADV[c]) for c in codes]


def report_offered(report: dict) -> list[tuple[str, str]]:
    """Lines of the whole report: inadequate examination, no lesion, ascites / nodules not explained."""
    if is_child(report) or is_mri(report):
        return []
    a = report.get("answers") or {}
    out = []
    if a.get("adequacy") == "inadequate":
        out.append(("0", ADV["0"]))
    elif report.get("no_lesions") and len(ovaries_na(report)) < 2:
        out.append(("1", ADV["1"]))
    if peritoneal_five(report):
        out.append(("peritoneal", ADV["peritoneal"]))
    return out


def default_rec(offered_lines: list[tuple[str, str]]) -> list[str]:
    """Every offered line is ticked when first offered; the doctor unticks what should not print."""
    return [t for _c, t in offered_lines]


def evaluate(report: dict) -> dict:
    """{n: {"calc", "why", "final"}} per lesion, plus "max" (the report category) and "meno" (class, how)."""
    out: dict = {}
    for x in report.get("lesions") or []:
        calc, why = category(x.get("values") or {}, report)
        out[x.get("n")] = {"calc": calc, "why": why, "final": final_category(x, report)}
    out["max"] = report_category(report)
    out["meno"] = mr_meno(report) if is_mri(report) else meno_class(report)
    return out


# ================================================================================================ O-RADS MRI
# Step 3 of the coordinator's plan (10 Dec 2026): the O-RADS MRI score as a second kind of report in the same table
# and window (report["modality"] = "mri"); radiologists and the Administrator only (PERM_MRI). Sources (content,
# paraphrased, our own wording): ACR O-RADS MRI Risk Score (2020, © 2024), Governing Concepts (rev. May 2024),
# Lexicon (rev. Oct 2023), O-RADS MRI FAQ (contrast and time-intensity curves; lesion characteristics), Sadowski et
# al., Radiology 2022;303:35-47. The ACR flowchart (Feb 2024) could not be read; the order below follows the table.
# No management advice lines (ACR has none for MRI): one free-text recommendation field.
MR = "mri"
MR_RULES = "MRI 2020, rev. 2024"
MR_EDITION = "O-RADS MRI 2020, rev. 2024"
MR_TITLE = "O-RADS MR"
MR_HEADING = "MAGNETNA REZONANCA MALE KARLICE – JAJNICI I ADNEKSE (O-RADS MRI)"
PERM_MRI = "orads_mri"             # radiologists and the Administrator (the Ginekolog level does not get MRI)

MR_ACUTE = TField("acute", "Akutni simptomi", "check", _o(
    ("yes", "Akutni simptomi ili sumnja na infekciju (piosalpinks, apsces)")),
    "Tada se O-RADS MRI skor ne primenjuje.")
MR_UTERUS = TField("uterus", "Materica", "radio", _o(
    ("present", "Prisutna"), ("absent", "Odstranjena (histerektomija)")),
    "Bez materice nema poređenja sa spoljašnjim miometrijumom: srednja i visoka kriva se ne razlikuju.")
MR_SEQUENCES = TField("sequences", "Snimljene sekvence (minimalni protokol)", "check", _o(
    ("sag_t2", "Sagitalni T2 bez saturacije masti (do 4 mm)"),
    ("ax_t2", "Aksijalni T2 bez saturacije masti (do 3 mm)"),
    ("t1_io", "Aksijalni T1 u fazi i van faze (do 4 mm)"),
    ("dwi", "Aksijalni DWI sa visokom b-vrednošću (oko 1000 s/mm² ili više, do 4 mm)"),
    ("post_t1", "Postkontrastni T1 sa saturacijom masti")),
    "Štiklirajte snimljene sekvence. Ako neka nedostaje, nalaz to navodi i tačnost skora je manja.")
MR_CONTRAST = TField("contrast", "Kontrast", "radio", _o(
    ("dce", "Dinamsko snimanje (DCE, vremenska rezolucija do 15 s) – kriva intenzitet/vreme"),
    ("nondce", "Bez dinamskog snimanja – postkontrastni T1 30–40 s posle davanja kontrasta"),
    ("none", "Kontrast nije dat")),
    "Gadolinijumski kontrast je deo minimalnog protokola; bez njega se skor ne određuje. Bez dinamskog snimanja "
    "tačnost je manja i skor 3 za solidno tkivo nije moguć.")
MR_ADEQUACY = TField("adequacy", "Tehnička procena", "radio", _o(
    ("adequate", "Pregled adekvatan"),
    ("inadequate", "Neadekvatan – promena nije cela snimljena ili artefakti onemogućavaju procenu")),
    "Neadekvatan pregled daje O-RADS MRI 0. Razlog upišite u komentar.")
MR_EXAM = (AGE, LMP, MENO_UNKNOWN, INDICATION, MR_ACUTE, MR_UTERUS, MR_SEQUENCES, MR_CONTRAST, MR_ADEQUACY)
MR_ASCITES = TField("ascites", "Slobodna tečnost", "radio", _o(
    ("none", "Nema"), ("physiologic", "Fiziološka količina"), ("ascites", "Ascites")),
    "Ascites sam ne menja skor.")
MR_PERITONEAL = TField("peritoneal", "Peritonealna, mezenterijalna ili omentalna nodularnost ili nepravilno "
                       "zadebljanje", "radio", _o(("no", "Nema"), ("yes", "Prisutna")),
                       "Prisutna: ukupni skor O-RADS MRI 5, sa ascitesom ili bez njega.")
MR_REC = TField("rec_text", "Preporuka (slobodan tekst, po potrebi)", "text", (),
                "ACR nema preporuke za postupanje uz O-RADS MRI skor; upišite sopstvenu ako je potrebna.")
MR_PERITONEUM = (MR_ASCITES, MR_PERITONEAL)
MR_REPORT = (MR_REC, CONCLUSION)

MR_KIND = TField("mr_kind", "Vrsta promene", "radio", _o(
    ("follicle", "Folikul (do 30 mm)"),
    ("corpus_luteum", "Žuto telo (do 30 mm, sa krvlju ili bez nje)"),
    ("uni", "Unilokularna cista"),
    ("multi", "Multilokularna cista"),
    ("tube", "Proširen jajovod"),
    ("paraovarian", "Paraovarijalna cista"),
    ("lipid", "Promena sa mašću (lipidni sadržaj, npr. dermoid)"),
    ("solid", "Solidna promena (80 % ili više solidnog tkiva)")),
    "Hemoragičnu cistu i endometriom opišite kao unilokularnu ili multilokularnu cistu sa odgovarajućim sadržajem. "
    "Više susednih unilokularnih endometrioma su unilokularne ciste.")
MR_SOLID = TField("mr_solid", "Solidno tkivo koje se imbibira kontrastom", "radio", _o(
    ("no", "Nema"), ("yes", "Ima")),
    "Solidno tkivo: papilarna projekcija, muralni nodus (veći od 3 mm), nepravilna pregrada ili zid, ili veći "
    "solidni deo – i imbibira se kontrastom. Ne računaju se glatki zid i pregrade (ni kad su debeli), ugrušak, "
    "detritus, mast, kosa, kalcifikati i Rokitanski nodus.")
MR_SIGNAL = TField("mr_signal", "Signal solidnog tkiva na T2 i DWI", "radio", _o(
    ("dark", "Sve solidno tkivo homogeno tamno i na T2 i na DWI"),
    ("other", "Bar deo solidnog tkiva nije tamno (srednji ili visok signal na T2 i/ili DWI)")),
    "Tamno samo kad je SVE solidno tkivo tamno na obe sekvence (npr. fibrom). Neki karcinomi su tamni na T2, a "
    "svetli na DWI.")
MR_TIC = TField("mr_tic", "Kriva intenzitet/vreme", "radio", _o(
    ("low", "Niskog rizika – postepen porast, bez ramena i platoa"),
    ("intermediate", "Srednjeg rizika – umeren porast (nagib do nagiba miometrijuma), zatim plato"),
    ("high", "Visokog rizika – strm porast (nagib veći od miometrijuma), zatim plato")),
    "Prema spoljašnjem miometrijumu. ROI na solidnom tkivu sa najranijom i najjačom imbibicijom; kod više ROI "
    "važi kriva najvišeg rizika.")
MR_ENH30 = TField("mr_enh30", "Imbibicija solidnog tkiva 30–40 s posle kontrasta", "radio", _o(
    ("le", "Jednaka ili slabija od spoljašnjeg miometrijuma"), ("gt", "Jača od spoljašnjeg miometrijuma")))
MR_FLUID = TField("mr_fluid", "Sadržaj", "radio", _o(
    ("simple", "Prost (kao urin i likvor na svim sekvencama)"),
    ("endometriotic", "Endometriotični (svetao na T1, tamniji na T2 – senčenje)"),
    ("haemorrhagic", "Hemoragični"),
    ("proteinaceous", "Proteinski ili mucinozni")))
MR_WALL = TField("mr_wall", "Zid ciste", "radio", _o(
    ("none", "Ne imbibira se kontrastom"), ("smooth", "Gladak zid koji se imbibira kontrastom")))
MR_TUBE_WALL = TField("mr_tube_wall", "Zid i nabori jajovoda", "radio", _o(
    ("thin", "Tanak i gladak (nabori se mogu imbibirati)"), ("thick", "Zadebljan, gladak")))
MR_LIPID_TISSUE = TField("mr_lipid_tissue", "Tkivo u promeni sa mašću", "radio", _o(
    ("none", "Nema solidnog tkiva ili samo Rokitanski nodus (i minimalna imbibicija)"),
    ("large", "Velika količina solidnog tkiva koje se imbibira, a nije Rokitanski nodus")),
    "Pregrade i Rokitanski nodus koji se imbibiraju ne podižu skor.")
MR_DX = TField("mr_dx", "Konkretna dijagnoza (po potrebi)", "text", (),
               "Npr. endometriom, dermoid, fibrom, hidrosalpinks; ne menja skor.")
MR_LESION_FIELDS = (SIDE, MR_KIND, SIZE, MR_SOLID, MR_SIGNAL, MR_TIC, MR_ENH30, MR_FLUID, MR_WALL, MR_TUBE_WALL,
                    MR_LIPID_TISSUE, MR_DX)
FIELDS.update({f.key: f for f in MR_EXAM + MR_PERITONEUM + MR_REPORT + MR_LESION_FIELDS})
MR_OPTIONAL = {"mr_dx"}
MR_LABELS = {0: "Nepotpuna procena", 1: "Normalni jajnici", 2: "Gotovo sigurno benigna promena", 3: "Nizak rizik",
             4: "Srednji rizik", 5: "Visok rizik"}
# ACR: approximate positive predictive value of each score (on screen only, with the Administrator's switch)
MR_RISK = {2: "PPV < 0,5 %", 3: "PPV oko 5 %", 4: "PPV oko 50 %", 5: "PPV oko 90 %"}
MR_NOT_APPLIED = "Akutni simptomi ili sumnja na infekciju: O-RADS MRI skor se ne primenjuje."
MR_NO_CONTRAST = "Kontrast nije dat: O-RADS MRI skor se ne određuje (gadolinijum je deo minimalnog protokola)."
SEQ_ALL = tuple(o.id for o in MR_SEQUENCES.options)


def modality(report: dict | None) -> str:
    return MR if (report or {}).get("modality") == MR else "us"


def is_mri(report: dict | None) -> bool:
    return modality(report) == MR


def mr_meno(report: dict) -> tuple[str | None, str]:
    """O-RADS MRI knows only pre- and postmenopause (no early / late): ('pre' | 'post' | None, the printed text)."""
    if report.get("status") == "final" and isinstance(report.get("meno"), dict):
        m = report["meno"]
        return m.get("class"), m.get("text") or ""
    cls, how = meno_class(report)
    if cls is None:
        return None, how
    for word in (MENO_WORDS["post_early"], MENO_WORDS["post_late"]):
        how = how.replace(word, "postmenopauza")
    return ("pre" if cls == "pre" else "post"), how


def mr_needs(values: dict, report: dict) -> tuple[str, ...]:
    """The keys an MRI lesion needs: by its kind, whether it has solid tissue, its signal and the contrast used."""
    kind = values.get("mr_kind") or ""
    base = ("side", "mr_kind", "size_mm")
    if not kind:
        return base
    if kind in ("follicle", "corpus_luteum"):
        return base + ("mr_dx",)
    if kind == "lipid":
        return base + ("mr_lipid_tissue", "mr_dx")
    keys = list(base)
    solid = kind == "solid" or values.get("mr_solid") == "yes"
    if kind != "solid":
        keys.append("mr_solid")
    if solid:
        keys.append("mr_signal")
        if values.get("mr_signal") == "other":
            contrast = (report.get("answers") or {}).get("contrast")
            if contrast == "dce":
                keys.append("mr_tic")
            elif contrast == "nondce":
                keys.append("mr_enh30")
    elif values.get("mr_solid") == "no":
        if kind == "uni":
            keys += ["mr_fluid", "mr_wall"]
        elif kind == "tube":
            keys += ["mr_fluid", "mr_tube_wall"]
    return tuple(keys) + ("mr_dx",)


def mr_category(values: dict, report: dict) -> tuple[int | None, str]:
    """(O-RADS MRI score 0-5 or None, why / what is missing) of one lesion."""
    a = report.get("answers") or {}
    if is_child(report):
        return None, NOT_SCORED
    if a.get("adequacy") == "inadequate":
        return 0, "Pregled tehnički neadekvatan."
    if ticked(a.get("acute")):
        return None, MR_NOT_APPLIED
    kind = values.get("mr_kind") or ""
    if not kind:
        return None, "Izaberite vrstu promene."
    size = number(values.get("size_mm"))
    meno, _how = mr_meno(report)
    if kind in ("follicle", "corpus_luteum"):
        if meno is None:
            return None, "Upišite poslednju menstruaciju (ili označite da je status nepoznat)."
        if meno != "pre":
            return None, ("Posle menopauze opišite promenu kao cistu; mali zaostali folikul možete ručno označiti kao "
                          "O-RADS MRI 1 uz razlog.")
        if size is None:
            return None, "Upišite najveći prečnik."
        if size > 30:
            return None, "Fiziološki nalaz je do 30 mm – veću promenu opišite kao cistu."
        return 1, "Fiziološki nalaz u premenopauzi (do 30 mm)."
    contrast = a.get("contrast")
    if not contrast:
        return None, "Izaberite način davanja kontrasta."
    if contrast == "none":
        return None, MR_NO_CONTRAST
    if kind == "lipid":
        lt = values.get("mr_lipid_tissue")
        if not lt:
            return None, "Izaberite izgled tkiva u promeni sa mašću."
        return (4, "Promena sa mašću i velikom količinom solidnog tkiva koje se imbibira.") if lt == "large" else \
            (2, "Promena sa mašću bez solidnog tkiva koje se imbibira (Rokitanski nodus se ne računa).")
    solid = kind == "solid" or values.get("mr_solid") == "yes"
    if kind != "solid" and not values.get("mr_solid"):
        return None, "Označite da li postoji solidno tkivo koje se imbibira."
    if solid:
        sig = values.get("mr_signal")
        if not sig:
            return None, "Izaberite signal solidnog tkiva na T2 i DWI."
        if sig == "dark":
            if "dwi" not in as_list(a.get("sequences")):
                return None, "Bez DWI se ne može proceniti da li je solidno tkivo tamno i na DWI."
            return 2, "Sve solidno tkivo homogeno tamno na T2 i DWI."
        uterus = a.get("uterus")
        if contrast == "dce":
            tic = values.get("mr_tic")
            if not tic:
                return None, "Izaberite krivu intenzitet/vreme."
            if tic == "low":
                return 3, "Solidno tkivo sa krivom niskog rizika."
            if uterus == "absent":
                return None, ("Bez materice se krive srednjeg i visokog rizika ne razlikuju: izaberite O-RADS MRI 4 "
                              "ili 5 ručno uz razlog.")
            return (4, "Solidno tkivo sa krivom srednjeg rizika.") if tic == "intermediate" else \
                (5, "Solidno tkivo sa krivom visokog rizika.")
        if uterus == "absent":
            return None, ("Bez materice nema poređenja sa miometrijumom: izaberite O-RADS MRI 4 ili 5 ručno uz "
                          "razlog.")
        enh = values.get("mr_enh30")
        if not enh:
            return None, "Izaberite imbibiciju solidnog tkiva 30–40 s posle kontrasta."
        return (5, "Bez dinamskog snimanja: solidno tkivo se imbibira jače od miometrijuma.") if enh == "gt" else \
            (4, "Bez dinamskog snimanja: solidno tkivo se imbibira kao miometrijum ili slabije.")
    if kind == "multi":
        return 3, "Multilokularna cista bez masti i bez solidnog tkiva (glatke pregrade)."
    if kind == "paraovarian":
        return 2, "Paraovarijalna cista tankog glatkog zida, bez solidnog tkiva."
    fluid = values.get("mr_fluid")
    if not fluid:
        return None, "Izaberite sadržaj."
    if kind == "tube":
        tw = values.get("mr_tube_wall")
        if not tw:
            return None, "Izaberite izgled zida jajovoda."
        if fluid == "simple" and tw == "thin":
            return 2, "Proširen jajovod sa prostim sadržajem i tankim zidom."
        return 3, "Proširen jajovod sa sadržajem koji nije prost ili sa zadebljanim zidom."
    if kind == "uni":
        wall = values.get("mr_wall")
        if not wall:
            return None, "Izaberite da li se zid ciste imbibira."
        if fluid == "haemorrhagic":
            if meno is None:
                return None, "Upišite poslednju menstruaciju (ili označite da je status nepoznat)."
            if size is None:
                return None, "Upišite najveći prečnik."
            if meno == "pre" and size <= 30:
                return 1, "Hemoragična cista do 30 mm u premenopauzi."
        if wall == "none":
            return 2, "Unilokularna cista čiji se zid ne imbibira."
        if fluid in ("simple", "endometriotic"):
            return 2, "Unilokularna cista prostog ili endometriotičnog sadržaja, gladak zid koji se imbibira."
        return 3, "Unilokularna cista hemoragičnog, proteinskog ili mucinoznog sadržaja, gladak zid koji se imbibira."
    return None, "Nepoznata vrsta promene."


def mr_protocol_missing(report: dict) -> list[str]:
    """Labels of the minimum-protocol sequences not ticked (warned on screen and printed)."""
    done = set(as_list((report.get("answers") or {}).get("sequences")))
    return [o.label for o in MR_SEQUENCES.options if o.id not in done]


def mr_report_category(report: dict) -> int | None:
    a = report.get("answers") or {}
    if is_child(report) or (ticked(a.get("acute")) and a.get("adequacy") != "inadequate"):
        return None
    cats = [c for c in (final_category(x, report) for x in report.get("lesions") or []) if c is not None]
    if a.get("adequacy") == "inadequate" and not cats:
        cats.append(0)
    if report.get("no_lesions") and a.get("adequacy") != "inadequate":
        cats.append(1)
    if a.get("peritoneal") == "yes":
        cats.append(5)
    return max(cats) if cats else None


def mr_missing(report: dict) -> list[tuple[str, str]]:
    gaps: list[tuple[str, str]] = []
    a = report.get("answers") or {}
    if not valid_patient_id(str(report.get("patient_id") or "")):
        gaps.append(("patient_id", f"ID pacijenta ({PATIENT_ID_RULE})"))
    try:
        date.fromisoformat(report.get("exam_date") or "")
    except ValueError:
        gaps.append(("exam_date", "Datum pregleda"))
    age = age_of(a)
    if age is None or not 0 <= age <= 120:
        gaps.append(("age", "Starost (godine)"))
    child = is_child(report)
    if not child:
        cls, how = mr_meno(report)
        if cls is None:
            if ticked(a.get("meno_unknown")):
                gaps.append(("age", "Starost (za nepoznat menopauzni status)"))
            else:
                gaps.append(("lmp", "Poslednja menstruacija (ili „Nepoznato / materica uklonjena”)"
                             + (f": {how}" if how else "")))
    for f in (MR_UTERUS, MR_CONTRAST, MR_ADEQUACY, MR_ASCITES, MR_PERITONEAL):
        if not a.get(f.key):
            gaps.append((f.key, f.label))
    if not as_list(a.get("sequences")):
        gaps.append(("sequences", MR_SEQUENCES.label))
    lesions = report.get("lesions") or []
    inadequate = a.get("adequacy") == "inadequate"
    if not lesions and not report.get("no_lesions") and not inadequate:
        gaps.append(("lesions", "Promene (ili „Bez promena na jajnicima i adneksama”)"))
    not_scored = child or ticked(a.get("acute")) or a.get("contrast") == "none"
    for x in lesions:
        n, v = x.get("n"), x.get("values") or {}
        for key in mr_needs(v, report):
            if key in MR_OPTIONAL:
                continue
            if v.get(key) in (None, "", []):
                gaps.append((f"l{n}.{key}", f"Promena {n}: {FIELDS[key].label.lower()}"))
        if child:
            continue
        calc, why = mr_category(v, report)
        final = x.get("final")
        if calc is None and not isinstance(final, int) and not not_scored \
                and all(f"l{n}." not in k for k, _t in gaps):
            gaps.append((f"l{n}.mr_kind", f"Promena {n}: {why}"))
        if isinstance(final, int) and final != calc and not str(x.get("reason") or "").strip():
            gaps.append((f"l{n}.final", f"Promena {n}: razlog promene izračunatog skora"))
    return gaps


def mr_lesion_text(report: dict, lesion: dict) -> list[str]:
    v, c = lesion.get("values") or {}, lesion.get("comments") or {}
    n = lesion.get("n")
    head = f"Promena {n} ({SIDE_WORD.get(v.get('side'), '')})".replace(" ()", "")
    first = _with_comment(label_of(MR_KIND, v.get("mr_kind")), c.get("mr_kind"))
    parts = [first] if first else []
    for key in mr_needs(v, report):
        if key in ("side", "mr_kind"):
            continue
        label = {"size_mm": "najveći prečnik", "mr_dx": "dijagnoza"}.get(key) or _lc(FIELDS[key].label)
        p = _pair(FIELDS[key], v, c, label)
        if p:
            parts.append(p)
    if c.get("side"):
        parts.append(f"strana: {c['side']}")
    lines = [f"{head}: " + "; ".join(parts) + "."]
    if is_child(report):
        return lines
    calc = mr_category(v, report)[0]
    final = final_category(lesion, report)
    if final is not None:
        cat = f"Skor: O-RADS MRI {final} – {_lc(MR_LABELS[final])}"
        if isinstance(lesion.get("final"), int) and lesion["final"] != calc:
            was = f"O-RADS MRI {calc}" if calc is not None else "nije izračunat"
            cat += f" (izračunato: {was}; promenjeno: {str(lesion.get('reason') or '').strip()})"
        lines.append(cat + ".")
    return lines


def mr_report_text(report: dict, names: dict | None = None) -> str:
    names = names or {}
    a, c = report.get("answers") or {}, report.get("comments") or {}
    who = report.get("finalized_by") or report.get("doctor") or ""
    age = age_of(a)
    lines = [MR_HEADING,
             f"ID pacijenta: {report.get('patient_id') or ''}    Datum pregleda: {date_label(report.get('exam_date'))}"
             + (f"    Starost: {age} god." if age is not None else ""),
             f"Lekar: {names.get(who, who)}", ""]
    child = is_child(report)
    if child:
        lines += [PAED_NOTE.replace("O-RADS nije", "O-RADS MRI nije").replace("kategorija", "skor"), ""]
    meno, how = mr_meno(report)
    if meno is not None and not child:
        line = how if how.startswith("Menopauzni status") else f"Menopauzni status: {how[0].lower() + how[1:]}"
        lines.append(_with_comment(line, c.get("lmp") or c.get("meno_unknown")))
    for f in (INDICATION, MR_ACUTE, MR_UTERUS, MR_SEQUENCES, MR_CONTRAST, MR_ADEQUACY):
        p = _pair(f, a, c)
        if p:
            lines.append(p + ("" if p.endswith(".") else "."))
    gone = mr_protocol_missing(report)
    if gone and as_list(a.get("sequences")):
        lines.append("Minimalni protokol nije ispunjen (nedostaje: " + "; ".join(_lc(g) for g in gone)
                     + "); tačnost skora je manja.")
    if a.get("contrast") == "nondce":
        lines.append("Bez dinamskog snimanja tačnost O-RADS MRI skora je manja.")
    lines.append("")
    lesions = renumber(list(report.get("lesions") or []))
    if report.get("no_lesions") and not lesions:
        lines.append(_with_comment("Bez promena na jajnicima i adneksama.", c.get("no_lesions")))
    for x in lesions:
        lines += mr_lesion_text(report, x)
        lines.append("")
    per = [p for p in (_pair(f, a, c) for f in MR_PERITONEUM) if p]
    if per:
        lines.append("Peritoneum: " + "; ".join(_lc(p) if i else p for i, p in enumerate(per)) + ".")
    rec = _with_comment(str(a.get("rec_text") or "").strip(), c.get("rec_text"))
    if rec:
        lines.append("Preporuka: " + (rec if rec.endswith(".") else rec + "."))
    lines.append("")
    cat = mr_report_category(report)
    concl = _with_comment(str(a.get("conclusion") or "").strip(), c.get("conclusion"))
    if cat is not None:
        summary = f"Ukupni skor O-RADS MRI {cat} – {_lc(MR_LABELS[cat])} ({MR_EDITION})."
    elif ticked(a.get("acute")) and not child:
        summary = MR_NOT_APPLIED
    elif a.get("contrast") == "none" and not child:
        summary = MR_NO_CONTRAST
    else:
        summary = ""
    if concl or summary:
        text = (concl.rstrip(".") + ". " if concl else "") + summary
        lines.append("ZAKLJUČAK: " + text.strip())
    text = "\n".join(lines).rstrip() + "\n"
    if report.get("status") == "final" and report.get("finalized_at"):
        at = datetime.fromisoformat(report["finalized_at"])
        text += f"\nElektronski potpisao: {names.get(who, who)}, {at:%d.%m.%Y. %H:%M}\n"
    return re.sub(r"\n{3,}", "\n\n", text)


def lesion_needs(values: dict, report: dict) -> tuple[str, ...]:
    """The keys a lesion of this report needs (the form shows only these)."""
    return mr_needs(values, report) if is_mri(report) else needs(values.get("kind"))


def lesion_fields(report: dict | None) -> tuple:
    return MR_LESION_FIELDS if is_mri(report) else LESION_FIELDS


def labels(report: dict | None) -> dict:
    return MR_LABELS if is_mri(report) else LABELS


def title_of(report: dict | None) -> str:
    return MR_TITLE if is_mri(report) else TITLE


def badge_text(cat: int | None, report: dict | None = None) -> str:
    name = "O-RADS MRI" if is_mri(report) else "O-RADS"
    return f"{name} {cat}" if cat is not None else f"{name} –"


# ------------------------------------------------------------------------------------------------ the report
def blank(patient: str = "", exam_date: str | None = None, doctor: str | None = None, kind: str = "us") -> dict:
    return {"id": None, "modality": MR if kind == MR else "us", "patient_id": patient, "exam_date": exam_date or date.today().isoformat(), "doctor": doctor,
            "status": "draft", "answers": {}, "comments": {}, "lesions": [], "no_lesions": False,
            "report_rec": [], "report_rec_auto": True, "lab": [], "version": None}


def new_lesion(n: int) -> dict:
    return {"n": n, "values": {}, "comments": {}, "final": None, "reason": "", "rec": [], "rec_auto": True,
            "rec_other": ""}


def renumber(lesions: list[dict]) -> list[dict]:
    return [dict(x, n=i) for i, x in enumerate(lesions, 1)]


def missing(report: dict) -> list[tuple[str, str]]:
    """[(key, Serbian text)] still needed before signing. Keys: field keys, 'l<n>.<key>' for a lesion."""
    return _missing(report) + size_gaps(report, mm_fields(FIELDS), (("lesions", "l", "Promena"),))


def _missing(report: dict) -> list[tuple[str, str]]:
    if is_mri(report):
        return mr_missing(report)
    gaps: list[tuple[str, str]] = []
    a = report.get("answers") or {}
    if not valid_patient_id(str(report.get("patient_id") or "")):
        gaps.append(("patient_id", f"ID pacijenta ({PATIENT_ID_RULE})"))
    try:
        date.fromisoformat(report.get("exam_date") or "")
    except ValueError:
        gaps.append(("exam_date", "Datum pregleda"))
    age = age_of(a)
    if age is None or not 0 <= age <= 120:
        gaps.append(("age", "Starost (godine)"))
    child = is_child(report)
    if not child:
        cls, how = meno_class(report)
        if cls is None:
            if ticked(a.get("meno_unknown")):
                gaps.append(("age", "Starost (za nepoznat menopauzni status)"))
            else:
                gaps.append(("lmp", "Poslednja menstruacija (ili „Nepoznato / materica uklonjena”)"
                             + (f": {how}" if how else "")))
    if not a.get("technique"):
        gaps.append(("technique", "Tehnika pregleda"))
    if not a.get("adequacy"):
        gaps.append(("adequacy", "Tehnička procena"))
    if not a.get("ascites"):
        gaps.append(("ascites", "Slobodna tečnost"))
    if not a.get("peritoneal"):
        gaps.append(("peritoneal", "Peritonealni čvorovi"))
    if peritoneal_finding(report):
        if not a.get("other_cause"):
            gaps.append(("other_cause", "Da li su ascites / čvorovi objašnjeni drugim uzrokom"))
        elif a.get("other_cause") == "yes" and not str(a.get("cause_text") or "").strip():
            gaps.append(("cause_text", "Drugi uzrok ascitesa / čvorova (koji)"))
    lesions = report.get("lesions") or []
    inadequate = a.get("adequacy") == "inadequate"
    if not lesions and not report.get("no_lesions") and not inadequate and len(ovaries_na(report)) < 2:
        gaps.append(("lesions", "Promene (ili „Bez promena na jajnicima i adneksama”)"))
    for x in lesions:
        n, v = x.get("n"), x.get("values") or {}
        unseen = ticked(v.get("unseen"))
        for key in needs(v.get("kind")):
            if key in OPTIONAL or (unseen and key != "side"):
                continue
            val = v.get(key)
            if val in (None, "", []):
                gaps.append((f"l{n}.{key}", f"Promena {n}: {FIELDS[key].label.lower()}"))
        if any(dims_of(v)) and not all(dims_of(v)):
            gaps.append((f"l{n}.dims_mm", f"Promena {n}: sve tri dimenzije (ili nijedna)"))
        if not unseen and v.get("kind") == "solid" and v.get("contour") == "smooth" and _cs(v) in (2, 3) \
                and not v.get("shadow"):
            gaps.append((f"l{n}.shadow", f"Promena {n}: akustična senka"))
        if child:
            continue
        calc, why = category(v, report)
        final = x.get("final")
        if calc is None and not isinstance(final, int) and all(f"l{n}." not in k for k, _t in gaps):
            gaps.append((f"l{n}.kind", f"Promena {n}: {why}"))
        if isinstance(final, int) and final != calc and not str(x.get("reason") or "").strip():
            gaps.append((f"l{n}.final", f"Promena {n}: razlog promene izračunate kategorije"))
        if not (x.get("rec") or str(x.get("rec_other") or "").strip()) and offered(report, x):
            gaps.append((f"l{n}.rec", f"Promena {n}: preporuka (štiklirajte bar jednu rečenicu)"))
    return gaps


SIDE_WORD = {"R": "desno", "L": "levo", "mid": "središnje / nejasne strane"}


# ------------------------------------------------------------------------------------------------ size over time
def _mm(x) -> float | None:
    return size_mm(x)                            # C44: a plain number above 0 (never "inf" or "nan")


def dims_of(values: dict) -> list[float | None]:
    """The three dimensions in mm (None where not typed)."""
    d = list(as_list(values.get("dims_mm")))[:3] + [None, None, None]
    return [_mm(x) for x in d[:3]]


def average_linear(values: dict) -> float | None:
    """ACR GC 7: (L + W + H) / 3 in mm, one decimal; None unless all three are typed."""
    d = dims_of(values)
    return round(sum(d) / 3, 1) if all(d) else None


def _num(x: float) -> str:
    return (f"{x:.1f}".rstrip("0").rstrip(".")).replace(".", ",")


def date_sr(iso: str | None) -> str:
    try:
        return date.fromisoformat(iso or "").strftime("%d.%m.%Y")
    except ValueError:
        return str(iso or "")


def prior_of(report: dict, lesion: dict) -> dict:
    """What a lesion taken over from an earlier signed report keeps from it: report id, date, its number there, the
    largest diameter, the three dimensions and the average linear dimension (None where the earlier report had none)."""
    v = lesion.get("values") or {}
    return {"report_id": report.get("id"), "exam_date": report.get("exam_date"), "n": lesion.get("n"),
            "size_mm": _mm(v.get("size_mm")), "dims_mm": [d for d in dims_of(v)] if all(dims_of(v)) else None,
            "ald": average_linear(v)}


def size_parts(lesion: dict) -> list[str]:
    """The printed size words after the largest diameter (ACR Report Template): the three dimensions, the average
    linear dimension and, for a lesion taken over, the earlier value with its date. No percentage, no verdict."""
    v, prior = lesion.get("values") or {}, lesion.get("prior") or {}
    out, ald = [], average_linear(v)
    when = date_sr(prior.get("exam_date")) if prior else ""
    if ald is not None:
        out.append("dimenzije: " + " × ".join(_num(d) for d in dims_of(v)) + " mm")
        line = f"prosečna linearna dimenzija: {_num(ald)} mm"
        if prior.get("ald") is not None:
            line += f", ranije {_num(prior['ald'])} mm ({when})"
        out.append(line)
    if prior and (ald is None or prior.get("ald") is None) and prior.get("size_mm") is not None:
        out.append(f"najveći prečnik ranije: {_num(prior['size_mm'])} mm ({when})")
    return out


def growth(report: dict, lesion: dict) -> dict | None:
    """On screen only: the change since the earlier report - by the average linear dimension when both reports have
    three dimensions, else by the largest diameter. {measure, was, now, pct, months}; None without a comparison."""
    prior, v = lesion.get("prior") or {}, lesion.get("values") or {}
    if not prior:
        return None
    now, was, measure = average_linear(v), prior.get("ald"), "ald"
    if now is None or was is None:
        now, was, measure = _mm(v.get("size_mm")), prior.get("size_mm"), "size"
    if now is None or not was:
        return None
    try:
        a, b = date.fromisoformat(prior.get("exam_date") or ""), date.fromisoformat(report.get("exam_date") or "")
        months = (b.year - a.year) * 12 + b.month - a.month - (1 if b.day < a.day else 0)
    except ValueError:
        months = None
    return {"measure": measure, "was": was, "now": now, "pct": round((now - was) / was * 100), "months": months}


def growth_text(report: dict, lesion: dict) -> str:
    """The screen line of growth(); never printed."""
    g = growth(report, lesion)
    prior = lesion.get("prior") or {}
    if not prior:
        return ""
    head = f"Ranije: nalaz od {date_sr(prior.get('exam_date'))}, promena {prior.get('n')}"
    if g is None:
        return head + " (veličina za poređenje nije uneta)."
    what = "prosečna linearna dimenzija" if g["measure"] == "ald" else "najveći prečnik"
    sign = "+" if g["pct"] > 0 else ""
    since = f", posle {g['months']} mes." if g["months"] is not None else ""
    return (f"{head}: {what} {_num(g['was'])} mm → sada {_num(g['now'])} mm ({sign}{g['pct']} %{since}). "
            "ACR: smanjenje ili porast od 10–15 % prosečne linearne dimenzije menja praćenje.")


def take_over(report: dict, earlier: dict) -> list[dict]:
    """The lesions of an earlier signed O-RADS US report as new lesions of this report (renumbered after the ones
    already here): side, kind and descriptors are copied for the doctor to check; the sizes stay empty to be measured
    again and the earlier sizes go to lesion["prior"]. The diagram place is kept. Nothing in the earlier report
    changes."""
    if is_mri(report) or is_mri(earlier) or earlier.get("status") != "final":
        return []
    out, start = [], len(report.get("lesions") or [])
    for i, x in enumerate(earlier.get("lesions") or [], 1):
        y = new_lesion(start + i)
        vals = {k: val for k, val in (x.get("values") or {}).items() if k not in ("size_mm", "dims_mm", "unseen")}
        y["values"] = vals
        y["prior"] = prior_of(earlier, x)
        if x.get("pos"):
            y["pos"] = list(x["pos"])
        out.append(y)
    return out


def _lc(s: str) -> str:
    s = str(s or "")
    return s[0].lower() + s[1:] if len(s) > 1 and s[0].isupper() and s[1].islower() else s


def _with_comment(text: str, comment: str | None) -> str:
    c = (comment or "").strip()
    if not c:
        return text
    return f"{text} ({c})" if text else f"({c})"


def _val(field: TField, v) -> str:
    if field.kind in ("radio", "combo"):
        return _lc(label_of(field, v))
    if field.kind == "check":
        return ", ".join(_lc(label_of(field, x)) for x in as_list(v))
    if field.kind == "mm":
        return f"{str(v).replace('.', ',')} mm" if str(v or "").strip() else ""
    return str(v or "").strip()


def _pair(field: TField, values: dict, comments: dict, label: str | None = None) -> str:
    val = _val(field, values.get(field.key))
    com = comments.get(field.key)
    if not val and not (com or "").strip():
        return ""
    return f"{label or field.label}: " + _with_comment(val, com)


def lesion_text(report: dict, lesion: dict) -> list[str]:
    if is_mri(report):
        return mr_lesion_text(report, lesion)
    v, c = lesion.get("values") or {}, lesion.get("comments") or {}
    n = lesion.get("n")
    kind = v.get("kind") or ""
    head = f"Promena {n} ({SIDE_WORD.get(v.get('side'), '')})".replace(" ()", "")
    first = _with_comment(label_of(KIND, kind), c.get("kind"))
    parts = [first] if first else []
    for key in needs(kind):
        if key in ("side", "kind"):
            continue
        if key == "dims_mm":
            parts.extend(size_parts(lesion))
            continue
        p = _pair(FIELDS[key], v, c, {"size_mm": "najveći prečnik"}.get(key) or _lc(FIELDS[key].label))
        if p:
            parts.append(p)
    if c.get("side"):
        parts.append(f"strana: {c['side']}")
    lines = [f"{head}: " + "; ".join(parts) + "."]
    if is_child(report):
        return lines
    calc = category(v, report)[0]
    final = final_category(lesion, report)
    if final is not None:
        cat = f"Kategorija: O-RADS {final} – {_lc(LABELS[final])}"
        if isinstance(lesion.get("final"), int) and lesion["final"] != calc:
            was = f"O-RADS {calc}" if calc is not None else "nije izračunata"
            cat += f" (izračunato: {was}; promenjeno: {str(lesion.get('reason') or '').strip()})"
        lines.append(cat + ".")
    recs = [str(t).strip() for t in lesion.get("rec") or [] if str(t).strip()]
    if str(lesion.get("rec_other") or "").strip():
        recs.append(str(lesion["rec_other"]).strip())
    if recs:
        lines.append("Preporuka: " + " ".join(r if r.endswith(".") else r + "." for r in recs))
    return lines


def report_text(report: dict, names: dict | None = None) -> str:
    """The report as plain text (Serbian), stored at signing and printed."""
    if is_mri(report):
        return mr_report_text(report, names)
    names = names or {}
    a, c = report.get("answers") or {}, report.get("comments") or {}
    who = report.get("finalized_by") or report.get("doctor") or ""
    age = age_of(a)
    lines = [HEADING,
             f"ID pacijenta: {report.get('patient_id') or ''}    Datum pregleda: {date_label(report.get('exam_date'))}"
             + (f"    Starost: {age} god." if age is not None else ""),
             f"Lekar: {names.get(who, who)}", ""]
    child = is_child(report)
    if child:
        lines += [PAED_NOTE, ""]
    ex = []
    meno, how = meno_class(report)
    if meno is not None and not child:
        line = how if how.startswith("Menopauzni status") else f"Menopauzni status: {how[0].lower() + how[1:]}"
        ex.append(_with_comment(line, c.get("lmp") or c.get("meno_unknown")))
    for f in (PREGNANT, INDICATION, TECHNIQUE, ADEQUACY):
        p = _pair(f, a, c)
        if p:
            ex.append(p + ("" if p.endswith(".") else "."))
        if f is PREGNANT:
            ex += [t.replace("Laboratorijski nalazi:", "Tumorski markeri:", 1) for t in TL.lines(report)]
    for k in ovaries_na(report):
        ex.append(_with_comment(f"{OVARY_WORD[k]}: {_lc(label_of(FIELDS[k], a.get(k)))} – {NA_TEXT}", c.get(k)) + ".")
    lines += ex
    lines.append("")
    lesions = renumber(list(report.get("lesions") or []))
    if report.get("no_lesions") and not lesions:
        lines.append(_with_comment("Bez promena na jajnicima i adneksama.", c.get("no_lesions")))
    for x in lesions:
        lines += lesion_text(report, x)
        lines.append("")
    per = [p for p in (_pair(f, a, c) for f in (ASCITES, NODULES)) if p]
    if peritoneal_finding(report):
        if a.get("other_cause") == "yes":
            per.append("Objašnjeno drugim uzrokom: " + str(a.get("cause_text") or "").strip())
        else:
            per.append("Bez drugog objašnjenja")
    if per:
        lines.append("Peritoneum: " + "; ".join(_lc(p) if i else p for i, p in enumerate(per)) + ".")
    rr = [str(t).strip() for t in report.get("report_rec") or [] if str(t).strip()]
    if rr:
        lines.append("Preporuka: " + " ".join(r if r.endswith(".") else r + "." for r in rr))
    lines.append("")
    cat = report_category(report)
    concl = _with_comment(str(a.get("conclusion") or "").strip(), c.get("conclusion"))
    summary = "" if cat is None else f"Ukupna kategorija O-RADS {cat} – {_lc(LABELS[cat])} ({EDITION})."
    if cat is None and not child and not_applicable(report):
        summary = f"{NA_TEXT} (jajnici nisu prikazani ili su odstranjeni; {EDITION})."
    if concl or summary:
        text = (concl.rstrip(".") + ". " if concl else "") + summary
        lines.append("ZAKLJUČAK: " + text.strip())
    text = "\n".join(lines).rstrip() + "\n"
    if report.get("status") == "final" and report.get("finalized_at"):
        at = datetime.fromisoformat(report["finalized_at"])
        text += f"\nElektronski potpisao: {names.get(who, who)}, {at:%d.%m.%Y. %H:%M}\n"
    return re.sub(r"\n{3,}", "\n\n", text)


def report_html(report: dict, names: dict | None = None) -> str:
    """The page for the printer and the PDF: black on white, like every printed page of the program."""
    text = report.get("report_text") if report.get("status") == "final" and report.get("report_text") \
        else report_text(report, names)
    lines = text.splitlines()
    title, rest = (lines[0], lines[1:]) if lines else ("", [])
    draft = "" if report.get("status") == "final" else "<p><b>NACRT – izveštaj nije potpisan</b></p>"
    body = "".join(f"<p>{escape(x).replace('  ', '&nbsp; ')}</p>" if x.strip() else "<p>&nbsp;</p>" for x in rest)
    return f"<html><body><p>{escape(title_of(report))}</p><h3>{escape(title)}</h3>{draft}{body}</body></html>"


# ------------------------------------------------------------------------------------------------ the database
SCHEMA = """
CREATE TABLE IF NOT EXISTS orads_reports (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id   TEXT NOT NULL,                 -- hospital patient ID, 1-999999 (never a name)
    exam_date    TEXT NOT NULL,                 -- ISO date of the examination
    doctor       TEXT,                          -- username of the doctor reporting it
    status       TEXT NOT NULL DEFAULT 'draft', -- draft | final
    category     INTEGER,                       -- the report category (highest, 0-5; NULL under 18)
    data         TEXT NOT NULL,                 -- JSON: answers, comments, lesions, no_lesions, report_rec, rules
    report_text  TEXT,                          -- the signed text
    created_by   TEXT, created_at TEXT, updated_by TEXT, updated_at TEXT,
    finalized_by TEXT, finalized_at TEXT,
    version      INTEGER NOT NULL DEFAULT 1     -- every save adds one (a save over a newer version is refused)
);
CREATE INDEX IF NOT EXISTS orads_reports_patient ON orads_reports (patient_id);
CREATE INDEX IF NOT EXISTS orads_reports_date ON orads_reports (exam_date);
CREATE INDEX IF NOT EXISTS orads_reports_updated ON orads_reports (updated_at);
CREATE TABLE IF NOT EXISTS orads_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL,
    at        TEXT NOT NULL,
    user      TEXT,
    action    TEXT NOT NULL,                    -- created | saved | finalized | reopened
    reason    TEXT,
    snapshot  TEXT                              -- the report as it was after the action (JSON)
);
CREATE INDEX IF NOT EXISTS orads_log_report ON orads_log (report_id);
"""


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def may_mri(user) -> bool:
    """O-RADS MRI: radiologists and the Administrator (coordinator, 10 Dec 2026)."""
    return user is None or user.can(PERM_MRI)


def may_edit(user, report: dict | None = None) -> bool:
    return (user is None or user.can(PERM_EDIT)) and (not is_mri(report) or may_mri(user))


def may_sign(user, report: dict | None = None) -> bool:
    return (user is None or user.can(PERM_SIGN)) and (not is_mri(report) or may_mri(user))


def may_print(user) -> bool:
    return user is None or user.can(PERM_PRINT)


def may_reopen(user, report: dict, now: datetime | None = None) -> bool:
    """A signed report back to a draft: the administrator always; the doctor who signed it, for REOPEN_DAYS days."""
    if report.get("status") != "final":
        return False
    if user is None or user.can(PERM_REOPEN):
        return True
    if is_mri(report) and not may_mri(user):
        return False
    if not user.can(PERM_REOPEN_OWN) or report.get("finalized_by") != user.username:
        return False
    try:
        limit = datetime.fromisoformat(report.get("finalized_at") or "") + timedelta(days=REOPEN_DAYS)
    except ValueError:
        return False
    return (now or datetime.now()) <= limit


def _stamped(report: dict) -> dict:
    """The data blob: each lesion with its calculated category at this save (calc) beside the doctor's own (final),
    and the edition of the rules."""
    lesions = []
    for x in renumber(list(report.get("lesions") or [])):
        calc = category(x.get("values") or {}, report)[0]
        lesions.append(dict(x, calc=calc))
    mri = is_mri(report)
    return {"modality": modality(report),
            "answers": report.get("answers") or {}, "comments": report.get("comments") or {}, "lesions": lesions,
            "no_lesions": bool(report.get("no_lesions")), "report_rec": list(report.get("report_rec") or []),
            "report_rec_auto": report.get("report_rec_auto", True) is not False, "rules": MR_RULES if mri else RULES,
            "lab": [] if mri else [dict(x) for x in report.get("lab") or [] if isinstance(x, dict) and TL.filled(x)],
            # the typed date of the last period stays in answers; the status worked out from it is stored too
            "meno": dict(zip(("class", "text"), (mr_meno if mri else meno_class)(dict(report, status="draft"))))}


class OradsStore:
    def __init__(self, conn):
        self.conn = conn
        from .order_reception import run_schema     # RO3: never commits a reception half-way
        run_schema(conn, SCHEMA, "orads_log")

    def _row(self, r) -> dict | None:
        if r is None:
            return None
        d = dict(r)
        try:
            data = json.loads(d.pop("data") or "{}")
        except ValueError:
            data = {}
        d["modality"] = MR if data.get("modality") == MR else "us"
        for k in ("answers", "comments"):
            d[k] = data.get(k) or {}
        d["lesions"] = data.get("lesions") or []
        d["no_lesions"] = bool(data.get("no_lesions"))
        d["report_rec"] = list(data.get("report_rec") or [])
        d["report_rec_auto"] = data.get("report_rec_auto", True) is not False
        d["rules"] = data.get("rules") or (MR_RULES if d["modality"] == MR else RULES)
        d["meno"] = data.get("meno") if isinstance(data.get("meno"), dict) else None
        d["lab"] = [x for x in data.get("lab") or [] if isinstance(x, dict)]
        return d

    def get(self, report_id: int) -> dict | None:
        return self._row(self.conn.execute("SELECT * FROM orads_reports WHERE id=?", (report_id,)).fetchone())

    def list(self, search: str = "", limit: int = 300, kinds: tuple = ("us", MR)) -> list[dict]:
        """The newest reports (each with its modality); kinds: the modalities the user may see."""
        s = re.sub(r"\D", "", search or "")
        sql = "SELECT id, patient_id, exam_date, doctor, status, category, updated_at, data FROM orads_reports"
        args: list = []
        if s:
            sql += " WHERE patient_id LIKE ?"
            args.append(f"{int(s)}%" if s.strip("0") else s + "%")
        sql += " ORDER BY exam_date DESC, id DESC LIMIT ?"
        args.append(limit)
        out = []
        for r in self.conn.execute(sql, args):
            d = dict(r)
            blob = d.pop("data") or ""
            d["modality"] = MR if blob.startswith('{"modality": "mri"') else "us"   # _stamped puts it first
            if d["modality"] in kinds:
                out.append(d)
        return out

    def of_patient(self, patient: str) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM orads_reports WHERE patient_id=? ORDER BY exam_date DESC, id DESC",
                                 (patient_id(patient),))
        return [self._row(r) for r in rows]

    def earlier_for(self, report: dict) -> list[dict]:
        """The signed O-RADS ultrasound reports of the same patient that a report can take lesions over from: not
        itself, examined on or before its date, newest first."""
        if is_mri(report) or not valid_patient_id(str(report.get("patient_id") or "")):
            return []
        day = report.get("exam_date") or ""
        return [r for r in self.of_patient(report["patient_id"])
                if r and r.get("status") == "final" and not is_mri(r) and r.get("id") != report.get("id")
                and (r.get("exam_date") or "") <= day and r.get("lesions")]

    def stamp(self) -> tuple:
        return tuple(self.conn.execute("SELECT COUNT(*), MAX(updated_at), MAX(id) FROM orads_reports").fetchone())

    def log(self, report_id: int) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT at, user, action, reason, snapshot FROM orads_log WHERE report_id=? ORDER BY id", (report_id,))]

    def _log(self, report_id: int, user, action: str, reason: str | None = None) -> None:
        snap = self.get(report_id)
        self.conn.execute("INSERT INTO orads_log (report_id, at, user, action, reason, snapshot) VALUES (?,?,?,?,?,?)",
                          (report_id, _now(), getattr(user, "username", None), action, reason,
                           json.dumps(snap, ensure_ascii=False, default=str)))

    @staticmethod
    def _check(report: dict) -> tuple[str, str]:
        pid = patient_id(report.get("patient_id"))
        try:
            day = date.fromisoformat(report.get("exam_date") or "").isoformat()
        except ValueError:
            raise OradsError("Unesite datum pregleda.") from None
        return pid, day

    def _changed(self, rid: int) -> str:
        """Why a save over the version that was opened was refused (C42): signed, deleted or saved by someone else."""
        old = self.get(rid)
        if old is None:
            return "Nalaz više ne postoji."
        if old["status"] == "final":
            return "Nalaz je u međuvremenu potpisan – izmene nisu sačuvane."
        return (f"Nalaz je u međuvremenu sačuvao {old.get('updated_by') or 'drugi korisnik'} "
                f"({old.get('updated_at') or ''}) – vaše izmene nisu sačuvane.")

    def save(self, report: dict, user=None) -> dict:
        """A draft: new (id None) or over the version that was opened. Returns the stored report."""
        if not may_edit(user):
            raise OradsError("O-RADS nalaz piše radiolog ili ginekolog (ili administrator).")
        if not may_edit(user, report):
            raise OradsError("O-RADS MRI nalaz piše radiolog (ili administrator).")
        pid, day = self._check(report)
        data = _stamped(report)
        cat = report_category(report)
        now, who = _now(), getattr(user, "username", None)
        doctor = report.get("doctor") or who
        blob = json.dumps(data, ensure_ascii=False)
        with self.conn:
            if report.get("id") is None:
                cur = self.conn.execute(
                    "INSERT INTO orads_reports (patient_id, exam_date, doctor, status, category, data, created_by,"
                    " created_at, updated_by, updated_at, version) VALUES (?,?,?,'draft',?,?,?,?,?,?,1)",
                    (pid, day, doctor, cat, blob, who, now, who, now))
                rid = cur.lastrowid
                self._log(rid, user, "created")
            else:
                rid = report["id"]
                old = self.get(rid)
                if old is None:
                    raise OradsError("Nalaz više ne postoji.")
                if old["status"] == "final":
                    raise ConflictError("Nalaz je u međuvremenu potpisan – izmene nisu sačuvane.")
                if old["version"] != report.get("version"):
                    raise ConflictError(f"Nalaz je u međuvremenu sačuvao {old.get('updated_by') or 'drugi korisnik'}"
                                        f" ({old.get('updated_at') or ''}) – vaše izmene nisu sačuvane.")
                cur = self.conn.execute(
                    "UPDATE orads_reports SET patient_id=?, exam_date=?, doctor=?, category=?, data=?, updated_by=?,"
                    " updated_at=?, version=version+1"
                    " WHERE id=? AND version=? AND status='draft'",
                    (pid, day, doctor, cat, blob, who, now, rid, report.get("version")))
                if cur.rowcount != 1:            # C42: another PC saved or signed it at the same moment
                    raise ConflictError(self._changed(rid))
                self._log(rid, user, "saved")
        return self.get(rid)

    def finalize(self, report: dict, user=None, names: dict | None = None) -> dict:
        """Saves and signs: the report must be complete (missing()); the signer becomes the doctor."""
        if not may_sign(user, report):
            raise OradsError("Nalaz potpisuje radiolog ili ginekolog (ili administrator); O-RADS MRI samo radiolog.")
        gaps = missing(report)
        if gaps:
            raise OradsError("Nedostaje: " + "; ".join(t for _k, t in gaps[:6]) + ("…" if len(gaps) > 6 else ""))
        who = getattr(user, "username", None)
        stored = self.save(dict(report, doctor=who or report.get("doctor")), user)
        now = _now()
        stored.update(status="final", finalized_by=who, finalized_at=now)
        text = report_text(stored, names)
        with self.conn:
            cur = self.conn.execute("UPDATE orads_reports SET status='final', finalized_by=?, finalized_at=?,"
                                    " report_text=?, updated_by=?, updated_at=?, version=version+1"
                                    " WHERE id=? AND version=?",
                                    (who, now, text, who, now, stored["id"], stored["version"]))
            if cur.rowcount != 1:
                raise ConflictError("Nalaz je u međuvremenu promenjen – potpis nije sačuvan.")
            self._log(stored["id"], user, "finalized")
        return self.get(stored["id"])

    def reopen(self, report_id: int, user=None, reason: str = "") -> dict:
        """A signed report back to a draft (may_reopen); the signed text stays in orads_log."""
        r = self.get(report_id)
        if r is None:
            raise OradsError("Nalaz više ne postoji.")
        if not may_reopen(user, r):
            raise OradsError(f"Potpisan nalaz menja lekar koji ga je potpisao (do {REOPEN_DAYS} dana) ili "
                             "administrator.")
        if not reason.strip():
            raise OradsError("Navedite razlog izmene potpisanog nalaza.")
        who = getattr(user, "username", None)
        with self.conn:
            cur = self.conn.execute("UPDATE orads_reports SET status='draft', finalized_by=NULL, finalized_at=NULL,"
                                    " report_text=NULL, updated_by=?, updated_at=?, version=version+1"
                                    " WHERE id=? AND status='final'", (who, _now(), report_id))
            if cur.rowcount != 1:      # another PC opened it for a change at the same moment
                raise ConflictError("Nalaz je u međuvremenu već otvoren za izmenu.")
            self._log(report_id, user, "reopened", reason.strip())
        return self.get(report_id)


def show_risk(db) -> bool:
    """The Administrator's switch (shared database): risk bands on screen only. Default off."""
    try:
        return (db.setting(RISK_KEY, "0") or "0") == "1"
    except (AttributeError, *storage.Errors):     # no settings (tests, an old DB): off
        return False
