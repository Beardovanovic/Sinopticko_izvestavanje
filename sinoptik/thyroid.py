"""Nuklearna medicina: ultrasound of the thyroid with EU-TIRADS and ACR TI-RADS (no Qt here, tested on its own).

Bojan, 2 Dec 2026: "Add a workplace Nuklearna medicina and make EU-TIRADS and ACR-TIRADS forms like you did for
BIRADS with graphical options and descriptions and recommendations". Design: /mnt/project-files/nuklearna-medicina/
ulazi.md (accepted by the coordinator the same evening). This module is the first part (NM-1): the form, the
calculation and the store. The window, the order to the laboratory and the link to the Bethesda thyroid cytology
come in later parts.

- One report is one examination of the whole thyroid (both lobes and the isthmus), with any number of nodules and
  cervical lymph nodes. Every field has its own comment, as in the BI-RADS form (imaging.py).
- One set of ticks per nodule feeds both systems. ACR TI-RADS points and level and the EU-TIRADS category are
  calculated; the doctor confirms them, and changes one only with a written reason (both values stay in the log).
- Sources: Russ et al., Eur Thyroid J 2017;6:225-237 (EU17: categories, high-risk features, FNA above 20/15/10 mm);
  Durante et al., Eur Thyroid J 2023;12:e230067 (ETA23: follow-up of nodules not punctured, doubtful high-risk
  features -> 4, FNA regardless of category with a suspicious lymph node or extrathyroidal extension);
  Tessler et al., J Am Coll Radiol 2017;14:587-595 (ACR17: points, TR1-TR5, FNA and follow-up at 25/15/10 and
  15/10/5 mm, at most two nodules punctured and four followed, growth); Leenhardt et al., Eur Thyroid J
  2013;2:147-159 (ETA13: lymph node normal / indeterminate / suspicious).
- Bojan, 2 Dec 20:41 Belgrade: "Don't add ROM and don't add MKB codes" – no malignancy-risk percentage and no
  diagnosis code anywhere in the form, the recommendations or the report.

The reports live in the shared database in the tables nm_reports and nm_log, made when first needed (like the
imaging centre), so no schema version is needed. Privacy (v0.32): only the hospital patient ID, never a name.
All lengths in mm (v0.57).

Option values are stored as stable ids (labels may still be reworded): see Opt, label_of() and id_of().

Stable API:
    NmStore(conn): list(search, limit) / get(id) / of_patient(pid) / save(report, user) / finalize(report, user)
                   / reopen(id, user, reason) / log(id) / stamp()
    blank(...) / new_nodule(n) / new_node(n) / nodules_from(previous, n0)
    acr_points(values) / acr_level(total) / eu_category(values) / node_class(values) / growth(prev, now)
    taller_suggestion(size) / longer_suggestion(size) / shape_suggestion(values) / volume_ml(dims) / recommend_eu(...) / recommend_acr(...) / acr_selection(report)
    evaluate(report) / missing(report) / report_text(report, names)
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import escape

from .imaging import PATIENT_ID_RULE, ImagingError, date_label, number, valid_patient_id  # noqa: F401
from .imaging import mm_fields, size_gaps
from .imaging import patient_id as _patient_id
from . import thyroid_lab

EDITION_EU = "EU-TIRADS (ETA 2017)"
EDITION_ACR = "ACR TI-RADS (2017)"
TITLE = "Nuklearna medicina"

# permissions (auth.PERMISSIONS gets them with the window, part NM-2). Bojan, 2 Dec 2026: specialists and residents
# work there; a resident writes drafts (nm_report) but only a specialist or the administrator signs (nm_sign).
PERM_EDIT, PERM_SIGN = "nm_report", "nm_sign"
PERM_REOPEN, PERM_REOPEN_OWN = "nm_reopen", "nm_reopen_own"
PERM_PRINT = "nm_print"           # residents print nothing (as everywhere in the program)
REOPEN_DAYS = 3

SYSTEMS = {"both": "EU-TIRADS i ACR TI-RADS", "eu": "EU-TIRADS", "acr": "ACR TI-RADS"}
# Bojan, 2 Dec 2026: the department reports EU-TIRADS only. The report prints the systems of the per-report setting
# (default "eu"); ACR TI-RADS is still calculated from the same ticks and shown on screen beside it, and when the
# two disagree on FNA the doctor sees both and ticks the final recommendation, which is what prints.
DEFAULT_SYSTEMS = "eu"


class ThyroidError(Exception):
    pass


class ConflictError(ThyroidError):
    """Someone saved the report since it was opened."""


def patient_id(text) -> str:
    """The hospital patient ID, 1 to 999999 (the same rule as pathology and the imaging centre)."""
    try:
        return _patient_id(text)
    except ImagingError as e:
        raise ThyroidError(str(e)) from None


# ------------------------------------------------------------------------------------------------ fields
@dataclass(frozen=True)
class Opt:
    id: str
    label: str
    acr: int | None = None        # ACR TI-RADS points of the option (None: not scored)
    legacy: bool = False          # kept only so old reports read as before; the form shows it only when it is set


@dataclass(frozen=True)
class TField:
    key: str
    label: str
    kind: str                     # radio | check | combo | text | mm | mm3 | num
    options: tuple = ()           # Opt
    hint: str = ""                # the short description under the label (definition from the sources)


def _o(*rows) -> tuple:
    return tuple(Opt(*r) for r in rows)


# ---------------------------------------------------------------- the nodule: scored features (ACR17 Fig. 1)
COMPOSITION = TField("composition", "Sastav", "radio", _o(
    ("pure_cyst", "Čista (anehogena) cista", 0),
    ("almost_cystic", "Skoro potpuno cističan", 0),
    ("spongiform_entire", "Spongiforman – ceo čvor", 0),
    ("spongiform_mostly", "Spongiforman – pretežno (> 50 %)", 0),
    ("mixed_solid", "Mešovit, pretežno solidan", 1),
    ("mixed_cystic", "Mešovit, pretežno cističan", 1),
    ("solid", "Solidan ili skoro potpuno solidan", 2),
    ("undetermined", "Ne može se odrediti (kalcifikacija)", 2)),
    "Spongiforman: sitni cistični prostori u > 50 % čvora (ACR) ili u celom čvoru (EU-TIRADS 2). Kod nepravilne ivice "
    "ili tačkastih fokusa preispitati izbor spongiformnog sastava (ACR).")
ECHOGENICITY = TField("echogenicity", "Ehogenost (najtamniji deo solidne komponente)", "radio", _o(
    ("anechoic", "Anehogen", 0),
    ("hyperechoic", "Hiperehogen", 1),
    ("isoechoic", "Izoehogen", 1),
    ("mild_hypo", "Blago hipoehogen", 2),
    ("marked_hypo", "Izrazito hipoehogen (tamniji od pretiroidnih mišića)", 3),
    ("undetermined", "Ne može se odrediti", 1)),
    "U odnosu na okolni parenhim; izrazito hipoehogen = tamniji od pretiroidnih mišića. Kod hipoehogenog "
    "parenhima (npr. Hašimoto) u odnosu na submandibularnu pljuvačnu žlezdu (EU-TIRADS).")
SHAPE = TField("shape", "Oblik", "radio", _o(
    ("oval", "Ovalan, širi nego viši", 0),
    ("round", "Okrugao", 0),
    ("taller", "Viši nego širi", 3),
    ("taller_long", "Viši nego duži", 0),
    ("irregular", "Nepravilan", 0)),
    "Viši nego širi: AP promer veći od transverzalnog, na poprečnom preseku (ACR 3 boda, EU visok rizik). "
    "Viši nego duži: AP promer veći od longitudinalnog, na uzdužnom preseku – samo EU-TIRADS (visok rizik), "
    "ACR TI-RADS ga ne boduje.")
MARGIN = TField("margin", "Ivica", "radio", _o(
    ("smooth", "Glatka", 0),
    ("ill_defined", "Nejasna (loše ograničena)", 0),
    ("lobulated", "Režnjevita (mikrolobulirana)", 2),
    ("irregular", "Nepravilna (spikulisana, uglasta)", 2),
    ("undetermined", "Ne može se odrediti", 0),
    # before v0.123.0 ETE was a margin option; now it has its own field (ETE below), the old value reads as before
    ("ete", "Ekstratireoidno širenje", 3, True)),
    "Nejasna ivica ne menja kategoriju; režnjevita i nepravilna su obeležja visokog rizika. Prekinute rubne "
    "kalcifikacije s protruzijom mekog tkiva = režnjevita ivica (ACR). Ako postoji više tipova ivice, izabrati "
    "najsumnjiviji (ACR).")
FOCI = TField("foci", "Ehogeni fokusi (sve što postoji)", "check", _o(
    ("none", "Bez", 0),
    ("comet", "Veliki artefakti repa komete", 0),
    ("macro", "Makrokalcifikacije", 1),
    ("rim", "Periferne (rubne) kalcifikacije", 2),
    ("punctate", "Tačkasti ehogeni fokusi (mikrokalcifikacije)", 3)),
    "Veliki rep komete (> 1 mm, u cističnom delu) govori za benignu promenu; rep komete u solidnom tkivu nije znak "
    "benignosti. Zrnasta (speckle) struktura tkiva nisu tačkasti fokusi (ACR).")
SCORED = (COMPOSITION, ECHOGENICITY, SHAPE, MARGIN, FOCI)

# ---------------------------------------------------------------- the nodule: place, size and what is not scored
LOBES = _o(("right", "Desni režanj"), ("left", "Levi režanj"), ("isthmus", "Istmus"))
THIRDS = _o(("upper", "Gornja trećina"), ("middle", "Srednja trećina"), ("lower", "Donja trećina"))
CHANGE = _o(("new", "Novo"), ("larger", "Povećan"), ("stable", "Stabilan"), ("smaller", "Smanjen"),
            ("not_compared", "Nije poređeno"))
# v0.124.0 (Bojan, 7 Dec 2026): a nodule may take more than one third, more than one lobe (up to the whole gland) and
# any combination of positions – lobe and third are check fields now; a report saved before keeps a single id (a
# string), read everywhere through lobes_of() / thirds_of() and printed as before
NODULE_PLACE = (
    TField("lobe", "Režanj (jedan ili više)", "check", LOBES),
    TField("third", "Trećina režnja (jedna ili više)", "check", THIRDS,
           "Sve tri trećine = ceo režanj. Važi za označene režnjeve (ne za istmus)."),
    TField("position", "Položaj (po potrebi, jedan ili više)", "check", _o(
        ("anterior", "Prednji"), ("posterior", "Zadnji"), ("lateral", "Lateralni"), ("medial", "Medijalni"))),
    TField("size_mm", "Veličina: transverzalni × AP × longitudinalni", "mm3", hint="Sa halom, ako postoji (ACR)."),
)
ETE_OPTS = _o(("no", "Ne"), ("suspected", "Sumnja – izbočenje, prekid ili naleganje na kapsulu"),
              ("obvious", "Očigledna invazija okolnih struktura"))
ETE = TField("ete", "Ekstratireoidno širenje", "radio", ETE_OPTS,
             "Opisati ga u nalazu (EU-TIRADS); punkcija bez obzira na kategoriju. ACR TI-RADS: ivica 3 boda samo kod "
             "očigledne invazije; izbočenje bez invazije boduje se kao režnjevita ivica.")
NODULE_OTHER = (
    ETE,
    TField("hr_uncertain", "Obeležje visokog rizika nije sigurno", "check",
           _o(("yes", "Da – u nedoumici kategorija EU-TIRADS 4 (ETA 2023)"))),
    TField("echotexture", "Ehostruktura", "radio", _o(("homogeneous", "Homogena"), ("heterogeneous", "Heterogena"))),
    TField("halo", "Halo", "radio", _o(("none", "Bez haloa"), ("thin", "Tanak halo"), ("thick", "Debeo halo"),
                                       ("incomplete", "Nepotpun halo"))),
    TField("vascularity", "Vaskularizacija", "radio", _o(
        ("type1", "Tip I – bez protoka"), ("type2", "Tip II – perinodularni i/ili slab intranodularni"),
        ("type3", "Tip III – izražen intranodularni"), ("not_done", "Doppler nije rađen"))),
    TField("elasticity", "Elastografija", "radio", _o(("soft", "Meko"), ("intermediate", "Srednje"), ("hard", "Tvrdo"),
                                                      ("not_done", "Nije rađena")),
           "Nepouzdana kod čvora > 30 mm, s makrokalcifikacijama, cističnog, dubokog ili u istmusu i kod spojenih "
           "čvorova (EU-TIRADS)."),
    TField("scintigraphy", "Scintigrafija", "radio", _o(("hot", "Topao (vruć) čvor"), ("cold", "Hladan čvor"),
                                                        ("indeterminate", "Neodređeno"), ("not_done", "Nije rađena"))),
    # v0.146.0 (a colleague's report via Bojan, 11 Dec 2026; ACR TI-RADS FAQ-111): PET avidity belongs to one nodule
    TField("pet", "Nakupljanje FDG na PET-CT", "check", _o(("yes", "Da – ovaj čvor odgovara PET nalazu")),
           "ATA 2015 i ACR TI-RADS: čvor od 10 mm ili veći koji nakuplja FDG punktira se bez obzira na kategoriju (kod "
           "očekivanog normalnog trajanja života). Označite samo čvor(ove) koji odgovaraju nakupljanju na PET-CT."),
    TField("trachea", "Naleže na traheju ili traheoezofagealni žleb", "radio", _o(("no", "Ne"), ("yes", "Da"))),
    TField("measurable", "Može se ponovljivo meriti na kontrolama", "radio", _o(("yes", "Da"), ("no", "Ne")),
           "ACR TI-RADS: navesti kod čvora TR5 od 5–9 mm."),
    TField("change", "Promena u odnosu na prethodni", "radio", CHANGE),
    TField("prev_size_mm", "Prethodna veličina", "mm3"),
    TField("prev_date", "Datum prethodnog pregleda", "text"),
    TField("prev_eu", "Prethodna kategorija EU-TIRADS", "num"),
    TField("prev_acr", "Prethodni nivo ACR TI-RADS (TR)", "num",
           "ACR TI-RADS: ako je nivo sada viši, sledeći ultrazvuk za godinu dana."),
    # v0.127.0 (third reading N3, coordinator 9 Dec 2026): filled by hand from the old hospital system, copied to the
    # next examination; Betezda IV-VI with growth of 3 mm or more -> surgery (ATA 2025 Rec 14, ESMO 2019)
    TField("prior_bethesda", "Ranija citologija, Betezda (iz ranije dokumentacije)", "radio", _o(
        ("none", "Nije rađena"), ("i", "I (nedijagnostički)"), ("ii", "II (benigno)"), ("iii", "III (AUS)"),
        ("iv", "IV (folikularna neoplazma)"), ("v", "V (suspektno na malignitet)"), ("vi", "VI (maligno)")),
           "Po potrebi, iz starog informacionog sistema; prenosi se na sledeći pregled."),
    # v0.127.0 (N2): either tick takes away the active-surveillance option after Betezda V/VI (ATA 2025, ESMO 2019)
    TField("surv_limits", "Položaj i žarišta (za aktivno praćenje)", "check", _o(
        ("trachea_nerve", "Uz traheju ili povratni nerv"), ("multifocal", "Više žarišta"))),
)
NODULE_FIELDS = NODULE_PLACE + SCORED + NODULE_OTHER

# ---------------------------------------------------------------- cervical lymph nodes (ETA13, ETA23, ACR17)
LEVELS = _o(("I", "Nivo I (submentalni / submandibularni)"), ("II", "Nivo II (gornji jugularni)"),
            ("III", "Nivo III (srednji jugularni)"), ("IV", "Nivo IV (donji jugularni)"),
            ("V", "Nivo V (zadnji trougao)"), ("VI", "Nivo VI (centralni prostor)"))
NODE_FEATURES = TField("node_features", "Izgled limfnog čvora", "check", _o(
    ("hilum", "Očuvan masni hilus"), ("no_hilum", "Odsutan hilus"), ("round", "Okrugao oblik (D/K < 2)"),
    ("micro", "Mikrokalcifikacije"), ("cystic", "Delimično cističan izgled"),
    ("peripheral", "Periferna ili difuzno pojačana vaskularizacija"),
    ("thyroid_like", "Hiperehogeno tkivo nalik tiroidnom"), ("central", "Pojačana centralna vaskularizacija")))
NODE_CLASSES = {"normal": "Normalan", "indeterminate": "Neodređen", "suspicious": "Suspektan"}
NODE_FIELDS = (
    TField("level", "Nivo", "radio", LEVELS),
    TField("side", "Strana", "radio", _o(("right", "Desno"), ("left", "Levo"), ("central", "Centralno"))),
    TField("size_mm", "Veličina (tri promera)", "mm3"),
    NODE_FEATURES,
    TField("node_class", "Procena limfnog čvora", "radio",
           tuple(Opt(k, v) for k, v in NODE_CLASSES.items())),
)

# ---------------------------------------------------------------- the whole examination
INDICATION = (
    TField("age_years", "Starost pacijenta (navršene godine)", "num",
           hint="Mlađi od 18 godina: pravila za decu (ETA 2022), bez graničnih veličina za odrasle."),
    TField("indication", "Indikacija", "combo", _o(
        ("palpable", "Palpabilan čvor"), ("incidental", "Slučajno otkriven čvor (drugi pregled)"),
        ("follow_up", "Kontrola poznatog čvora"), ("goitre", "Uvećana štitasta žlezda / struma"),
        ("function", "Poremećaj funkcije štitaste žlezde"), ("treatment", "Pre ili posle lečenja"),
        ("pet", "Fokalno nakupljanje na PET-CT (slučajni nalaz)"),
        ("other", "Drugo (navesti)"))),
    TField("history", "Anamneza", "check", _o(
        ("family", "Karcinom štitaste žlezde u porodici"), ("irradiation", "Zračenje vrata u detinjstvu"),
        ("surgery", "Ranija operacija štitaste žlezde ili vrata"), ("prior_fna", "Raniji nalaz punkcije"),
        ("syndrome", "Sindrom predispozicije (npr. PTEN, DICER1, FAP, Karni kompleks)"))),
    # v0.127.0 (third reading N1, ATA 2026 pregnancy guideline; coordinator 9 Dec 2026: always shown, optional, the
    # trimester only with „Trudnoća”; printed as one line only when ticked)
    TField("pregnancy", "Trudnoća i dojenje (po potrebi)", "check", _o(
        ("pregnant", "Trudnoća"), ("breastfeeding", "Dojenje"))),
    TField("trimester", "Trimestar trudnoće", "radio", _o(("1", "I"), ("2", "II"), ("3", "III"))),
    TField("clinical", "Klinički podaci", "text"),
)
COMPARISON = (
    TField("cmp", "Poređenje s prethodnim pregledom", "radio", _o(
        ("none", "Nema prethodnih pregleda"), ("compared", "Upoređeno s prethodnim"),
        ("unavailable", "Prethodni nalazi traženi, nisu dostupni"))),
    TField("cmp_date", "Datum i mesto prethodnog pregleda", "text"),
)
TECHNIQUE = (
    TField("device", "Aparat i sonda", "text"),
    TField("limits", "Otežavajuće okolnosti pregleda", "text"),
)
GLAND = (
    TField("lobe_r_mm", "Desni režanj: transverzalni × AP × longitudinalni", "mm3"),
    TField("lobe_l_mm", "Levi režanj: transverzalni × AP × longitudinalni", "mm3"),
    TField("isthmus_mm", "Istmus (AP debljina)", "mm"),
    TField("gland_echo", "Ehogenost parenhima", "radio", _o(("normal", "Normalna"), ("hypo", "Snižena"),
                                                           ("heterogeneous", "Heterogena"))),
    TField("gland_vasc", "Vaskularizacija parenhima", "radio", _o(
        ("normal", "Normalna"), ("increased", "Pojačana"), ("decreased", "Snižena"), ("not_done", "Nije rađeno"))),
    TField("retrosternal", "Retrosternalno širenje", "radio", _o(("no", "Ne"), ("yes", "Da"))),
    TField("trachea_dev", "Devijacija traheje", "radio", _o(("no", "Ne"), ("yes", "Da"))),
    TField("thyroglossal", "Tireoglosalni kanal", "radio", _o(("normal", "Bez promena"),
                                                              ("changed", "Promena (opisati u komentaru)"),
                                                              ("not_seen", "Nije pregledan"))),
)
CONCLUSION = (
    TField("conclusion", "Zaključak", "text"),
)
SECTIONS = (("indication", "1. Indikacija", INDICATION), ("comparison", "2. Poređenje", COMPARISON),
            ("technique", "3. Tehnika", TECHNIQUE), ("gland", "4. Štitasta žlezda", GLAND),
            ("conclusion", "7. Zaključak", CONCLUSION))

ALL_FIELDS = {f.key: f for _k, _t, fs in SECTIONS for f in fs}
NODULE_BY_KEY = {f.key: f for f in NODULE_FIELDS}
NODE_BY_KEY = {f.key: f for f in NODE_FIELDS}


def label_of(field: TField, value) -> str:
    """The label of an option id ('' for nothing); a check field gives its labels joined with ', '."""
    by = {o.id: o.label for o in field.options}
    if isinstance(value, (list, tuple)):
        return ", ".join(by.get(v, str(v)) for v in value if v)
    return by.get(value, "" if value in (None, "") else str(value))


def id_of(field: TField, label: str) -> str | None:
    return next((o.id for o in field.options if o.label == label), None)


# ------------------------------------------------------------------------------------------------ categories
EU_LABELS = {1: "Normalan nalaz (bez čvorova)", 2: "Benigan", 3: "Nizak rizik", 4: "Srednji rizik",
             5: "Visok rizik"}
ACR_LABELS = {1: "Benigan", 2: "Nije suspektan", 3: "Blago suspektan", 4: "Umereno suspektan",
              5: "Visoko suspektan"}
GAP_TEXT = "1 bod – ACR TI-RADS ne navodi nivo: izaberite TR1 ili TR2"
# colour groups of the badges and markers (theme tokens mk_*, the same groups as BI-RADS)
_GROUP = {1: "benign", 2: "benign", 3: "probably", 4: "suspicious", 5: "malignant"}


def eu_text(cat: int | None) -> str:
    return f"EU-TIRADS {cat} – {EU_LABELS[cat]}" if cat in EU_LABELS else ""


def acr_text(level: int | None) -> str:
    return f"TR{level} – {ACR_LABELS[level]}" if level in ACR_LABELS else ""


def group(cat: int | None) -> str:
    """The colour group of an EU category or a TR level: benign, probably, suspicious, malignant, none."""
    return _GROUP.get(cat, "none")


# ------------------------------------------------------------------------------------------------ rules version
# v0.123.0 (Bojan, 7 Dec 2026: "implement all from acr and EU tirads") changed three calculations from the same ticks:
# an entirely calcified nodule is EU-TIRADS 3, punctate foci in a mostly spongiform nodule are not microcalcifications,
# a lymph node with a hilum but round is left to the doctor. A report signed before (no "rules" in its data) keeps the
# old calculation: NmStore._row marks its nodules and lymph nodes with "_rules": 1, so nothing signed ever changes.
# v0.125.0 (the recheck against the newest ETA, ATA and ACR guidelines, coordinator's decisions 7 Dec 2026): rules 3 –
# ACR scores the margin 3 only for OBVIOUS extrathyroidal extension (ACR Alternative Chart "Definite extra-thyroidal
# extension", User's Guide Fig. 11: a bulge is a lobulated margin), and a 5–10 mm EU-TIRADS 5 nodule next to the
# trachea gets the „consider FNA” line (ETA 2023 Fig. 2A note 4). A report signed under rules 2 is marked "_rules": 2.
# v0.126.0 (the second check against the guidelines, tirads-druga-provera.md D1-D12, coordinator 9 Dec 2026): rules 4 –
# growth compares the unrounded volumes (D1), proven growth changes the EU-TIRADS line (D2), a hot nodule that looks
# highly suspicious may be punctured (D3), marked hypoechogenicity is high risk only in a solid nodule (D8), the PET
# line names the ACR condition (D9), the target nodule of the lymph node line (D6) and the calcitonin washout (D10).
# A report signed under rules 3 is marked "_rules": 3 and keeps all of it as signed.
# v0.127.0 (the third reading, tirads-treca-provera.md N1-N5, coordinator 9 Dec 2026): rules 5 – an earlier Betezda IV-VI
# result entered by hand and growth of 3 mm or more give the surgery line (N3), and in pregnancy the FNA lines add that
# the timing is agreed with the patient (N1). A report signed under rules 4 is marked "_rules": 4.
# v0.146.0 (a colleague's report, 11 Dec 2026, ACR TI-RADS FAQ-111 "How do you handle PET positive thyroid
# nodules?"): rules 6 – the PET line goes only to a nodule ticked „Nakupljanje FDG na PET-CT” (field pet), no longer to
# every nodule over 10 mm of an examination with the indication „PET-CT”; with that indication at least one nodule must
# be ticked before signing. A report signed under rules 5 is marked "_rules": 5 and keeps the exam-level PET line.
# Recheck by test cases (Bojan 11 Dec 2026, /mnt/project-files/provera-pravila/tireoidea.md): rules 7 – a
# hot nodule that does not look highly suspicious is never the nodule the lymph node line sends to FNA (T1), a nodule
# with an earlier cytology result is left out of the ACR count of two FNAs and four follow-ups (T2), an earlier Betezda
# result entered by hand decides the line of that nodule instead of the size lines (T3), and growth exactly at the
# 20 % / 2 mm / 50 % limits counts as growth (T4, rounding of decimals). A report signed under rules 6 is marked
# "_rules": 6.
# Bojan's answers on the cards of that recheck (12 Dec 2026): rules 8 – a hot nodule gets the „no FNA” line also on the
# ACR TI-RADS side unless it looks highly suspicious (Q2: ATA 2015 Rec 2, ETA 2023); the PET line from 10 mm (Q3: ATA 2015
# Rec 5A "≥1 cm", stricter than ACR FAQ-111 ">1cm"); with a suspicious lymph node only the EU-TIRADS side of the most
# suspicious nodule points to the lymph node line, the ACR side keeps its own size line (Q4: ACR17 "FNA of suspicious
# nodes, in addition to up to two nodules that warrant biopsy on the basis of the ACR TI-RADS"). A report signed under
# rules 7 is marked "_rules": 7.
# The three sources Bojan uploaded on 13 Dec 2026 (ATA 2015 paediatric, ATA 2026 pregnancy, Bethesda 2023; report
# /mnt/project-files/provera-pravila/tireoidea.md): rules 9 – an earlier Betezda V or VI entered by hand adds Bethesda
# 2023 Table 1.2 footnote i (a metastasis to the thyroid: surgery may not be indicated) to its printed line. A report
# signed under rules 8 is marked "_rules": 8.
RULES = 9


def _rules(v: dict | None) -> int:
    return int((v or {}).get("_rules") or RULES)


def _new_rules(v: dict | None) -> bool:
    return _rules(v) >= 2


def _rules3(v: dict | None) -> bool:
    return _rules(v) >= 3


def _rules4(v: dict | None) -> bool:
    return _rules(v) >= 4


def _rules5(v: dict | None) -> bool:
    return _rules(v) >= 5


def _rules6(v: dict | None) -> bool:
    return _rules(v) >= 6


def report_rules6(report: dict) -> bool:
    r = report or {}
    return r.get("status") != "final" or int(r.get("rules") or 1) >= 6


def _rules7(v: dict | None) -> bool:
    return _rules(v) >= 7


def _rules8(v: dict | None) -> bool:
    return _rules(v) >= 8


def _rules9(v: dict | None) -> bool:
    return _rules(v) >= 9


def report_rules8(report: dict) -> bool:
    r = report or {}
    return r.get("status") != "final" or int(r.get("rules") or 1) >= 8


def report_rules7(report: dict) -> bool:
    r = report or {}
    return r.get("status") != "final" or int(r.get("rules") or 1) >= 7


def report_rules5(report: dict) -> bool:
    r = report or {}
    return r.get("status") != "final" or int(r.get("rules") or 1) >= 5


def report_rules4(report: dict) -> bool:
    """The report-level rules (the lymph node line, D6 and D10): a draft always uses the newest rules, a signed report
    those it was signed under (its "rules"; none = before v0.123.0)."""
    r = report or {}
    return r.get("status") != "final" or int(r.get("rules") or 1) >= 4


# ------------------------------------------------------------------------------------------------ small helpers
def _filled(v) -> bool:
    if isinstance(v, (list, tuple)):
        return any(str(x).strip() for x in v)
    return v is not None and str(v).strip() != ""


def dims(v) -> list[float | None]:
    """[transverse, AP, longitudinal] in mm from a mm3 value (missing ones None)."""
    out = [number(x) for x in list(v or [])[:3]]
    return out + [None] * (3 - len(out))


def max_mm(v) -> float | None:
    d = [x for x in dims(v) if x is not None]
    return max(d) if d else None


def volume_mm3(v) -> float | None:
    """THE volume formula of the program: ellipsoid π/6 · a · b · c (≈ 0,524 · a · b · c) in mm³, unrounded; None
    unless all three diameters are given. volume_ml, the growth rule and every volume shown use it."""
    a, b, c = dims(v)
    if None in (a, b, c):
        return None
    return math.pi / 6 * a * b * c


def volume_ml(v) -> float | None:
    """volume_mm3 in ml, one decimal (the lobes and the growth rule, as before v0.124.0)."""
    mm3 = volume_mm3(v)
    return None if mm3 is None else round(mm3 / 1000, 1)


def _thousands(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def volume_text(v) -> str:
    """„1,13 ml (1 131 mm³)” (Bojan, 7 Dec 2026: ml and mm³), '' without three diameters."""
    mm3 = volume_mm3(v)
    if mm3 is None:
        return ""
    return f"{mm3 / 1000:.2f}".replace(".", ",") + f" ml ({_thousands(round(mm3))} mm³)"


def volume_change(prev, now) -> int | None:
    """The change of the volume against the previous examination in whole percent (+60, -12), None without both."""
    a, b = volume_mm3(prev), volume_mm3(now)
    if not a or b is None:
        return None
    return round((b - a) / a * 100)


def change_text(pct: int | None) -> str:
    return "" if pct is None else f"promena zapremine {'+' if pct > 0 else ''}{pct} %"


def _num(x: float) -> str:
    return (f"{x:.1f}".rstrip("0").rstrip(".")).replace(".", ",")


def size_text(v) -> str:
    d = [x for x in dims(v) if x is not None]
    return " × ".join(_num(x) for x in d) + " mm" if d else ""


def taller_suggestion(size) -> tuple[bool, float] | None:
    """(taller than wide, AP/T ratio) from the measurements, or None without both; the doctor confirms the shape."""
    t, ap, _l = dims(size)
    if not t or ap is None:
        return None
    ratio = round(ap / t, 2)
    return ratio > 1, ratio


def longer_suggestion(size) -> tuple[bool, float] | None:
    """(taller than long, AP/L ratio) from the measurements, or None without both. EU17 lexicon: "Taller than long:
    the ratio of the anteroposterior-to-longitudinal diameter is >1" – a non-oval shape, high risk in EU-TIRADS only;
    ACR TI-RADS scores the shape on the transverse image alone (ACR17), so AP/L never adds ACR points."""
    _t, ap, ln = dims(size)
    if not ln or ap is None:
        return None
    ratio = round(ap / ln, 2)
    return ratio > 1, ratio


def shape_suggestion(values: dict) -> str | None:
    """The line under the shape row: what the measurements suggest and the doctor has not ticked yet (nothing is set
    by itself). AP/T > 1 suggests „Viši nego širi” (both systems); otherwise AP/L > 1 suggests „Viši nego duži”, which
    counts for EU-TIRADS only. T/L is used by neither system and is not suggested."""
    v = values or {}
    shape, size = v.get("shape"), v.get("size_mm")
    tw, tl = taller_suggestion(size), longer_suggestion(size)
    if tw and tw[0] and shape != "taller":
        return f"Prema merama: viši nego širi (AP/T = {_num(tw[1])}) – potvrdite oblik."
    if tl and tl[0] and shape not in ("taller", "taller_long"):
        return (f"Prema merama: viši nego duži (AP/L = {_num(tl[1])}) – obeležje visokog rizika samo za EU-TIRADS; "
                "potvrdite oblik „Viši nego duži”. ACR TI-RADS ga ne boduje.")
    return None


_EPS = 1e-9


def growth(prev, now, exact: bool = True, edge: bool = False) -> bool | None:
    """ACR17 / ETA23: ≥ 20 % in at least two diameters with at least 2 mm more, or the volume ≥ 50 % larger.
    None when there is not enough to compare. v0.126.0 (D1): the volumes are compared unrounded (volume_mm3); before,
    in ml rounded to 0,1 ml, which decided small nodules wrongly (5 × 5 × 5 -> 6 × 6 × 6 mm, +73 %, was no growth).
    exact=False is the old comparison, for reports signed under rules 1-3. edge=True (rules 7, T4): a change exactly at a
    limit counts (11 -> 13,2 mm is +20 %, 10 × 10 × 10 -> 10 × 10 × 15 mm is +50 %; decimals in the computer made such
    a change a hair short of the limit before)."""
    p, n = dims(prev), dims(now)
    pairs = [(a, b) for a, b in zip(p, n) if a is not None and b is not None]
    if len(pairs) < 2:
        return None
    e = _EPS if edge else 0.0
    grown = sum(1 for a, b in pairs if b - a >= 2 - e and (a == 0 or b - a >= 0.2 * a - e))
    if grown >= 2:
        return True
    vp, vn = (volume_mm3(prev), volume_mm3(now)) if exact else (volume_ml(prev), volume_ml(now))
    return bool(vp and vn is not None and vn >= vp * 1.5 - (e * vp))


def growth3(prev, now) -> bool:
    """ATA 2025 Rec 14 "growth of the primary tumor by ≥3 mm"; ESMO 2019 "significant tumour growth (≥3 mm)": any
    diameter at least 3 mm larger than at the previous examination."""
    return any(a is not None and b is not None and b - a >= 3 for a, b in zip(dims(prev), dims(now)))


KNOWN_NEOPLASM = ("iv", "v", "vi")
ROMAN = {"i": "I", "ii": "II", "iii": "III", "iv": "IV", "v": "V", "vi": "VI"}


def known_neoplasm(values: dict) -> bool:
    """An earlier Betezda IV, V or VI result entered by hand (rules 5)."""
    v = values or {}
    return _rules5(v) and v.get("prior_bethesda") in KNOWN_NEOPLASM


# ------------------------------------------------------------------------------------------------ ACR TI-RADS
def _points(field: TField, value) -> int | None:
    return next((o.acr for o in field.options if o.id == value), None)


def acr_points(values: dict) -> tuple[int | None, dict, list[str]]:
    """(total, points per group, the groups still missing). A spongiform nodule scores 0 and its other groups are
    not counted (ACR17: "Do not add further points for other categories"). Extrathyroidal extension (its own field
    since v0.123.0, before a margin option) gives the margin 3 points."""
    v = values or {}
    comp = v.get("composition")
    if comp in ("spongiform_entire", "spongiform_mostly"):
        return 0, {"composition": 0}, []
    parts: dict = {}
    gaps = []
    for f in (COMPOSITION, ECHOGENICITY, SHAPE, MARGIN):
        p = _points(f, v.get(f.key))
        if p is None:
            gaps.append(f.label)
        else:
            parts[f.key] = p
    ete_acr = ("obvious",) if _rules3(v) else ("suspected", "obvious")
    if "margin" in parts and v.get("ete") in ete_acr:
        parts["margin"] = 3                  # ACR17 picks one margin; extrathyroidal extension is the highest (3)
    foci = [x for x in (v.get("foci") or []) if x]
    if not foci:
        gaps.append(FOCI.label)
    else:
        parts["foci"] = sum(_points(FOCI, x) or 0 for x in dict.fromkeys(foci))
    if gaps:
        return None, parts, gaps
    return sum(parts.values()), parts, []


def acr_level(total: int | None) -> int | None:
    """0 -> TR1, 2 -> TR2, 3 -> TR3, 4-6 -> TR4, 7 or more -> TR5; 1 point has no level in ACR17 (None)."""
    if total is None or total == 1:
        return None
    if total == 0:
        return 1
    if total == 2:
        return 2
    if total == 3:
        return 3
    return 4 if total <= 6 else 5


def acr_sum_text(values: dict) -> str:
    """'ACR TI-RADS: 2 + 3 + 0 + 0 + 0 = 5 boda → TR4 – Umereno suspektan' (the live line of the card)."""
    total, parts, gaps = acr_points(values)
    if gaps:
        return "ACR TI-RADS: nedostaje " + ", ".join(g.lower() for g in gaps)
    if str((values or {}).get("composition") or "").startswith("spongiform"):
        sums = "spongiforman, ostale grupe se ne boduju: 0"
    else:
        sums = " + ".join(str(parts[k]) for k in ("composition", "echogenicity", "shape", "margin", "foci")) \
            + f" = {total}"
    level = acr_level(total)
    return f"ACR TI-RADS: {sums} {bodova(total)} → " + (acr_text(level) if level else GAP_TEXT)


def bodova(n: int | None) -> str:
    if n is None:
        return "bodova"
    if n % 10 == 1 and n % 100 != 11:
        return "bod"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "boda"
    return "bodova"


# ------------------------------------------------------------------------------------------------ EU-TIRADS
SOLID = ("solid", "mixed_solid", "undetermined")     # marked hypoechogenicity counted as high risk here (rules 1-3)
# v0.126.0 (D8): EU17 Table 2 "Marked hypoechogenicity (and solid)", "only specific if the nodule is solid"; the lexicon
# "Solid: … <10% of liquid", "Mixed predominantly solid: liquid >10 but <50%" – a mixed nodule is not solid (EU 4)
SOLID4 = ("solid", "undetermined")


def ete_of(values: dict) -> bool:
    """Extrathyroidal extension suspected or obvious: the ETE field, or the margin option of reports before v0.123.0."""
    v = values or {}
    return v.get("ete") in ("suspected", "obvious") or v.get("margin") == "ete"


def high_risk(values: dict) -> list[str]:
    """The EU-TIRADS high-risk features of the nodule (EU17 R5): non-oval shape, irregular margins,
    microcalcifications, marked hypoechogenicity of a solid nodule. Round counts as non-oval (coordinator,
    2 Dec 2026, literal R5 text); so does taller than long (EU17 lexicon: AP/L > 1; Bojan, 7 Dec 2026)."""
    v = values or {}
    out = []
    if v.get("shape") in ("taller", "taller_long", "irregular", "round"):
        out.append({"taller": "viši nego širi", "taller_long": "viši nego duži", "irregular": "nepravilan oblik",
                    "round": "okrugao (nije ovalan)"}[v["shape"]])
    if v.get("margin") in ("lobulated", "irregular"):
        out.append("režnjevita ivica" if v["margin"] == "lobulated" else "nepravilna ivica")
    # punctate foci in a spongiform nodule are the back walls of tiny cysts (ACR17: "not suspicious"; EU17: back-wall
    # enhancement of a microcystic area "suggestive of benignity") – also in a mostly spongiform one since v0.123.0
    not_micro = ("pure_cyst", "spongiform_entire") + (("spongiform_mostly",) if _new_rules(v) else ())
    if "punctate" in (v.get("foci") or []) and v.get("composition") not in not_micro:
        out.append("mikrokalcifikacije")
    if v.get("echogenicity") == "marked_hypo" and v.get("composition") in (SOLID4 if _rules4(v) else SOLID):
        out.append("izrazito hipoehogen")
    return out


def eu_category(values: dict) -> tuple[int | None, list[str]]:
    """(category 2-5 or None, the reasons). None when it cannot be calculated: the reason says what to fill."""
    v = values or {}
    hr = high_risk(v)
    uncertain = "yes" in (v.get("hr_uncertain") or [])
    if hr:
        if uncertain:
            return 4, hr + ["obeležje visokog rizika nije sigurno (ETA 2023)"]
        return 5, hr
    comp, echo = v.get("composition"), v.get("echogenicity")
    if comp in ("pure_cyst", "spongiform_entire"):
        return 2, ["čista cista" if comp == "pure_cyst" else "ceo čvor spongiforman"]
    if not _filled(comp) or not _filled(echo):
        return None, ["upišite sastav i ehogenost"]
    if echo == "mild_hypo":
        return 4, ["blago hipoehogen"]
    if echo == "marked_hypo":
        return 4, ["izrazito hipoehogen, ali nije solidan"]
    if echo in ("isoechoic", "hyperechoic"):
        return 3, ["izoehogen" if echo == "isoechoic" else "hiperehogen"]
    if comp == "undetermined" and echo == "undetermined" and "macro" in (v.get("foci") or []) and _new_rules(v):
        # EU17: "Isolated macrocalcification, occupying an entirely calcified nodule: low risk"
        return 3, ["potpuno kalcifikovan čvor (makrokalcifikacija)"]
    if echo == "anechoic":
        return 3, ["anehogen, ali nije čista cista"]
    return None, ["ehogenost se ne može odrediti: izaberite kategoriju"]


def eu_line(values: dict) -> str:
    cat, why = eu_category(values)
    return (f"{eu_text(cat)} ({', '.join(why)})" if cat else f"EU-TIRADS: {', '.join(why)}")


def eu4_modifiers(values: dict) -> tuple[list[str], list[str]]:
    """EU17, intermediate risk (not scored, the category stays): lower the risk "thin halo, a partially cystic
    composition, comet-tail artifacts, peripheral vascularity, and low stiffness"; raise it "a thick halo, predominantly
    central vascularity, and high stiffness" (the discontinuous rim has no option on the form). Vascularity: EU17
    type II (perinodular) read as peripheral, type III (marked intranodular) as central. Shown on screen only."""
    v = values or {}
    lower, higher = [], []
    if v.get("halo") == "thin":
        lower.append("tanak halo")
    if v.get("composition") in ("almost_cystic", "spongiform_mostly", "mixed_solid", "mixed_cystic"):
        lower.append("delimično cističan sastav")
    if "comet" in (v.get("foci") or []):
        lower.append("artefakti repa komete")
    if v.get("vascularity") == "type2":
        lower.append("periferna vaskularizacija (tip II)")
    if v.get("elasticity") == "soft":
        lower.append("meko na elastografiji")
    if v.get("halo") == "thick":
        higher.append("debeo halo")
    if v.get("vascularity") == "type3":
        higher.append("pretežno centralna vaskularizacija (tip III)")
    if v.get("elasticity") == "hard":
        higher.append("tvrdo na elastografiji")
    return lower, higher


def eu4_note(values: dict) -> str:
    """The on-screen line under an EU-TIRADS 4 nodule ('' without a modifier); never printed."""
    lower, higher = eu4_modifiers(values)
    parts = ([f"manji rizik – {', '.join(lower)}"] if lower else []) + \
        ([f"veći rizik – {', '.join(higher)}"] if higher else [])
    return f"Uz EU-TIRADS 4 (kategorija se ne menja; EU-TIRADS 2017): {'; '.join(parts)}." if parts else ""


# ------------------------------------------------------------------------------------------------ lymph nodes
def node_class(values: dict) -> tuple[str | None, list[str]]:
    """ETA13: suspicious with microcalcifications, cystic parts, peripheral or diffuse vascularity or thyroid-like
    tissue; indeterminate without a hilum and with a round shape, a short axis ≥ 8 mm (level II) or ≥ 5 mm (levels
    III, IV) or central vascularity; normal with the hilum and nothing suspicious. None: the doctor decides."""
    v = values or {}
    feats = set(v.get("node_features") or [])
    names = {o.id: o.label.lower() for o in NODE_FEATURES.options}
    susp = [names[k] for k in ("micro", "cystic", "peripheral", "thyroid_like") if k in feats]
    if susp:
        return "suspicious", susp
    d = [x for x in dims(v.get("size_mm")) if x is not None]
    short = min(d) if d else None
    rnd = "round" in feats or (len(d) >= 2 and short and max(d) / short < 2)
    if "no_hilum" in feats:
        why = []
        if rnd:
            why.append("okrugao oblik")
        limit = {"II": 8, "III": 5, "IV": 5}.get(v.get("level"))
        if short is not None and limit and short >= limit:
            why.append(f"kratka osa {_num(short)} mm")
        if "central" in feats:
            why.append("pojačana centralna vaskularizacija")
        if why:
            return "indeterminate", ["odsutan hilus"] + why
        return None, ["odsutan hilus bez drugih znakova: procenite"]
    if "hilum" in feats:
        # ETA13 normal: "Hilum preserved. / Ovoid shape and normal size." – round with a hilum: the doctor decides
        if rnd and _new_rules(v):
            return None, ["očuvan hilus, ali okrugao oblik: procenite"]
        return "normal", ["očuvan hilus"]
    return None, ["označite hilus i izgled"]


NODES_CLEAR = "Nivoi II–VI pregledani, bez suspektnih limfnih čvorova"
NODES_CLEAR_TEXT = "Limfni čvorovi vrata: nivoi II–VI obostrano bez suspektnih limfnih čvorova."


def node_final(node: dict) -> str | None:
    v = node.get("values") or {}
    return v.get("node_class") or node_class(v)[0]


def suspicious_nodes(report: dict) -> list[dict]:
    return [x for x in report.get("nodes") or [] if node_final(x) == "suspicious"]


# ------------------------------------------------------------------------------------------------ recommendations
FNA, FOLLOW, NONE, NOTE = "fna", "follow", "none", "note"
SURGERY = "surgery"                  # v0.127.0 (N3): the line for a known Betezda IV-VI nodule that grew ≥ 3 mm


def _mm(x: float) -> str:
    return f"{_num(x)} mm"


def recommend_eu(values: dict, cat: int | None, nodes_suspicious: bool = False) -> list[tuple[str, str]]:
    """EU17 + ETA23: [(kind, text)]. FNA above 20 / 15 / 10 mm (strictly greater) for 3 / 4 / 5. A suspicious
    lymph node is one recommendation for the whole report (node_recs), not a line under every nodule; here it only
    turns the active surveillance of a small EU-TIRADS 5 nodule into „consider FNA”."""
    v = values or {}
    size = max_mm(v.get("size_mm"))
    out: list[tuple[str, str]] = []
    if cat is None:
        return out
    new = _rules4(v)
    # the D2 growth lines are for a nodule not punctured so far: not with a known Betezda IV-VI (that one: SURGERY)
    grown = new and growth(v.get("prev_size_mm"), v.get("size_mm"), edge=_rules7(v)) is True and not known_neoplasm(v)
    if v.get("scintigraphy") == "hot":
        if new and (cat == 5 or ete_of(v)):
            # v0.126.0 (D3), ETA23: "Unless highly suspicious for malignancy, hyperfunctioning thyroid nodules should
            # not be biopsied"
            out.append((FNA, HOT_SUSPICIOUS))
        else:
            out.append((NONE, HOT_NONE))
    elif cat == 2:
        out.append((NONE, "Punkcija nije indikovana (osim terapijske, kod kompresivnih tegoba)."))
        if size is not None:
            out.append((FOLLOW, "Kontrolni ultrazvuk za 3–5 godina.") if size > 10
                       else (NONE, "Dalje praćenje nije potrebno."))
    elif size is None:
        out.append((NOTE, "Upišite veličinu čvora za preporuku."))
    else:
        limit = {3: 20, 4: 15, 5: 10}[cat]
        if size > limit:
            out.append((FNA, f"Indikovana punkcija (FNA): čvor je veći od {limit} mm."))
        elif cat == 3:
            out.append((FOLLOW, "Kontrolni ultrazvuk za 3–5 godina.") if size > 10
                       else (NONE, "Dalje praćenje nije potrebno."))
        elif cat == 4:
            out.append((FOLLOW, "Kontrolni ultrazvuk za godinu dana."))
        elif grown:
            # v0.126.0 (D2), EU17: "In case of proven growth or detection of a suspicious lymph node during
            # surveillance, FNA should be performed"; ETA23 Fig. 2A EU-5 5-10 mm: "FNA: significant growth …"
            out.append((FNA, GROWTH_FNA))
        else:
            # ETA23 Table 1 footnote e: "If no changes are observed after 2 years, one may consider decreasing the
            # intensity of follow-up."
            out.append((FOLLOW, "Aktivno praćenje (ultrazvuk na 6–12 meseci) ili punkcija, po dogovoru s pacijentom. "
                                "Ako posle 2 godine nema promena, kontrole mogu biti ređe."))
            if _rules3(v) and (nodes_suspicious or ete_of(v) or v.get("trachea") == "yes"):
                # ETA23 Fig. 2A note 4: "suspicious lymph nodes, risk of extra-thyroidal extension, or location in
                # worrisome areas (e.g. close to trachea, laryngeal nerve area)"
                out.append((FNA, "Punkciju razmotriti: suspektan limfni čvor, sumnja na ekstratireoidno širenje ili "
                                 "položaj uz traheju / u predelu povratnog laringealnog živca (ETA 2023)."))
            elif nodes_suspicious or ete_of(v):
                out.append((FNA, "Punkciju razmotriti: suspektan limfni čvor ili sumnja na ekstratireoidno širenje."))
    if v.get("scintigraphy") != "hot" and not any(k == FNA for k, _t in out) and ete_of(v):
        out.append((FNA, "Sumnja na ekstratireoidno širenje: punkcija bez obzira na kategoriju."))
    if grown and v.get("scintigraphy") != "hot" and out and not any(k in (FNA, NOTE) for k, _t in out):
        # v0.126.0 (D2), ETA23 Fig. 2A EU-TIRADS 2, 3 and 4: "FNA: significant growth or new US worrisome features";
        # the „no FNA / no follow-up” lines give way, a follow-up line stays as the alternative
        out = [x for x in out if x[0] != NONE] + [(FNA, GROWTH_CONSIDER)]
    return out


HOT_NONE = "Scintigrafski topao čvor: punkcija se ne radi."


def hot_acr(values: dict, eu_cat: int | None, recs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """rules 8 (Bojan 12 Dec 2026, card Q2): ACR TI-RADS does not mention scintigraphy; for a hot nodule its size lines
    give way to the same line as EU-TIRADS (ATA15 Rec 2: "if one is found that corresponds to the nodule in question,
    no cytologic evaluation is necessary"; ETA23: "Unless highly suspicious for malignancy, hyperfunctioning thyroid
    nodules should not be biopsied"). Highly suspicious = EU-TIRADS 5 or extrathyroidal extension, as on the EU side.
    Notes stay."""
    v = values or {}
    if not recs or v.get("scintigraphy") != "hot" or not _rules8(v):
        return recs
    line = (FNA, HOT_SUSPICIOUS) if (eu_cat == 5 or ete_of(v)) else (NONE, HOT_NONE)
    return [x for x in recs if x[0] == NOTE] + [line]


HOT_SUSPICIOUS = "Scintigrafski topao čvor visoko suspektnog izgleda: razmotriti punkciju (ETA 2023)."
GROWTH_FNA = ("Dokazan rast tokom praćenja čvora koji do sada nije punktiran: indikovana punkcija "
              "(EU-TIRADS 2017; ETA 2023).")
GROWTH_CONSIDER = "Značajan rast čvora koji do sada nije punktiran: razmotriti punkciju (ETA 2023)."
# coordinator 9 Dec 2026 (third reading): the growth lines are for a nodule without cytology so far (ETA 2023); a
# nodule with a known Betezda result is left out by the wording itself


ACR_FNA = {3: 25, 4: 15, 5: 10}
ACR_FOLLOW = {3: (15, "Kontrolni ultrazvuk posle 1, 3 i 5 godina."),
              4: (10, "Kontrolni ultrazvuk posle 1, 2, 3 i 5 godina."),
              5: (5, "Kontrolni ultrazvuk jednom godišnje, do 5 godina.")}


def acr_need(level: int | None, size: float | None) -> str | None:
    """'fna', 'follow', 'none' by ACR17 (≥ thresholds), None without a level or a size."""
    if level is None:
        return None
    if level in (1, 2):
        return NONE
    if size is None:
        return None
    if size >= ACR_FNA[level]:
        return FNA
    return FOLLOW if size >= ACR_FOLLOW[level][0] else NONE


def recommend_acr(values: dict, level: int | None, selection: str | None = None) -> list[tuple[str, str]]:
    """ACR17: [(kind, text)]. selection from acr_selection(): 'fna_extra' / 'follow_extra' when more than two
    nodules meet the FNA criteria or more than four the follow-up ones."""
    v = values or {}
    size = max_mm(v.get("size_mm"))
    need = acr_need(level, size)
    out: list[tuple[str, str]] = []
    if level is None:
        return out
    if need is None:
        out.append((NOTE, "Upišite veličinu čvora za preporuku."))
    elif need == NONE:
        out.append((NONE, "Punkcija nije potrebna." if level in (1, 2) else "Punkcija i praćenje nisu potrebni."))
    elif need == FNA:
        if selection == "fna_extra":
            out.append((NOTE, ("Ispunjava kriterijum za punkciju, ali ACR TI-RADS preporučuje punkciju najviše "
                               "dva čvora s najviše bodova.")))
        else:
            out.append((FNA, f"Indikovana punkcija (FNA): čvor ≥ {ACR_FNA[level]} mm."))
    else:
        if selection == "follow_extra":
            out.append((NOTE, ("Ispunjava kriterijum za praćenje, ali ACR TI-RADS preporučuje praćenje najviše "
                               "četiri čvora s najviše bodova.")))
        else:
            out.append((FOLLOW, ACR_FOLLOW[level][1]))
        if level == 5 and size is not None and size < 10:
            out.append((NOTE, "Čvor 5–9 mm: punkcija može biti opravdana (mikrokarcinom)."
                       + (" Čvor naleže na traheju ili traheoezofagealni žleb." if v.get("trachea") == "yes" else "")
                       + {"yes": " Čvor se može ponovljivo meriti na kontrolama.",
                          "no": " Čvor se ne može ponovljivo meriti na kontrolama."}.get(v.get("measurable"), "")))
    prev = _int(v.get("prev_acr"))
    if prev is not None and level > prev and need in (NONE, FOLLOW):
        # ACR17: "If a nodule's ACR TI-RADS level increases on follow-up, the next sonogram should be done in 1 year,
        # regardless of its initial level."
        out = [x for x in out if x[0] != NONE]
        out.append((FOLLOW, f"Nivo ACR TI-RADS je viši nego na prethodnom pregledu (TR{prev} → TR{level}): "
                            "sledeći ultrazvuk za godinu dana."))
    return out


def acr_selection(report: dict) -> dict:
    """{nodule n: 'fna' | 'fna_extra' | 'follow' | 'follow_extra'}: at most two nodules punctured and four followed,
    those with the most points (ACR17: size is not the first criterion; a tie goes to the larger nodule)."""
    rows = []
    for f in report.get("nodules") or []:
        v = f.get("values") or {}
        if _rules7(v) and v.get("prior_bethesda") in ROMAN:
            # rules 7 (T2), ACR TI-RADS FAQ: a biopsied nodule's management is "guided by the biopsy results"; it does
            # not take one of the two FNA or four follow-up places from the nodules not punctured so far
            continue
        if _rules8(v) and v.get("scintigraphy") == "hot" and not (eu_final(f) == 5 or ete_of(v)):
            continue                     # rules 8 (Q2): a hot nodule is not punctured or followed by size
        total, _p, _g = acr_points(v)
        level = acr_final(f)
        need = acr_need(level, max_mm(v.get("size_mm")))
        if need in (FNA, FOLLOW):
            rows.append((need, -(total or 0), -(max_mm(v.get("size_mm")) or 0), f.get("n")))
    out = {}
    for need, cap in ((FNA, 2), (FOLLOW, 4)):
        ranked = sorted(r for r in rows if r[0] == need)
        for i, r in enumerate(ranked):
            out[r[3]] = need if i < cap else f"{need}_extra"
    return out


# ------------------------------------------------------------------------------------------------ children
# Bojan, 2 Dec 2026: children are examined too ("check ETA and ATA pediatric guidelines"). Coordinator's design the
# same evening (ulazi.md 3.6): under 18 at the examination (ETA 2022 definition) the categories are calculated only as
# a description of the features, labelled as not validated in children; no adult size-threshold line is offered or
# pre-ticked; the doctor ticks the lines below. Sources: Lebbink et al., Eur Thyroid J 2022;11:e220146 (ETA22-PED);
# Francis et al., Thyroid 2015;25:716-759 (ATA15-PED); quotes in izvori-tirads.md, section C. Lines resting only on
# ATA15-PED (PAED_ATA_ONLY) were checked against the primary text on 7 Dec 2026 (izvori-tirads-2026.md, A.6: Rec 5e,
# "a minimum of 3 months", the diffuse infiltrative form "associated with microcalcifications").
CHILD_AGE = 18                 # Bojan, 5 Dec 2026: adult from the 18th birthday in Serbian law and medicine
CHILD_TAG = "opis karakteristika, sistem nije validiran kod dece"
PAED_NOTE = ("Pacijent je mlađi od 18 godina. Sistemi EU-TIRADS i ACR TI-RADS razvijeni su za odrasle i nisu "
             "validirani kod dece; granične veličine čvora za FNA koje važe za odrasle ne primenjuju se na isti način. "
             "Kategorija služi za sistematski opis ultrazvučnih karakteristika, a indikacija za FNA se postavlja na "
             "osnovu ultrazvučnih karakteristika i kliničkog konteksta, a ne samo veličine čvora. Preporučuje se "
             "zbrinjavanje u multidisciplinarnom timu sa iskustvom u lečenju dece.")
PAED_P8_ETA = ("prema ETA (2022): ponovljena FNA posle 6 meseci; ako je nalaz ponovo neodređen, dalji postupak "
               "dogovoriti na multidisciplinarnom konzilijumu (npr. molekularno snimanje ili dijagnostička hirurgija).")
PAED_P8_ATA = ("prema ATA (2015): kod većine čvorova prednost ima hirurgija (lobektomija sa istmusektomijom) u odnosu "
               "na ponovljenu FNA.")
PAED_P8_HEAD = "Neodređena citologija (Betezda III ili IV)"
# Bojan, 5 Dec 2026 16:30: "Change so that you can show recommendations one or both" – two lines to tick, nothing
# pre-ticked; ticked together they print as PAED_P8 (the heading once, the two rows under it, as in v0.93.1)
PAED_P8A = f"{PAED_P8_HEAD}, {PAED_P8_ETA}"
PAED_P8B = f"{PAED_P8_HEAD}, {PAED_P8_ATA}"
PAED_P8 = (f"{PAED_P8_HEAD} – preporuke smernica za decu se razlikuju:\n"
           f"– {PAED_P8_ETA}\n– {PAED_P8_ATA}")          # also the stored line of reports saved with v0.93.1
PAED_LINES = {
    "P1": "Čvor sa suspektnim ultrazvučnim karakteristikama: preporučuje se FNA pod kontrolom ultrazvuka; veličina "
          "čvora sama po sebi nije odlučujući kriterijum.",
    "P2": "Čvor bez suspektnih ultrazvučnih karakteristika: o FNA odlučiti individualno, uzimajući u obzir klinički "
          "kontekst (zračenje vrata u anamnezi, porodična anamneza karcinoma štitaste žlezde, sindrom predispozicije).",
    "P3": "Značajan rast čvora ili promena ultrazvučnih karakteristika tokom praćenja: indikovana je (ponovljena) FNA.",
    "P4": "Preporučuje se kompletan ultrazvučni pregled vrata (svi nivoi). Suspektni lateralni limfni čvor vrata: "
          "preporučuje se FNA limfnog čvora; može se razmotriti određivanje tireoglobulina u ispirku igle.",
    "P5": "Hiperfunkcionalni (autonomni) čvor kod deteta: preporučuje se razmatranje hirurškog lečenja umesto samog "
          "praćenja; izbor između operacije i radiojodne terapije donosi se zajednički sa pacijentom i roditeljima. "
          "Preoperativna FNA nije potrebna ako se čvor hirurški uklanja.",
    "P6": "Difuzno izmenjena žlezda sa mikrokalcifikacijama: razmotriti difuzno infiltrativni oblik papilarnog "
          "karcinoma i FNA.",
    "P7": "Benigna citologija: kontrolni ultrazvuk za 6–12 meseci, a zatim, ako je nalaz stabilan, na 12–24 meseca "
          "tokom najmanje 5 godina; ponoviti FNA ako se pojave suspektne karakteristike ili čvor nastavi da raste.",
    # Bojan, 5 Dec 2026: "For Betezda III/IV show both suggestions", then "one or both" – the two guidelines differ
    # (izvori-tirads.md, section C g); each line names its source and the doctor ticks one or both
    "P8a": PAED_P8A,
    "P8b": PAED_P8B,
    "P9": "Nedijagnostički uzorak (Betezda I): ponovljena FNA moguća je najranije posle 3 meseca.",
    # v0.126.0 (D11): ETA22-PED Fig. 1 "Suspicious Bethesda 5" -> hemithyroidectomy, "Malignant Bethesda 6" -> total
    # thyroidectomy; ATA15-PED Rec 11 "For the majority of children, TT is recommended"
    "P10": "Betezda V ili VI: hirurško lečenje u centru sa iskustvom u lečenju dece (kod Betezda V najčešće "
           "hemitireoidektomija, kod Betezda VI totalna tireoidektomija; ETA 2022, ATA 2015).",
    # ATA15-PED Rec 8: lobectomy "should be considered in all apparently benign solid thyroid nodules >4 cm"
    "P11": "Benigan solidan čvor veći od 40 mm: razmotriti lobektomiju (ATA 2015).",
}
PAED_ATA_ONLY = frozenset({"P6", "P8b", "P9", "P11"})      # and the last sentence of P5 and P8b


def age_of(report: dict) -> int | None:
    n = number((report.get("answers") or {}).get("age_years"))
    return int(n) if n is not None and n >= 0 and n == int(n) else None


def is_child(report: dict) -> bool:
    """Under 18 at the examination (ETA 2022). An unknown age is not a child, and missing() asks for it."""
    age = age_of(report)
    return age is not None and age < CHILD_AGE


# ------------------------------------------------------------------------------------------------ a report
def blank(patient: str = "", exam_date: str | None = None, doctor: str = "", systems: str = DEFAULT_SYSTEMS) -> dict:
    return {"id": None, "patient_id": patient, "exam_date": exam_date or date.today().isoformat(), "doctor": doctor,
            "status": "draft", "systems": systems, "answers": {}, "comments": {}, "nodules": [], "nodes": [],
            "no_nodules": False, "node_rec": [], "node_rec_auto": True, "nodes_clear": False, "lab": [], "report_text": None,
            "eu_max": None, "acr_max": None, "version": 0, "rules": RULES}


def new_nodule(n: int) -> dict:
    """final_eu / final_acr: the doctor's category (None = the calculated one); eu_reason / acr_reason: why it was
    changed; rec: the recommendation lines chosen for the report."""
    return {"n": n, "values": {}, "comments": {}, "final_eu": None, "final_acr": None, "eu_reason": "",
            "acr_reason": "", "rec": []}


def new_node(n: int) -> dict:
    return {"n": n, "values": {}, "comments": {}}


def renumber(items: list[dict]) -> list[dict]:
    for i, x in enumerate(items, 1):
        x["n"] = i
    return items


def nodules_from(previous: dict, exam_date: str | None = None) -> list[dict]:
    """„Preuzmi čvorove iz prethodnog pregleda”: the same numbers and places; the old size becomes the previous size
    (for growth) and the old final categories the previous categories; the features, categories and recommendation
    are described anew."""
    out = []
    for f in previous.get("nodules") or []:
        v = f.get("values") or {}
        nf = new_nodule(f.get("n") or len(out) + 1)
        nf["values"] = {k: v[k] for k in ("lobe", "third", "position", "prior_bethesda") if k in v}
        if _filled(v.get("size_mm")):
            nf["values"]["prev_size_mm"] = list(v["size_mm"])
            nf["values"]["prev_date"] = date_label(previous.get("exam_date"))
        # the previous final categories (ACR17: a level raised on follow-up -> the next scan in 1 year)
        for key, cat in (("prev_eu", eu_final(f)), ("prev_acr", acr_final(f))):
            if cat:
                nf["values"][key] = str(cat)
        out.append(nf)
    return renumber(out)


def uses(report: dict, system: str) -> bool:
    """Whether the report PRINTS this system (both are always calculated and shown on screen)."""
    return report.get("systems", DEFAULT_SYSTEMS) in ("both", system)


def eu_final(f: dict) -> int | None:
    return f.get("final_eu") or eu_category(f.get("values") or {})[0]


def acr_final(f: dict) -> int | None:
    return f.get("final_acr") or acr_level(acr_points(f.get("values") or {})[0])


def evaluate(report: dict) -> dict:
    """Everything the window shows per nodule: {n: {eu_calc, eu_why, eu, acr_total, acr_parts, acr_calc, acr,
    rec_eu, rec_acr, fna_differs, growth, taller, longer}} plus 'eu_max', 'acr_max'. Both systems are always calculated,
    whatever the report prints (uses()). Under 18 (is_child) the categories are still calculated, as a description
    of the features, but no adult recommendation is given; out['child'] says so."""
    out: dict = {}
    child = is_child(report)
    nodes_bad = bool(suspicious_nodes(report))
    sel = acr_selection(report)
    eu_max = acr_max = None
    for f in report.get("nodules") or []:
        v = f.get("values") or {}
        ec, why = eu_category(v)
        total, parts, _g = acr_points(v)
        ac = acr_level(total)
        e, a = eu_final(f), acr_final(f)
        out[f.get("n")] = {
            "eu_calc": ec, "eu_why": why, "eu": e, "acr_total": total, "acr_parts": parts, "acr_calc": ac, "acr": a,
            # a child: the adult size-threshold lines are not offered (the doctor ticks the PAED_LINES)
            "rec_eu": (rec_eu := [] if child else recommend_eu(v, e, nodes_bad)),
            "rec_acr": (rec_acr := [] if child else hot_acr(v, e, pet_acr(report, v,
                                                                          recommend_acr(v, a, sel.get(f.get("n")))))),
            "fna_differs": fna_differs(rec_eu, rec_acr),
            "growth": growth(v.get("prev_size_mm"), v.get("size_mm"), _rules4(v), _rules7(v)),
            "taller": taller_suggestion(v.get("size_mm")),
            "longer": longer_suggestion(v.get("size_mm"))}
        if e and (eu_max is None or e > eu_max):
            eu_max = e
        if a and (acr_max is None or a > acr_max):
            acr_max = a
    if report.get("no_nodules") and not report.get("nodules"):
        eu_max = 1
    out["eu_max"], out["acr_max"], out["child"] = eu_max, acr_max, child
    out["node_rec"] = node_recs(report)
    _node_target(report, out)
    _known_neoplasm_growth(report, out)
    _prior_cytology(report, out)
    _pregnancy_fna(report, out)
    return out


def surgery_line(values: dict) -> str:
    roman = ROMAN.get((values or {}).get("prior_bethesda"), "")
    return (f"Raniji citološki nalaz Betezda {roman} i rast čvora za 3 mm ili više: indikovano hirurško lečenje "
            "(ATA 2025; ESMO 2019).")


def _known_neoplasm_growth(report: dict, out: dict) -> None:
    """v0.127.0 (N3): a nodule with an earlier Betezda IV, V or VI result (entered by hand) that grew by 3 mm or more in
    any diameter: ATA 2025 Rec 14 "surgical resection is indicated if there is evidence of … growth of the primary
    tumor by ≥3 mm"; ESMO 2019 "significant tumour growth (≥3 mm)". The surgery line replaces the FNA and follow-up
    lines of both systems (notes stay)."""
    if out.get("child"):
        return
    for f in report.get("nodules") or []:
        v, ev = f.get("values") or {}, out.get(f.get("n"))
        if not ev or not known_neoplasm(v) or not growth3(v.get("prev_size_mm"), v.get("size_mm")):
            continue
        for key in ("rec_eu", "rec_acr"):
            if ev.get(key):
                ev[key] = [x for x in ev[key] if x[0] == NOTE] + [(SURGERY, surgery_line(v))]
        ev["fna_differs"] = fna_differs(ev.get("rec_eu") or [], ev.get("rec_acr") or [])


PRIOR = "Ranija citologija: "
PRIOR_BENIGN = ("Betezda II (benigan nalaz): ponovna punkcija nije potrebna, osim kod značajnog rasta ili novih "
                "suspektnih obeležja (ETA 2023).")
PRIOR_BENIGN_GROWTH = ("Betezda II i značajan rast čvora tokom praćenja: ponoviti punkciju (ETA 2023; ATA 2015).")


def _prior_cytology(report: dict, out: dict) -> None:
    """rules 7 (T3): an earlier Betezda result entered by hand („Ranija citologija, Betezda”) decides the lines of that
    nodule in both systems; the size lines give way (notes stay). ETA23 Table 1 manages by EU-TIRADS AND Betezda
    together ("Bethesda II … EU-TIRADS 3 (>20 mm) and 4 (>15 mm): re-evaluate the nodule in 3-5 years"; IV "offer
    surgery"; V-VI "recommend surgery"); ETA23 Fig. 2B "Repeat FNA if significant growth or new worrisome features";
    ATA15 Rec 23B "If a nodule … grows … repeat FNA … may be considered"; ACR TI-RADS FAQ: management of a biopsied
    nodule "guided by the biopsy results". The texts are those shown under a signed Betezda badge
    (thyroid_cytology.management_note). A nodule that already has the surgery line (IV-VI and growth ≥ 3 mm) keeps it."""
    if out.get("child"):
        return
    from sinoptik import thyroid_cytology as C   # here: thyroid_cytology imports this module
    for f in report.get("nodules") or []:
        v, ev = f.get("values") or {}, out.get(f.get("n"))
        cat = v.get("prior_bethesda")
        if not ev or not _rules7(v) or cat not in ROMAN:
            continue
        if any(k == SURGERY for key in ("rec_eu", "rec_acr") for k, _t in ev.get(key) or []):
            continue
        grown = growth(v.get("prev_size_mm"), v.get("size_mm"), True, True) is True
        if cat == "ii" and grown:
            line = (FNA, PRIOR_BENIGN_GROWTH)
        elif cat == "ii":
            text = C.management_note(report, f, {"category": "ii", "roman": "II"})
            line = ((FNA if eu_final(f) == 5 else FOLLOW), text) if text else (NONE, PRIOR_BENIGN)
        else:
            text = C.management_note(report, f, {"category": cat, "roman": ROMAN[cat]}, meta=_rules9(v))
            if pregnant(report) and C.without_molecular(text) != text:
                text = f"{C.without_molecular(text)} {C.PREG_MOLECULAR}"
            line = (FNA if cat in ("i", "iii") else SURGERY, text)
        line = (line[0], PRIOR + line[1])
        for key in ("rec_eu", "rec_acr"):
            if ev.get(key):
                ev[key] = [x for x in ev[key] if x[0] == NOTE] + [line]
        ev["fna_differs"] = fna_differs(ev.get("rec_eu") or [], ev.get("rec_acr") or [])


def pregnant(report: dict) -> bool:
    return "pregnant" in as_list(((report or {}).get("answers") or {}).get("pregnancy"))


def breastfeeding(report: dict) -> bool:
    return "breastfeeding" in as_list(((report or {}).get("answers") or {}).get("pregnancy"))


PREG_FNA = "U trudnoći vreme punkcije (tokom trudnoće ili posle porođaja) dogovoriti s pacijentkinjom (ATA 2026)."


def _pregnancy_fna(report: dict, out: dict) -> None:
    """v0.127.0 (N1e), ATA 2026: "If the patient is pregnant when a nodule is identified, FNA biopsy may be performed
    after shared decision-making"; "patient preference for the timing of FNA biopsy (i.e., during pregnancy or
    postpartum) … should be taken into account". Every FNA line adds the sentence; the scoring is unchanged ("the
    sonographic risk of malignancy … is not different between pregnant and nonpregnant individuals")."""
    if out.get("child") or not pregnant(report) or not report_rules5(report):
        return
    for f in report.get("nodules") or []:
        ev = out.get(f.get("n"))
        for key in ("rec_eu", "rec_acr"):
            if ev and ev.get(key):
                ev[key] = [(k, f"{t} {PREG_FNA}" if k == FNA else t) for k, t in ev[key]]


def pregnancy_text(answers: dict) -> str:
    """„Trudnoća, II trimestar; dojenje.” – the one printed line, '' when nothing is ticked."""
    a = answers or {}
    ticks = as_list(a.get("pregnancy"))
    parts = []
    if "pregnant" in ticks:
        tri = {"1": "I", "2": "II", "3": "III"}.get(str(a.get("trimester") or ""))
        parts.append("Trudnoća" + (f", {tri} trimestar" if tri else ""))
    if "breastfeeding" in ticks:
        parts.append("dojenje" if parts else "Dojenje")
    return "; ".join(parts) + "." if parts else ""


NODE_TARGET_EU = "Punkcija – videti preporuku za limfne čvorove (EU-TIRADS 2017; ETA 2023)."
NODE_TARGET_ACR = "Punkcija – videti preporuku za limfne čvorove."


def _node_target(report: dict, out: dict) -> None:
    """v0.126.0 (D6): the lymph node line of the report names the most suspicious nodule for FNA (EU17 R6 "FNA of the
    lymph node and FNA of the most suspicious thyroid nodule(s)"; ETA23 Table 3 fn b "FNA should be performed in
    nodules irrespectively of EU-TIRADS score if either pathological lymph nodes are present"), so that nodule's own
    follow-up / no-FNA lines give way to one line pointing there (the 3 Dec rule – one line, in the lymph node part –
    stays). Not for a hot nodule, a child, or once the doctor removed the lymph node line."""
    if out.get("child") or not report_rules4(report) or not node_rec_chosen(report):
        return
    f = target_nodule(report)
    if f is None or (f.get("values") or {}).get("scintigraphy") == "hot" or not suspicious_nodes(report):
        return
    ev = out.get(f.get("n"))
    if not ev:
        return
    pairs = [("rec_eu", NODE_TARGET_EU)]
    if not report_rules8(report):
        pairs.append(("rec_acr", NODE_TARGET_ACR))     # rules 8 (Q4): the ACR side keeps its own size line
    for key, line in pairs:
        recs = ev.get(key) or []
        if recs and not any(k == FNA for k, _t in recs) and any(k in (FOLLOW, NONE) for k, _t in recs):
            ev[key] = [x for x in recs if x[0] not in (FOLLOW, NONE)] + [(FNA, line)]
    ev["fna_differs"] = fna_differs(ev.get("rec_eu") or [], ev.get("rec_acr") or [])


PET_LINE_OLD = "PET-pozitivan čvor veći od 10 mm: punkcija bez obzira na kategoriju (ACR)."
# v0.126.0 (D9), ACR FAQ: "In a patient with normal life expectancy, a biopsy should be performed for nodules >1cm
# regardless of the ACR TI-RADS risk category"; ATA15 Rec 5A "FNA is recommended for those nodules ≥1 cm"
PET_LINE = ("PET-pozitivan čvor veći od 10 mm: kod pacijenta s očekivanim normalnim trajanjem života punkcija bez "
            "obzira na kategoriju (ACR; ATA 2015).")
# rules 8 (Bojan 12 Dec 2026, card Q3: "Yes, from 10 mm (ATA)")
PET_LINE_10 = ("PET-pozitivan čvor od 10 mm ili veći: kod pacijenta s očekivanim normalnim trajanjem života punkcija bez "
               "obzira na kategoriju (ATA 2015; ACR).")


def pet_avid(values: dict | None) -> bool:
    return "yes" in as_list((values or {}).get("pet"))


PET_MISSING = ("Indikacija PET-CT: kod čvora koji odgovara nakupljanju FDG označite „Nakupljanje FDG na PET-CT” "
               "(PET preporuka važi samo za taj čvor)")


def pet_unassigned(report: dict) -> bool:
    """Rules 6: the indication is „PET-CT”, there are nodules, and none is ticked as FDG-avid (also an old unsigned
    report written when the PET line went to every nodule): the doctor must say which nodule it is."""
    nodules = report.get("nodules") or []
    return (report_rules6(report) and (report.get("answers") or {}).get("indication") == "pet" and bool(nodules)
            and not any(pet_avid(f.get("values")) for f in nodules))


def pet_acr(report: dict, values: dict, recs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """v0.125.0 (RD6), ACR TI-RADS FAQ: "a biopsy should be performed for nodules >1cm regardless of the ACR TI-RADS
    risk category" for a PET-positive nodule – indication „Fokalno nakupljanje na PET-CT”. The line replaces the ACR
    follow-up / no-FNA lines (notes stay); an ACR FNA line already there stays as it is."""
    size = max_mm((values or {}).get("size_mm"))
    if _rules8(values):
        # rules 8 (Q3): from 10 mm, ATA15 Rec 5A "FNA is recommended for those nodules ≥1 cm"
        if not pet_avid(values) or size is None or size < 10:
            return recs
    elif _rules6(values):
        # rules 6: only the nodule ticked as FDG-avid; the others keep the ordinary ACR TI-RADS line
        if not pet_avid(values) or size is None or size <= 10:
            return recs
    elif (report.get("answers") or {}).get("indication") != "pet" or size is None or size <= 10:
        return recs
    if any(k == FNA for k, _t in recs):
        return recs
    line = PET_LINE_10 if _rules8(values) else PET_LINE if _rules4(values) else PET_LINE_OLD
    return [x for x in recs if x[0] == NOTE] + [(FNA, line)]


# ---------------------------------------------------------------- ATA 2015 (on screen only, never printed, no score)
ATA_HYPO = ("mild_hypo", "marked_hypo")
ATA_SOLID = ("solid", "mixed_solid")              # "solid hypoechoic nodule or solid hypoechoic component"


def ata_pattern(values: dict) -> str | None:
    """v0.125.0 (RD2): the ATA 2015 sonographic pattern (Haugen, Table 6) from the same ticks – 'high', 'intermediate',
    'low', 'very_low', 'benign' – or None where the ticks do not map cleanly (coordinator: no line rather than a guess):
    - benign: "Purely cystic nodules (no solid component)";
    - very low: "Spongiform or partially cystic nodules without any of the sonographic features described in low,
      intermediate, or high suspicion patterns" – here spongiform without a suspicious feature;
    - high: "Solid hypoechoic nodule or solid hypoechoic component of a partially cystic nodule with one or more of":
      irregular margins (infiltrative, microlobulated), microcalcifications, taller than wide, evidence of ETE;
    - intermediate: "Hypoechoic solid nodule with smooth margins without microcalcifications, ETE, or taller than wide";
    - low: "Isoechoic or hyperechoic solid nodule ... without microcalcification, irregular margin or ETE, or taller
      than wide shape". Partly cystic nodules without features (low or very low by the eccentric solid part, which the
      form does not record), an undetermined feature, an irregular shape or rim calcifications give None."""
    v = values or {}
    comp, echo, shape, margin = v.get("composition"), v.get("echogenicity"), v.get("shape"), v.get("margin")
    foci = set(v.get("foci") or [])
    if not all(_filled(v.get(f.key)) for f in SCORED):
        return None
    if comp == "pure_cyst":
        return "benign"
    micro = "punctate" in foci and comp not in ("spongiform_entire", "spongiform_mostly")
    irregular = margin in ("irregular", "lobulated")
    ete = v.get("ete") in ("suspected", "obvious") or margin == "ete"
    suspicious = micro or irregular or ete or shape == "taller"
    if comp in ("spongiform_entire", "spongiform_mostly"):
        return "very_low" if not suspicious else None
    if echo in ATA_HYPO and comp in ATA_SOLID + ("mixed_cystic",) and suspicious:
        return "high"
    if suspicious or "rim" in foci or shape not in ("oval", "round", "taller_long"):
        return None
    if comp != "solid" or margin == "undetermined":
        return None
    if echo in ATA_HYPO:
        return "intermediate" if margin == "smooth" else None
    if echo in ("isoechoic", "hyperechoic"):
        return "low"
    return None


ATA_NAMES = {"high": "visoka suspektnost", "intermediate": "srednja suspektnost", "low": "niska suspektnost",
             "very_low": "vrlo niska suspektnost", "benign": "benigni obrazac (čista cista)"}
ATA_FNA = {"high": 10, "intermediate": 10, "low": 15, "very_low": 20}          # Rec 8: "≥1 cm", "≥1.5 cm", "≥2 cm"
ATA_FOLLOW = {"high": "kontrolni ultrazvuk za 6–12 meseci",                      # Rec 24 A-D
              "intermediate": "razmotriti kontrolni ultrazvuk za 12–24 meseca",
              "low": "razmotriti kontrolni ultrazvuk za 12–24 meseca"}


def ata_line(values: dict, child: bool = False) -> str:
    """The on-screen line „ATA 2015 (samo na ekranu, ne boduje se): obrazac visoke suspektnosti – punkcija od ≥ 10 mm;
    čvor 18 mm ispunjava kriterijum.” – '' for a child (ATA 2015 for children uses no size cut-off) or when the
    pattern is not clear. Never printed."""
    pat = None if child else ata_pattern(values)
    if pat is None:
        return ""
    head = f"ATA 2015 (samo na ekranu, ne boduje se): {ATA_NAMES[pat]}"
    if pat == "benign":
        return head + " – punkcija nije potrebna; praćenje nije rutinski potrebno."
    size = max_mm((values or {}).get("size_mm"))
    limit = ATA_FNA[pat]
    text = head + f" – punkcija od ≥ {limit} mm" + (" (ili praćenje bez punkcije)" if pat == "very_low" else "")
    if size is None:
        return text + "."
    if size >= limit:
        return text + f"; čvor {_num(size)} mm ispunjava kriterijum."
    if pat == "very_low":
        rest = "rutinsko praćenje nije potrebno" if size <= 10 else "ako se kontroliše, ne pre 24 meseca"
    else:
        rest = ATA_FOLLOW[pat]
    return text + f"; čvor {_num(size)} mm ne ispunjava kriterijum – {rest}."


def lab_hints(report: dict) -> list[str]:
    """v0.125.0 (RD3, RD4): on-screen hints from the laboratory rows, never printed and changing nothing else.
    TSH below the Administrator's range and no scintigraphy on any nodule: ETA23 "Thyroid scintigraphy should be
    performed when serum TSH is subnormal"; ATA15 Rec 2B "If the serum TSH is subnormal, a radionuclide ... scan should
    be performed". Calcitonin above the range: ETA 2026 consensus – "Mildly elevated Ctn concentrations should be
    investigated by excluding causes of non-thyroidal origin and confirmed by a repeated Ctn measurement"; TIRADS "has
    been validated primarily for papillary thyroid carcinoma". No pg/mL bands (coordinator)."""
    flags = {r.get("id"): thyroid_lab.row_flag(r) for r in report.get("lab") or [] if isinstance(r, dict)}
    out = []
    nodules = report.get("nodules") or []
    scinti = any((f.get("values") or {}).get("scintigraphy") in ("hot", "cold", "indeterminate") for f in nodules)
    early = pregnant(report) and str(((report.get("answers") or {}).get("trimester")) or "") in ("1", "2")
    if early:
        # Bojan 13 Dec 2026 (card S2), ATA 2026 Rec Table 1: "If a lab and trimester-specific reference interval for TSH
        # is unavailable, a TSH reference interval of 0.1-4.0 mU/L can be used during the first and second trimesters"
        # (the Administrator's ranges are not trimester-specific). On screen only: the printed lab line keeps its range.
        tsh = next((r for r in report.get("lab") or [] if isinstance(r, dict) and r.get("id") == "tsh"), None)
        if tsh is not None and flags.get("tsh") != "manual":
            flags["tsh"] = thyroid_lab.flag(tsh.get("value"), TSH_LOW_EARLY_PREGNANCY,
                                            thyroid_lab.limit(tsh.get("high")))
    if flags.get("tsh") == "low" and nodules and not scinti:
        if early:
            out.append(TSH_EARLY_PREGNANCY)
        elif pregnant(report):
            # v0.127.0 (N1a, N1b), ATA 2026: "Thyroid scintigraphy is contraindicated during pregnancy"; "A lab and
            # trimester-specific reference interval for TSH and FT4 is suggested"
            out.append("TSH ispod referentnog opsega: ponoviti određivanje; u trudnoći važe referentne vrednosti za "
                       "trimestar (u prvom trimestru TSH je normalno niži). Scintigrafija je kontraindikovana u "
                       "trudnoći (ATA 2026).")
        else:
            # v0.127.0 (N5): one value – repeat it (ETA 2026: assay interference)
            line = "TSH ispod referentnog opsega: ponoviti određivanje; scintigrafija pre punkcije (ETA 2023; ATA 2015)."
            if breastfeeding(report):
                # ATA 2026: "breastmilk should be pumped and discarded for 3-4 days after administering I-123 and 36
                # hours after administering Tc-99m"
                line += (" Dojenje: posle scintigrafije mleko izdajati i bacati 3–4 dana (I-123), odnosno 36 sati "
                         "(Tc-99m) (ATA 2026).")
            out.append(line)
    if flags.get("ctn") == "high":
        line = ("Povišen kalcitonin: niska kategorija TIRADS ne isključuje medularni karcinom; povišenu vrednost "
                "potvrditi ponovljenim merenjem i isključiti netireoidne uzroke (ETA 2026).")
        if pregnant(report) or breastfeeding(report):
            # ATA 2026 pregnancy guideline (Rec Table 23 text, p.525): calcitonin "can increase as much as two to three
            # times the upper limit of normal during pregnancy and remain elevated during the postpartum period,
            # especially if breastfeeding"
            line += " " + CTN_PREGNANCY
        if is_child(report):
            # ATA 2015 paediatric guideline (p.724): "calcitonin reference ranges in children have not yet been widely
            # validated"
            line += " " + CTN_CHILD
        out.append(line)
    return out


TSH_LOW_EARLY_PREGNANCY = 0.1          # mU/L (= mIU/L), ATA 2026 Rec Table 1, trimesters I and II
TSH_EARLY_PREGNANCY = ("TSH ispod 0,1 mU/L (granica za I i II trimestar trudnoće kada laboratorija nema referentne "
                       "vrednosti za trimestar): ponoviti određivanje. Scintigrafija je kontraindikovana u trudnoći "
                       "(ATA 2026).")
CTN_PREGNANCY = ("U trudnoći kalcitonin može porasti i do 2–3 puta iznad gornje granice normale i ostati povišen posle "
                 "porođaja, naročito tokom dojenja (ATA 2026).")
CTN_CHILD = "Referentne vrednosti kalcitonina kod dece još nisu široko validirane (ATA 2015, deca)."


def fna_differs(rec_eu: list, rec_acr: list) -> bool:
    """True when one system recommends FNA and the other does not (the window then shows both side by side)."""
    if not rec_eu or not rec_acr:
        return False
    return any(k == FNA for k, _t in rec_eu) != any(k == FNA for k, _t in rec_acr)


def target_nodule(report: dict) -> dict | None:
    """The most suspicious nodule: the highest category of the system the report prints (EU-TIRADS when it prints
    both), ties broken by the largest diameter; None without a categorised nodule."""
    key_cat = eu_final if uses(report, "eu") else acr_final
    best, best_key = None, None
    skip_hot = report_rules7(report)
    for f in report.get("nodules") or []:
        cat = key_cat(f)
        if cat is None:
            continue
        v = f.get("values") or {}
        if skip_hot and v.get("scintigraphy") == "hot" and not (eu_final(f) == 5 or ete_of(v)):
            # rules 7 (T1), ETA23: "Unless highly suspicious for malignancy, hyperfunctioning thyroid nodules should not
            # be biopsied" – the next most suspicious nodule is named instead (or only the lymph node)
            continue
        k = (cat, max_mm((f.get("values") or {}).get("size_mm")) or 0)
        if best_key is None or k > best_key:
            best, best_key = f, k
    return best


# EU17 R6: lymph node FNA "for cytological analysis and thyroglobulin or calcitonin washouts"; ETA13 R12: "FNA
# cytology and FNA-Tg" (design ulazi.md 2.5)
NODE_FNA = "(citologija i tireoglobulin iz ispirka igle)"
# v0.126.0 (D10): EU17 R6 "thyroglobulin or calcitonin washouts"; ETA23 Table 1 "with thyroglobulin or calcitonin
# washout dependent on phenotype" – calcitonin when the laboratory row is above the Administrator's range
NODE_FNA_CTN = "(citologija i kalcitonin iz ispirka igle)"


def node_fna(report: dict) -> str:
    if report_rules4(report) and any(isinstance(r, dict) and r.get("id") == "ctn" and thyroid_lab.row_flag(r) == "high"
                                     for r in report.get("lab") or []):
        return NODE_FNA_CTN
    return NODE_FNA


def node_recs(report: dict) -> list[str]:
    """Coordinator, 3 Dec 2026: a suspicious lymph node is ONE recommendation of the report (ETA 2023, ACR 2017),
    in the lymph node part, naming the most suspicious nodule; never a line under each nodule. Nothing for a child
    (the paediatric line P4 covers the neck)."""
    if not suspicious_nodes(report) or is_child(report):
        return []
    f = target_nodule(report)
    wash = node_fna(report)
    if f is None:
        return [f"Suspektan limfni čvor: punkcija limfnog čvora {wash}."]
    cat = f"EU-TIRADS {eu_final(f)}" if uses(report, "eu") else f"TR{acr_final(f)}"
    return [f"Suspektan limfni čvor: punkcija limfnog čvora {wash} i najsuspektnijeg čvora "
            f"(čvor {f.get('n')}, {cat})."]


def node_rec_chosen(report: dict) -> list[str]:
    """The lymph node recommendation that goes into the report: node_recs() until the doctor changes the ticks
    (node_rec_auto False), then the lines the doctor kept (node_rec)."""
    if report.get("node_rec_auto", True):
        return node_recs(report)
    return [x for x in report.get("node_rec") or [] if str(x).strip()]


def default_rec(report: dict, n: int) -> list[str]:
    """The recommendation lines pre-ticked for nodule n: those of the systems the report prints (the doctor keeps,
    removes or adds, also lines of the other system shown on screen). Nothing for a child (coordinator, 2 Dec)."""
    ev = evaluate(report).get(n) or {}
    lines = []
    for sys_key, sys_name, recs in (("eu", "EU-TIRADS", ev.get("rec_eu") or []),
                                    ("acr", "ACR TI-RADS", ev.get("rec_acr") or [])):
        if not uses(report, sys_key):
            continue
        for kind, text in recs:
            if kind != NOTE or "mikrokarcinom" in text:
                lines.append(f"{sys_name}: {text}")
    return lines


# v0.126.0 (D7), ACR17: "Anechoic: Applies to cystic or almost completely cystic nodules"; ACR Atlas "Mixed: … Base
# all other lexicon nodule characteristics on the solid component" (a spongiform nodule is made of cystic spaces)
ANECHOIC_OK = ("pure_cyst", "almost_cystic", "spongiform_entire", "spongiform_mostly")


def missing(report: dict) -> list[tuple[str, str]]:
    """What must be filled before signing: (key or 'n<n>.<key>' / 'l<n>.<key>', text)."""
    return _missing(report) + size_gaps(report, mm_fields(ALL_FIELDS, NODULE_FIELDS, NODE_FIELDS),
                                        (("nodules", "n", "Čvor"), ("nodes", "l", "Limfni čvor")))


def _missing(report: dict) -> list[tuple[str, str]]:
    out = []
    a = report.get("answers") or {}
    if not valid_patient_id(report.get("patient_id")):
        out.append(("patient_id", "ID pacijenta (broj od 1 do 999999)"))
    try:
        date.fromisoformat(report.get("exam_date") or "")
    except ValueError:
        out.append(("exam_date", "Datum pregleda"))
    if report.get("systems", DEFAULT_SYSTEMS) not in SYSTEMS:
        out.append(("systems", "Sistem u izveštaju"))
    age = number(a.get("age_years"))
    if age is None or age < 0 or age > 120 or age != int(age):
        out.append(("age_years", "Starost pacijenta (navršene godine)"))
    if not _filled(a.get("indication")):
        out.append(("indication", "Indikacija"))
    if not _filled(a.get("cmp")):
        out.append(("cmp", "Poređenje s prethodnim pregledom"))
    if pet_unassigned(report):
        out.append(("n1.pet", PET_MISSING))
    nodules = report.get("nodules") or []
    if not nodules and not report.get("no_nodules"):
        out.append(("nodules", "Čvorovi: dodajte čvor ili označite „Bez čvorova”"))
    for f in nodules:
        v, n = f.get("values") or {}, f.get("n")
        if not lobes_of(v):
            out.append((f"n{n}.lobe", f"Čvor {n}: režanj"))
        elif any(x != "isthmus" for x in lobes_of(v)) and not thirds_of(v):
            out.append((f"n{n}.third", f"Čvor {n}: trećina režnja"))
        if None in dims(v.get("size_mm")):
            out.append((f"n{n}.size_mm", f"Čvor {n}: tri promera u mm"))
        for fld in SCORED:
            if not _filled(v.get(fld.key)):
                out.append((f"n{n}.{fld.key}", f"Čvor {n}: {fld.label.split(' (')[0].lower()}"))
        if "none" in (v.get("foci") or []) and len([x for x in v.get("foci") or [] if x]) > 1:
            out.append((f"n{n}.foci", f"Čvor {n}: „Bez” ehogenih fokusa ne ide uz druge fokuse"))
        if v.get("echogenicity") == "anechoic" and _filled(v.get("composition")) \
                and v.get("composition") not in ANECHOIC_OK:
            out.append((f"n{n}.echogenicity", f"Čvor {n}: anehogen se bira samo kod cističnog ili skoro potpuno "
                                               "cističnog čvora – za mešovit čvor oceniti solidni deo (ACR)"))
        if uses(report, "eu"):
            calc = eu_category(v)[0]
            fin = eu_final(f)
            if fin is None:
                out.append((f"n{n}.final_eu", f"Čvor {n}: kategorija EU-TIRADS"))
            elif f.get("final_eu") and calc is not None and f["final_eu"] != calc \
                    and not (f.get("eu_reason") or "").strip():
                out.append((f"n{n}.eu_reason", f"Čvor {n}: razlog promene EU-TIRADS {calc} u {f['final_eu']}"))
        if uses(report, "acr"):
            total = acr_points(v)[0]
            calc = acr_level(total)
            fin = acr_final(f)
            if fin is None:
                out.append((f"n{n}.final_acr", f"Čvor {n}: " + (GAP_TEXT if total == 1 else "nivo ACR TI-RADS")))
            elif total == 1 and fin not in (1, 2):
                out.append((f"n{n}.final_acr", f"Čvor {n}: {GAP_TEXT}"))
            elif f.get("final_acr") and calc is not None and f["final_acr"] != calc \
                    and not (f.get("acr_reason") or "").strip():
                out.append((f"n{n}.acr_reason", f"Čvor {n}: razlog promene TR{calc} u TR{f['final_acr']}"))
        if not _filled(f.get("rec")):
            out.append((f"n{n}.rec", f"Čvor {n}: preporuka"))
    if not is_child(report) and not report.get("nodes") and not report.get("nodes_clear") \
            and any((eu_final(f) or 0) >= 4 for f in nodules):
        # EU17 R6: "US assessment of the lymph nodes is … mandatory for intermediate- and high-risk ones"
        out.append(("nodes", "Limfni čvorovi vrata: uz čvor EU-TIRADS 4 ili 5 pregled je obavezan – dodajte limfni "
                             f"čvor ili označite „{NODES_CLEAR}”"))
    for x in report.get("nodes") or []:
        v, n = x.get("values") or {}, x.get("n")
        if not _filled(v.get("level")):
            out.append((f"l{n}.level", f"Limfni čvor {n}: nivo"))
        if node_final(x) is None:
            out.append((f"l{n}.node_class", f"Limfni čvor {n}: procena (normalan, neodređen, suspektan)"))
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


def _val(field: TField, v) -> str:
    if field.kind in ("radio", "check", "combo"):
        return _lc(label_of(field, v)) if field.kind != "check" else \
            ", ".join(_lc(label_of(field, x)) for x in (v or []) if x)
    if field.kind == "mm3":
        return size_text(v)
    if field.kind == "mm":
        return f"{_num(number(v))} mm" if number(v) is not None else ""
    return str(v or "").strip()


def _pairs(fields, values: dict, comments: dict, skip=(), bare=()) -> list[str]:
    """'label: value (comment)' per filled field; the fields in bare give only the value (the line names them)."""
    out = []
    for f in fields:
        if f.key in skip:
            continue
        val, com = _val(f, values.get(f.key)), comments.get(f.key)
        if val or (com or "").strip():
            text = _with_comment(val, com)
            out.append(text if f.key in bare else f"{_lc(f.label.split(':')[0].split(' (')[0])}: {text}")
    return out


def _int(x) -> int | None:
    n = number(x)
    return int(n) if n is not None and n == int(n) and 1 <= n <= 5 else None


def as_list(x) -> list[str]:
    """A check value as a list: a single id saved before v0.124.0 (a string) becomes [id]; '' / None -> []."""
    if isinstance(x, (list, tuple)):
        return [str(i) for i in x if i]
    return [str(x)] if x not in (None, "") else []


def lobes_of(v: dict) -> list[str]:
    """The ticked lobes in the order right, isthmus, left (the order of the drawing)."""
    got = set(as_list((v or {}).get("lobe")))
    return [k for k in ("right", "isthmus", "left") if k in got]


def thirds_of(v: dict) -> list[str]:
    got = set(as_list((v or {}).get("third")))
    return [k for k in ("upper", "middle", "lower") if k in got]


def place_parts(v: dict) -> list[tuple[str, str]]:
    """Every part of the gland the nodule takes: (lobe, third) – third '' for the isthmus or a lobe without a third."""
    thirds = thirds_of(v)
    out = []
    for lobe in lobes_of(v):
        if lobe == "isthmus" or not thirds:
            out.append((lobe, ""))
        else:
            out.extend((lobe, t) for t in thirds)
    return out


def _and(words: list[str]) -> str:
    """'a', 'a i b', 'a, b i c'."""
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " i " + words[-1]


_LOBE_ADJ = {"right": "desni", "left": "levi"}
_THIRD_ADJ = {"upper": "gornja", "middle": "srednja", "lower": "donja"}
_POS_ADJ = {"anterior": "prednji", "posterior": "zadnji", "lateral": "lateralni", "medial": "medijalni"}


def lobe_place_text(v: dict) -> str:
    """„Desni režanj, srednja i donja trećina”, „Ceo desni režanj”, „Desni i levi režanj, gornja trećina”,
    „Desni režanj, donja trećina, i istmus”, „Cela štitasta žlezda”. One lobe and one third print as before v0.124.0
    („Desni režanj, donja trećina”); the isthmus alone „Istmus”."""
    lobes, thirds = lobes_of(v), thirds_of(v)
    sides = [x for x in lobes if x != "isthmus"]
    isthmus = "isthmus" in lobes
    whole = len(thirds) == 3
    if len(sides) == 2 and isthmus and whole:
        return "Cela štitasta žlezda"
    if not sides:
        return "Istmus" if isthmus else ""
    adj = [_LOBE_ADJ[x] for x in sides]
    if whole:
        text = ("ceo " + " i ceo ".join(adj)) + " režanj"
    else:
        text = _and(adj) + " režanj"
        if thirds:
            text += ", " + _and([_THIRD_ADJ[t] for t in thirds]) + " trećina"
    if isthmus:
        text += (", i istmus" if thirds and not whole else " i istmus")
    return text[0].upper() + text[1:]


def position_text(v: dict) -> str:
    """„prednji i lateralni deo” (any combination, in the order anterior, posterior, lateral, medial)."""
    got = set(as_list((v or {}).get("position")))
    words = [_POS_ADJ[k] for k in ("anterior", "posterior", "lateral", "medial") if k in got]
    return _and(words) + " deo" if words else ""


def place_text(v: dict) -> str:
    parts = [p for p in (lobe_place_text(v), position_text(v)) if p]
    return ", ".join(parts)


def nodule_text(report: dict, f: dict, ev: dict | None = None) -> list[str]:
    """„Čvor 1 – desni režanj, donja trećina: 18 × 12 × 10 mm, zapremina 1,13 ml (1 131 mm³). Solidan …” and its
    categories."""
    v, c = f.get("values") or {}, f.get("comments") or {}
    ev = ev if ev is not None else evaluate(report).get(f.get("n"), {})
    head = f"Čvor {f.get('n')} – {_with_comment(place_text(v), c.get('lobe'))}"
    size = size_text(v.get("size_mm"))
    if size:
        vol = volume_text(v.get("size_mm"))
        head += f": {_with_comment(size + (f', zapremina {vol}' if vol else ''), c.get('size_mm'))}"
    feats = [f"{_lc(fl.label.split(' (')[0])}: {_with_comment(_val(fl, v.get(fl.key)), c.get(fl.key))}"
             for fl in SCORED if _filled(v.get(fl.key))]
    lines = [head + "."]
    if feats:
        text = "; ".join(x for x in feats if x)
        lines.append(text[0].upper() + text[1:] + ".")
    other = _pairs(NODULE_OTHER, v, c, skip=("hr_uncertain", "prev_size_mm", "prev_date", "prev_eu", "prev_acr"))
    prev_cats = [t for sys_key, t in (("eu", f"EU-TIRADS {_int(v.get('prev_eu'))}"),
                                      ("acr", f"TR{_int(v.get('prev_acr'))}"))
                 if uses(report, sys_key) and _int(v.get(f"prev_{sys_key}"))]
    if _filled(v.get("prev_size_mm")):
        prev = size_text(v["prev_size_mm"])
        pvol = volume_text(v["prev_size_mm"])
        chg = change_text(volume_change(v["prev_size_mm"], v.get("size_mm")))
        g = ev.get("growth")
        other.append(f"prethodno {prev}" + (f" ({v['prev_date']})" if _filled(v.get("prev_date")) else "")
                     + (f", zapremina {pvol}" if pvol else "")
                     + "".join(f", {t}" for t in prev_cats) + (f", {chg}" if chg else "")
                     + ("; značajan rast" if g else ""))
    elif prev_cats:
        other.append("prethodno " + ", ".join(prev_cats))
    if other:
        text = "; ".join(other)
        lines.append(text[0].upper() + text[1:] + ".")
    child_tag = f" – {CHILD_TAG}" if is_child(report) else ""
    if uses(report, "eu") and ev.get("eu"):
        t = f"  {eu_text(ev['eu'])}{child_tag}"
        if f.get("final_eu") and ev.get("eu_calc") and f["final_eu"] != ev["eu_calc"]:
            t += f" (izračunato EU-TIRADS {ev['eu_calc']}; promenjeno: {(f.get('eu_reason') or '').strip()})"
        elif ev.get("eu_why"):
            t += f" ({', '.join(ev['eu_why'])})"
        lines.append(t + ".")
    if uses(report, "acr") and ev.get("acr"):
        t = f"  ACR TI-RADS {acr_text(ev['acr'])}{child_tag}"
        total, parts = ev.get("acr_total"), ev.get("acr_parts") or {}
        if total is not None:
            if str(v.get("composition") or "").startswith("spongiform"):
                t += " (spongiforman: 0 bodova)"
            else:
                t += " (" + " + ".join(str(parts[k]) for k in ("composition", "echogenicity", "shape", "margin",
                                                               "foci")) + f" = {total} {bodova(total)})"
        if f.get("final_acr") and ev.get("acr_calc") and f["final_acr"] != ev["acr_calc"]:
            t += f"; izračunato TR{ev['acr_calc']}, promenjeno: {(f.get('acr_reason') or '').strip()}"
        lines.append(t + ".")
    if _filled(f.get("rec")):
        recs = [rec_print(report, r) for r in f["rec"] if r.strip()]
        if PAED_P8A in recs and PAED_P8B in recs:      # both Betezda III/IV lines: the heading once, two rows
            recs[recs.index(PAED_P8A)] = PAED_P8
            recs.remove(PAED_P8B)
        one = [r for r in recs if "\n" not in r]      # a line of several rows (P8) prints one row under the other
        lines.append("  Preporuka: " + " ".join(r.rstrip(".") + "." for r in one) if one else "  Preporuka:")
        for r in (r for r in recs if "\n" in r):
            lines.extend("    " + row.strip() for row in r.splitlines() if row.strip())
    return lines


REC_PREFIX = {"eu": "EU-TIRADS: ", "acr": "ACR TI-RADS: "}


def rec_print(report: dict, line: str) -> str:
    """A ticked recommendation line as printed (coordinator, 2 Dec 2026): a line of a system the report does not print
    (e.g. an ACR line ticked on an EU-only report) loses its system prefix; the stored line keeps it, so the record
    still says where the line came from."""
    line = line.strip()
    for key, prefix in REC_PREFIX.items():
        if line.startswith(prefix) and not uses(report, key):
            return line[len(prefix):]
    return line


def node_text(x: dict) -> str:
    v, c = x.get("values") or {}, x.get("comments") or {}
    lvl = next((o.label for o in LEVELS if o.id == v.get("level")), "")
    side = {"right": "desno", "left": "levo", "central": "centralno"}.get(v.get("side"), "")
    parts = [p for p in (lvl, side) if p]
    text = f"Limfni čvor {x.get('n')} – {_with_comment(', '.join(parts), c.get('level'))}"
    size = size_text(v.get("size_mm"))
    if size:
        text += f": {_with_comment(size, c.get('size_mm'))}"
    feats = _val(NODE_FEATURES, v.get("node_features"))
    if feats or (c.get("node_features") or "").strip():
        text += f"; {_with_comment(feats, c.get('node_features'))}"
    cls = node_final(x)
    if cls:
        text += f". {_with_comment(NODE_CLASSES[cls], c.get('node_class'))}"
    return text + "."


def heading(report: dict) -> str:
    return f"ULTRAZVUK ŠTITASTE ŽLEZDE – {SYSTEMS.get(report.get('systems', DEFAULT_SYSTEMS), '')}".rstrip(" –")


def _gland_lines(a: dict, c: dict) -> list[str]:
    out = []
    lobes = []
    for key, name in (("lobe_r_mm", "desni režanj"), ("lobe_l_mm", "levi režanj")):
        s = size_text(a.get(key))
        if s:
            vol = volume_text(a.get(key))
            lobes.append(_with_comment(f"{name} {s}" + (f", zapremina {vol}" if vol else ""), c.get(key)))
    vols = [volume_mm3(a.get(k)) for k in ("lobe_r_mm", "lobe_l_mm")]
    if lobes:
        text = ", ".join(lobes)
        if None not in vols:
            total = sum(vols)
            text += f"; ukupno {f'{total / 1000:.2f}'.replace('.', ',')} ml ({_thousands(round(total))} mm³)"
        out.append(text[0].upper() + text[1:] + ".")
    rest = _pairs(GLAND[2:], a, c)
    if rest:
        text = "; ".join(rest)
        out.append(text[0].upper() + text[1:] + ".")
    return out


def report_text(report: dict, names: dict | None = None) -> str:
    """The report as plain text (shown, copied, stored at the signature). names: username -> display name.
    No malignancy-risk percentage and no code (Bojan, 2 Dec 2026)."""
    names = names or {}
    a, c = report.get("answers") or {}, report.get("comments") or {}
    who = report.get("finalized_by") or report.get("doctor") or ""
    lines = [heading(report),
             (f"ID pacijenta: {report.get('patient_id') or '—'}      "
              f"Datum pregleda: {date_label(report.get('exam_date'))}"
              + (f"      Starost: {int(number(a['age_years']))} god." if number(a.get("age_years")) is not None
                 else "")),
             f"Lekar: {names.get(who, who) or '—'}", ""]
    if is_child(report):
        lines += [PAED_NOTE, ""]
    ind = _pairs(INDICATION, a, c, skip=("age_years", "pregnancy", "trimester"), bare=("indication",))
    if ind:
        lines.append("Indikacija: " + "; ".join(ind) + ".")
    if pregnancy_text(a):
        lines.append(_with_comment(pregnancy_text(a)[:-1], c.get("pregnancy") or c.get("trimester")) + ".")
    cmp = _pairs(COMPARISON, a, c, bare=("cmp",))
    if cmp:
        lines.append("Poređenje: " + "; ".join(cmp) + ".")
    tech = _pairs(TECHNIQUE, a, c)
    if tech:
        lines.append("Tehnika: " + "; ".join(tech) + ".")
    lines += thyroid_lab.lines(report)            # v0.124.0: hormones and antibodies, only the filled rows
    lines += _gland_lines(a, c)
    lines.append("")
    ev = evaluate(report)
    nodules = report.get("nodules") or []
    if nodules:
        for f in nodules:
            lines += nodule_text(report, f, ev.get(f.get("n")))
    elif report.get("no_nodules"):
        lines.append("Bez čvorova." + (f" {eu_text(1)}." if uses(report, "eu") else ""))
    nodes = report.get("nodes") or []
    if nodes:
        lines.append("")
        lines += [node_text(x) for x in nodes]
        chosen = node_rec_chosen(report)
        if chosen:
            lines.append("Preporuka: " + " ".join(chosen))
    elif report.get("nodes_clear"):
        lines += ["", NODES_CLEAR_TEXT]
    lines.append("")
    summary = []
    if uses(report, "eu") and ev.get("eu_max"):
        summary.append(f"najviša kategorija EU-TIRADS {ev['eu_max']}")
    if uses(report, "acr") and ev.get("acr_max"):
        summary.append(f"najviši nivo ACR TI-RADS TR{ev['acr_max']}")
    concl = _with_comment(str(a.get("conclusion") or "").strip(), c.get("conclusion"))
    if concl or summary:
        tail = "; ".join(summary) + "." if summary else ""
        tail = tail[:1].upper() + tail[1:] if concl else tail
        text = (concl.rstrip(".") + ". " if concl else "") + tail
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
    # runs of spaces kept (the header line: ID, date and age in columns)
    body = "".join(f"<p>{escape(x).replace('  ', '&nbsp; ')}</p>" if x.strip() else "<p>&nbsp;</p>" for x in rest)
    return f"<html><body><p>{escape(TITLE)}</p><h3>{escape(title)}</h3>{draft}{body}</body></html>"


# ------------------------------------------------------------------------------------------------ the database
SCHEMA = """
CREATE TABLE IF NOT EXISTS nm_reports (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id   TEXT NOT NULL,                 -- hospital patient ID, 1-999999 (never a name)
    exam_date    TEXT NOT NULL,                 -- ISO date of the examination
    doctor       TEXT,                          -- username of the doctor reporting it
    status       TEXT NOT NULL DEFAULT 'draft', -- draft | final
    systems      TEXT NOT NULL DEFAULT 'eu',    -- what the report prints: eu | acr | both
    eu_max       INTEGER,                       -- the highest EU-TIRADS category of the report (1-5)
    acr_max      INTEGER,                       -- the highest ACR TI-RADS level (1-5 = TR1-TR5)
    data         TEXT NOT NULL,                 -- JSON: answers, comments, nodules, nodes, no_nodules
    report_text  TEXT,                          -- the signed text
    created_by   TEXT, created_at TEXT, updated_by TEXT, updated_at TEXT,
    finalized_by TEXT, finalized_at TEXT,
    version      INTEGER NOT NULL DEFAULT 1     -- every save adds one (a save over a newer version is refused)
);
CREATE INDEX IF NOT EXISTS nm_reports_patient ON nm_reports (patient_id);
CREATE INDEX IF NOT EXISTS nm_reports_date ON nm_reports (exam_date);
CREATE INDEX IF NOT EXISTS nm_reports_updated ON nm_reports (updated_at);    -- stamp(): MAX without a scan
CREATE TABLE IF NOT EXISTS nm_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL,
    at        TEXT NOT NULL,
    user      TEXT,
    action    TEXT NOT NULL,                    -- created | saved | finalized | reopened
    reason    TEXT,
    snapshot  TEXT                              -- the report as it was after the action (JSON)
);
CREATE INDEX IF NOT EXISTS nm_log_report ON nm_log (report_id);
"""


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def may_edit(user) -> bool:
    return user is None or user.can(PERM_EDIT)


def may_sign(user) -> bool:
    return user is None or user.can(PERM_SIGN)


def may_print(user) -> bool:
    return user is None or user.can(PERM_PRINT)


def may_reopen(user, report: dict, now: datetime | None = None) -> bool:
    """A signed report back to a draft: the administrator always; the doctor who signed it, for REOPEN_DAYS days."""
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
    """The nodules with what was calculated at this save (eu_calc, acr_points, acr_calc), so the log keeps the
    calculated value beside the doctor's own."""
    ev = evaluate(report)
    nodules = []
    for f in renumber(list(report.get("nodules") or [])):
        e = ev.get(f["n"]) or {}
        nodules.append(dict(f, eu_calc=e.get("eu_calc"), acr_points=e.get("acr_total"), acr_calc=e.get("acr_calc")))
    return {"answers": report.get("answers") or {}, "comments": report.get("comments") or {}, "nodules": nodules,
            "nodes": renumber(list(report.get("nodes") or [])), "no_nodules": bool(report.get("no_nodules")),
            "node_rec": list(report.get("node_rec") or []), "node_rec_auto": report.get("node_rec_auto", True) is not False,
            "nodes_clear": bool(report.get("nodes_clear")), "rules": RULES,
            # v0.124.0: only the filled laboratory rows, each with the unit and range in force (thyroid_lab)
            "lab": [dict(x) for x in report.get("lab") or [] if isinstance(x, dict) and thyroid_lab.filled(x)]}


class NmStore:
    def __init__(self, conn):
        self.conn = conn
        from .order_reception import run_schema     # RO3: never commits a reception half-way
        run_schema(conn, SCHEMA, "nm_log")

    # ---------------------------------------------------------------- reading
    def _row(self, r) -> dict | None:
        if r is None:
            return None
        d = dict(r)
        try:
            data = json.loads(d.pop("data") or "{}")
        except ValueError:
            data = {}
        for k in ("answers", "comments"):
            d[k] = data.get(k) or {}
        d["nodules"] = data.get("nodules") or []
        d["nodes"] = data.get("nodes") or []
        d["no_nodules"] = bool(data.get("no_nodules"))
        d["node_rec"] = list(data.get("node_rec") or [])
        d["node_rec_auto"] = data.get("node_rec_auto", True) is not False
        d["nodes_clear"] = bool(data.get("nodes_clear"))
        d["rules"] = data.get("rules")
        d["lab"] = [x for x in data.get("lab") or [] if isinstance(x, dict)]
        if d.get("status") == "final" and int(d["rules"] or 1) < RULES:
            # signed under older rules (none = before v0.123.0): calculated exactly as when it was signed (see RULES)
            for x in d["nodules"] + d["nodes"]:
                x["values"] = dict(x.get("values") or {}, _rules=int(d["rules"] or 1))
        return d

    def get(self, report_id: int) -> dict | None:
        return self._row(self.conn.execute("SELECT * FROM nm_reports WHERE id=?", (report_id,)).fetchone())

    def list(self, search: str = "", limit: int = 300) -> list[dict]:
        """The newest examinations first; search = a patient ID (or its start)."""
        s = re.sub(r"\D", "", search or "")
        sql = ("SELECT id, patient_id, exam_date, doctor, status, systems, eu_max, acr_max, updated_at "
               "FROM nm_reports")
        args: list = []
        if s:
            sql += " WHERE patient_id LIKE ?"
            args.append(f"{int(s)}%" if s.strip("0") else s + "%")
        sql += " ORDER BY exam_date DESC, id DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self.conn.execute(sql, args)]

    def of_patient(self, patient: str) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM nm_reports WHERE patient_id=? ORDER BY exam_date DESC, id DESC",
                                 (patient_id(patient),))
        return [self._row(r) for r in rows]

    def stamp(self) -> tuple:
        return tuple(self.conn.execute("SELECT COUNT(*), MAX(updated_at), MAX(id) FROM nm_reports").fetchone())

    def log(self, report_id: int) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT at, user, action, reason, snapshot FROM nm_log WHERE report_id=? ORDER BY id", (report_id,))]

    # ---------------------------------------------------------------- writing
    def _log(self, report_id: int, user, action: str, reason: str | None = None) -> None:
        snap = self.get(report_id)
        self.conn.execute("INSERT INTO nm_log (report_id, at, user, action, reason, snapshot) VALUES (?,?,?,?,?,?)",
                          (report_id, _now(), getattr(user, "username", None), action, reason,
                           json.dumps(snap, ensure_ascii=False, default=str)))

    @staticmethod
    def _check(report: dict) -> tuple[str, str, str]:
        pid = patient_id(report.get("patient_id"))
        try:
            day = date.fromisoformat(report.get("exam_date") or "").isoformat()
        except ValueError:
            raise ThyroidError("Unesite datum pregleda.") from None
        systems = report.get("systems") or DEFAULT_SYSTEMS
        if systems not in SYSTEMS:
            raise ThyroidError("Izaberite sistem: EU-TIRADS, ACR TI-RADS ili oba.")
        return pid, day, systems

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
            raise ThyroidError("Nalaz ultrazvuka štitaste žlezde piše lekar nuklearne medicine (ili administrator).")
        pid, day, systems = self._check(report)
        data = _stamped(report)
        ev = evaluate(dict(report, systems=systems))
        now, who = _now(), getattr(user, "username", None)
        doctor = report.get("doctor") or who
        blob = json.dumps(data, ensure_ascii=False)
        with self.conn:
            if report.get("id") is None:
                cur = self.conn.execute(
                    "INSERT INTO nm_reports (patient_id, exam_date, doctor, status, systems, eu_max, acr_max, data,"
                    " created_by, created_at, updated_by, updated_at, version)"
                    " VALUES (?,?,?,'draft',?,?,?,?,?,?,?,?,1)",
                    (pid, day, doctor, systems, ev["eu_max"], ev["acr_max"], blob, who, now, who, now))
                rid = cur.lastrowid
                self._log(rid, user, "created")
            else:
                rid = report["id"]
                old = self.get(rid)
                if old is None:
                    raise ThyroidError("Nalaz više ne postoji.")
                if old["status"] == "final":
                    raise ConflictError("Nalaz je u međuvremenu potpisan – izmene nisu sačuvane.")
                if old["version"] != report.get("version"):
                    raise ConflictError(f"Nalaz je u međuvremenu sačuvao {old.get('updated_by') or 'drugi korisnik'}"
                                        f" ({old.get('updated_at') or ''}) – vaše izmene nisu sačuvane.")
                cur = self.conn.execute(
                    "UPDATE nm_reports SET patient_id=?, exam_date=?, doctor=?, systems=?, eu_max=?, acr_max=?,"
                    " data=?, updated_by=?, updated_at=?, version=version+1"
                    " WHERE id=? AND version=? AND status='draft'",
                    (pid, day, doctor, systems, ev["eu_max"], ev["acr_max"], blob, who, now, rid,
                     report.get("version")))
                if cur.rowcount != 1:            # C42: another PC saved or signed it at the same moment
                    raise ConflictError(self._changed(rid))
                self._log(rid, user, "saved")
        return self.get(rid)

    def finalize(self, report: dict, user=None, names: dict | None = None) -> dict:
        """Saves and signs: the report must be complete (missing()); the signer becomes the doctor."""
        if not may_sign(user):
            raise ThyroidError("Nalaz potpisuje specijalista nuklearne medicine (ili administrator); "
                               "specijalizant piše nacrt.")
        gaps = missing(report)
        if gaps:
            raise ThyroidError("Nedostaje: " + "; ".join(t for _k, t in gaps[:6]) + ("…" if len(gaps) > 6 else ""))
        who = getattr(user, "username", None)
        stored = self.save(dict(report, doctor=who or report.get("doctor")), user)
        now = _now()
        stored.update(status="final", finalized_by=who, finalized_at=now)
        text = report_text(stored, names)
        with self.conn:
            cur = self.conn.execute("UPDATE nm_reports SET status='final', finalized_by=?, finalized_at=?,"
                                    " report_text=?,"
                                    " updated_by=?, updated_at=?, version=version+1 WHERE id=? AND version=?",
                                    (who, now, text, who, now, stored["id"], stored["version"]))
            if cur.rowcount != 1:
                raise ConflictError("Nalaz je u međuvremenu promenjen – potpis nije sačuvan.")
            self._log(stored["id"], user, "finalized")
        return self.get(stored["id"])

    def reopen(self, report_id: int, user=None, reason: str = "") -> dict:
        """A signed report back to a draft (may_reopen); the signed text stays in nm_log."""
        r = self.get(report_id)
        if r is None:
            raise ThyroidError("Nalaz više ne postoji.")
        if not may_reopen(user, r):
            raise ThyroidError(f"Potpisan nalaz menja lekar koji ga je potpisao (do {REOPEN_DAYS} dana) ili "
                               "administrator.")
        if not reason.strip():
            raise ThyroidError("Navedite razlog izmene potpisanog nalaza.")
        who = getattr(user, "username", None)
        with self.conn:
            cur = self.conn.execute("UPDATE nm_reports SET status='draft', finalized_by=NULL, finalized_at=NULL,"
                                    " report_text=NULL, updated_by=?, updated_at=?, version=version+1"
                                    " WHERE id=? AND status='final'", (who, _now(), report_id))
            if cur.rowcount != 1:      # another PC opened it for a change at the same moment
                raise ConflictError("Nalaz je u međuvremenu već otvoren za izmenu.")
            self._log(report_id, user, "reopened", reason.strip())
        return self.get(report_id)
