"""Stope pozitivnosti – positivity rates of predictive and prognostic IHC markers (lab quality indicator).

Bojan, 4 Dec 2026: ER and PR separate; Ki-67 as a distribution in 5% bands; MMR each protein on its own and any loss
together; HER2 with HER2-ultralow (IHC 0 with faint/incomplete membrane staining in ≤ 10% of cells) monitored; PD-L1
in bands of its score; ALK, ROS1, pan-TRK, BRAF V600E, claudin 18.2, FRα, c-MET, CD20, CD30, SSTR2, ER/PR of the
endometrium, Ki-67 of NET and lymphoma, p53, p16, MYC+BCL2 of DLBCL, IDH1 R132H, ATRX, H3 K27M, BAP1, SDHB, INI1.

Nothing new is typed for this: the results are read where they are already kept, from SIGNED cases only –

    protocol answers   case_values (the main report and the structured biomarker addenda, see db._index_case)
    IHC rows           the rows „Imunofenotip” of the report and of signed IHC addenda (answers["_ihc"], ihc.py),
                       matched to a marker by the antibody's name (built-in names + the Administrator's own)

One result per case and marker: an answer of a protocol wins over an IHC row (never both); among IHC rows of the same
marker the most telling one (a loss for loss markers, else the most positive). The date of a result is the day the
case was signed, or the day of the signed addendum that gave it. The tumour site is the case's protocol. No counts
per person anywhere.

The Administrator switches markers on and off (all on by default) and may give an expected range of the headline rate
(empty by default); a period outside it is marked, nothing is ever blocked. Settings: table positivity_settings (no
schema bump – CREATE TABLE IF NOT EXISTS, a live-refresh trigger in live.py).

PO1 (v0.156.0): the results of every signed case are kept in memory after the first reading; triggers on cases,
addenda and case_values note each signed case whose rows changed (table positivity_changes, no schema bump), and
the next reading re-reads only those cases – the results are exactly those of a whole reading.

No Qt in this module.
"""
from __future__ import annotations

import copy
import json
import re
import secrets
import statistics
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from . import ihc as IHC
from . import storage, xlsx_out

SCHEMA = """
CREATE TABLE IF NOT EXISTS positivity_settings (
    marker   TEXT PRIMARY KEY,           -- Marker.key
    enabled  INTEGER NOT NULL DEFAULT 1,
    low      REAL,                       -- expected range of the headline value (% or median), empty = none
    high     REAL,
    aliases  TEXT,                       -- more antibody names of the lab's list, separated by commas
    set_by   TEXT,
    set_at   TEXT
);
"""
IHC_KEY = "_ihc"                          # case_sections.IHC_KEY (not imported: that module needs the protocols)


# PO1: the signed cases whose rows changed since a reading (one row per case, the newest change number)
CHANGES_SCHEMA = """
CREATE TABLE IF NOT EXISTS positivity_changes (
    case_id  INTEGER PRIMARY KEY,
    seq      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_positivity_changes_seq ON positivity_changes(seq);
"""
TOKEN_KEY = "positivity_db_token"        # settings: tells two databases apart in the memory of the results


def _mark(case_id: str) -> str:
    return ("INSERT OR REPLACE INTO positivity_changes(case_id, seq) VALUES (" + case_id
            + ", (SELECT COALESCE(MAX(seq), 0) + 1 FROM positivity_changes));")


_FINAL_CASE = "EXISTS (SELECT 1 FROM cases WHERE id = {0}.case_id AND status = 'final')"
CHANGE_TRIGGERS = (
    ("positivity_cases_ins", "AFTER INSERT ON cases", "NEW.status = 'final'", _mark("NEW.id")),
    ("positivity_cases_upd", "AFTER UPDATE ON cases", "OLD.status = 'final' OR NEW.status = 'final'",
     _mark("NEW.id")),
    ("positivity_cases_del", "AFTER DELETE ON cases", "OLD.status = 'final'", _mark("OLD.id")),
    ("positivity_addenda_ins", "AFTER INSERT ON addenda", None, _mark("NEW.case_id")),
    ("positivity_addenda_upd", "AFTER UPDATE ON addenda", None, _mark("OLD.case_id") + _mark("NEW.case_id")),
    ("positivity_addenda_del", "AFTER DELETE ON addenda", None, _mark("OLD.case_id")),
    ("positivity_values_ins", "AFTER INSERT ON case_values", _FINAL_CASE.format("NEW"), _mark("NEW.case_id")),
    ("positivity_values_upd", "AFTER UPDATE ON case_values",
     _FINAL_CASE.format("OLD") + " OR " + _FINAL_CASE.format("NEW"), _mark("OLD.case_id") + _mark("NEW.case_id")),
    ("positivity_values_del", "AFTER DELETE ON case_values", _FINAL_CASE.format("OLD"), _mark("OLD.case_id")),
)


def create(conn) -> None:
    conn.executescript(SCHEMA)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"cases", "addenda", "case_values", "settings"} <= tables:
        return
    conn.executescript(CHANGES_SCHEMA)
    for name, on, when, body in CHANGE_TRIGGERS:
        conn.execute(f"CREATE TRIGGER IF NOT EXISTS {name} {on}" + (f" WHEN {when}" if when else "")
                     + f" BEGIN {body} END")
    conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (TOKEN_KEY, secrets.token_hex(8)))
    conn.commit()


# ---------------------------------------------------------------- categories and bands
ND = "nd"
ND_LABEL = "Ne može se odrediti / neinterpretabilno"


def band5(v: float) -> str:
    lo = min(max(int(v) // 5 * 5, 0), 95)
    return f"{lo}-{lo + 4}" if lo < 95 else "95-100"


BANDS5 = tuple((band5(lo), f"{lo}–{lo + 4} %" if lo < 95 else "95–100 %") for lo in range(0, 100, 5))


def net_grade(v: float) -> str:
    return "G1" if v < 3 else "G2" if v <= 20 else "G3"


def tps_band(v: float) -> str:
    return "<1" if v < 1 else "1-49" if v < 50 else ">=50"


def cps_band(v: float) -> str:
    return "<1" if v < 1 else "1-9" if v < 10 else ">=10"


def er_breast(v: float) -> str:
    return "neg" if v < 1 else "low" if v <= 10 else "pos"


def as_is(v: float) -> float:
    return v


_NUM = re.compile(r"(\d{1,3}(?:[.,]\d+)?)")


def number_in(text) -> float | None:
    """„45”, „45 %”, „TPS 45%”, „< 1” → 45 / 45 / 45 / 0.5; None when there is no number."""
    if text is None:
        return None
    t = str(text).strip()
    m = _NUM.search(t)
    if not m:
        return None
    v = float(m.group(1).replace(",", "."))
    if re.match(r"^\s*<", t) and v <= 1:
        return v / 2
    return v if 0 <= v <= 100 else None


# ---------------------------------------------------------------- the markers
@dataclass(frozen=True)
class Src:
    """One protocol question: case_values rows of `protocols` (the question's own protocol – for a biomarker
    addendum the template, not the case's protocol) and `item`. cats: option id → category (an option not listed
    gives nothing: pending, not performed …). number: a number given (the option's input, a number question or a
    number in a text answer) gives the category through Marker.numcat and wins over the option. sites: only cases
    whose protocol matches this regular expression."""
    protocols: tuple
    item: str
    cats: dict = field(default_factory=dict)
    number: bool = False
    sites: str | None = None
    not_sites: str | None = None


@dataclass(frozen=True)
class Rows:
    """IHC rows: rule binary | loss | num | er | tps | her2score | threshold; sites as in Src."""
    rule: str
    sites: str | None = None
    not_sites: str | None = None
    pct: int = 0                       # threshold: percent of cells, at least
    strong: tuple = ()                 # threshold: intensities that count (ihc.INTENSITIES codes)
    mid: int = 0                       # threshold: a second, lower band (c-MET intermediate)


@dataclass(frozen=True)
class Marker:
    key: str
    label: str
    group: str
    cats: tuple                         # ((code, label), …) in the order shown
    positive: frozenset = frozenset()   # codes of the headline rate; empty → the headline is the median (numbers)
    sources: tuple = ()
    rows: Rows | None = None
    names: str | None = None            # regular expression of antibody names (IHC rows)
    numcat: object = None               # number → category
    note: str = ""
    hidden: bool = False                # a part of a combined marker, not shown on its own
    derived: str = ""                   # mmr_any | her2_status | double
    positive_label: str = "pozitivnih"

    @property
    def numeric(self) -> bool:
        return not self.positive

    def cat_label(self, code) -> str:
        return next((lab for c, lab in self.cats if c == code), str(code))


BREAST = r"^breast_"
GASTRIC = r"^(stomach|esophagus)"
ENDOMETRIUM = r"^(uterus|nt_endometrium)"
OVARY = r"^ovary"
GYN_P53 = r"^(uterus|nt_endometrium|ovary|vulva)"
OROPHARYNX_VULVA = r"^(hn_|cervix|vulva|vagina|penis|nt_cervix)"
NET = r"(_net$|^panc_endo$)"
LYMPHOMA = r"^heme_lymphoid"
CNS = r"^centralnervoussystem"
LUNG = r"^(lung|pleura)"

POS_NEG = (("pos", "Pozitivan"), ("neg", "Negativan"), (ND, ND_LABEL))
LOSS = (("loss", "Gubitak ekspresije"), ("subclonal", "Subklonalni / heterogeni gubitak"), ("intact", "Očuvana ekspresija"),
        (ND, ND_LABEL))
_PN = {"positive": "pos", "negative": "neg", "cannot_be_determined": ND, "cnd": ND, "cannot_be_evaluated": ND,
       "equivocal": ND}
_LOSS = {"intact_nuclear_expression": "intact", "loss_of_nuclear_expression": "loss", "cannot_be_determined": ND,
         "intact": "intact", "loss": "loss", "cnd": ND, "subclonal_loss": "subclonal", "lost": "loss",
         "retained": "intact", "deficient": "loss", "cannot_be_interpreted_due_to_a": ND,
         "retained_nuclear_staining": "intact", "loss_of_nuclear_staining": "loss",
         "retained_cytoplasmic_staining": "intact", "loss_of_cytoplasmic_staining": "loss"}
_MMR_BMK = ("colorectal_bmk", "dna_mmr_bmk", "lung_bmk")
_P53 = {"normal_expression": "wt", "normal": "wt", "wild_type": "wt",
        "abnormal_expression_overexpres": "aberrant", "abnormal_expression_null": "aberrant",
        "abnormal_expression_cytoplasmi": "aberrant", "abnormal_basal_overexpression": "aberrant",
        "abnormal_parabasal_diffuse_ove": "aberrant", "abnormal_absent_null": "aberrant",
        "abnormal_cytoplasmic_expressio": "aberrant", "abnormal": "aberrant",
        "subclonal_abnormal_expression": "subclonal", "subclonal_abnormal_expression_2": "subclonal",
        "subclonal_abnormal_expression_3": "subclonal", "subclonal_abnormal": "subclonal",   # v0.150.0 CAP parent
        "cannot_be_determined": ND}
HER2_CATS = (("0", "0 (bez bojenja)"), ("ultralow", "0 ultranizak (HER2-ultralow)"), ("0x", "0 (bez podele 0 / ultranizak)"),
             ("1+", "1+"), ("2+", "2+"), ("3+", "3+"), (ND, ND_LABEL))
_HER2_BMK = {"negative_no_membrane_staining": "0", "negative_other": "0",
             "negative_membrane_staining_tha": "ultralow", "negative_other_2": "ultralow",
             "negative_incomplete_membrane_s": "1+", "negative_other_3": "1+",
             "equivocal_weak_to_moderate_com": "2+", "equivocal_moderate_to_intense": "2+",
             "equivocal_less_than_or_equal_t": "2+", "equivocal_abundant_cytoplasmic": "2+", "equivocal_other": "2+",
             "positive_circumferential_membr": "3+", "positive_other": "3+", "positive_not_applicable": "3+",
             "positive_not_identified": "3+", "positive_present": "3+", "positive_other_2": "3+",
             "cannot_be_determined": ND}
_HER2_RES = {"0": "0", "0plus": "ultralow", "1plus": "1+", "2plus": "2+", "3plus": "3+", "cnd": ND}
_HER2_IHC_BMK = {"0": "0x", "1": "1+", "2": "2+", "3": "3+"}
_ISH = {"negative": "neg", "negative_based_on_ihc_and_ish": "neg", "negative_based_on_ihc_and_ish_2": "neg",
        "negative_based_on_ihc_and_ish_3": "neg", "positive": "pos", "positive_based_on_ihc_and_ish": "pos",
        "positive_based_on_ihc_and_ish_2": "pos", "positive_based_on_ihc_and_ish_3": "pos"}
_NET_GRADE = {"less_than_3": "G1", "3_to_20": "G2", "greater_than_20": "G3", "cannot_be_determined": ND}
_NET_KI67 = ("appendix_net", "colorectal_net", "duodamp_net", "jejunum_ileum_net", "panc_endo", "stomach_net",
             "pituitary_net")
_NET_ITEM = "ki_67_labeling_index"
TPS_CATS = (("<1", "TPS < 1 %"), ("1-49", "TPS 1–49 %"), (">=50", "TPS ≥ 50 %"),
            ("pos_nonum", "Pozitivan, bez upisanog TPS"), ("neg_nonum", "Negativan, bez upisanog TPS"), (ND, ND_LABEL))
CPS_CATS = (("<1", "CPS < 1"), ("1-9", "CPS 1–9"), (">=10", "CPS ≥ 10"), ("pos_nonum", "CPS ≥ 1, bez upisanog broja"),
            (ND, ND_LABEL))
THRESH_CATS = (("pos", "Pozitivan (iznad praga)"), ("below", "Pozitivan ispod praga"), ("neg", "Negativan"),
               (ND, "Ne može se odrediti / bez procenta"))
_PD_L1_LUNG = tuple(f"pd_l1_{c}_ihc_interpretation" for c in ("22c3", "28_8", "sp142", "sp263"))
_TPS_LUNG = ("specify_percentage_of_tumor_cells_with_s", "specify_percentage_of_tumor_cells_with_s_2",
             "specify_percentage_of_tumor_cells_with_s_3", "specify_percentage_of_tumor_cells_with_s_4")
_CPS_LUNG = ("item", "item_3", "item_5", "item_7")


def _n(*names: str) -> str:
    return r"(?<![a-z0-9])(" + "|".join(names) + r")(?![a-z0-9])"


def _mmr(protein: str) -> Marker:
    return Marker(
        protein, protein.upper(), "MMR", LOSS, frozenset({"loss", "subclonal"}),
        tuple([Src(_MMR_BMK, f"{protein}_result", _LOSS), Src(("colorectal_res",), protein, _LOSS),
               Src(("gynecologic_bmk",), f"nuclear_{protein}_expression", _LOSS),
               Src(("ihc_bmk",), f"nuclear_{protein}_staining", _LOSS)]),
        Rows("loss"), _n(protein), positive_label="sa gubitkom")


MARKERS: tuple[Marker, ...] = (
    # ---- breast
    Marker("er_breast", "ER (dojka)", "Dojka",
           (("pos", "Pozitivan (> 10 %)"), ("low", "Nisko pozitivan (1–10 %)"), ("neg", "Negativan (< 1 %)"), (ND, ND_LABEL)),
           frozenset({"pos", "low"}),
           (Src(("breast_bmk", "breast_dcis"), "estrogen_receptor_status",
                {"positive": "pos", "low_positive": "low", "negative": "neg", "cannot_be_determined": ND}),
            Src(("breast_invasive_res",), "er", {"positive": "pos", "low": "low", "negative": "neg", "cnd": ND}),
            Src(("ihc_bmk",), "interpretation_4", {"negative": "neg", "cannot_be_determined": ND}, sites=BREAST),
            Src(("ihc_bmk",), "specify_tumor_cell_percent_positive", number=True, sites=BREAST)),
           Rows("er", sites=BREAST), _n("er", "er-?α", "er-?alfa", "er-?alpha", r"estrogen\w*", r"estrogensk\w*"),
           numcat=er_breast),
    Marker("pr_breast", "PR (dojka)", "Dojka", POS_NEG, frozenset({"pos"}),
           (Src(("breast_bmk", "breast_dcis"), "progesterone_receptor_status", _PN),
            Src(("breast_invasive_res",), "pr", _PN),
            Src(("ihc_bmk",), "interpretation_5", _PN, sites=BREAST)),
           Rows("binary", sites=BREAST), _n("pr", "pgr", r"progesteron\w*")),
    Marker("her2_breast", "HER2 (dojka)", "Dojka", HER2_CATS, frozenset({"3+"}),
           (Src(("breast_bmk",), "her2_by_immunohistochemistry_status", _HER2_BMK),
            Src(("breast_invasive_res",), "her2_ihc", _HER2_RES),
            Src(("ihc_bmk",), "score", _HER2_IHC_BMK, sites=BREAST)),
           Rows("her2score", sites=BREAST), names="her2",
           note="HER2 skor iz protokola; iz reda „Imunofenotip” samo HER2 skor upisan uz red (dojka). „0 (bez podele)”: "
                "šablon IHH biomarkera ne razlikuje 0 i ultranizak.", positive_label="3+"),
    Marker("her2_ish_breast", "HER2 ISH (dojka)", "Dojka", POS_NEG, frozenset({"pos"}),
           (Src(("breast_bmk",), "ratio_less_than_2_0_and_less_than_4_0_he", _ISH),
            Src(("breast_invasive_res",), "her2_ish", {"negative": "neg", "positive": "pos", "cnd": ND})),
           hidden=True),
    Marker("her2_status_breast", "HER2 kategorije (dojka: low, ultralow, pozitivan)", "Dojka",
           (("positive", "HER2-pozitivan (3+ ili 2+/ISH+)"), ("low", "HER2-low (1+ ili 2+/ISH−)"),
            ("ultralow", "HER2-ultralow (0 ultranizak)"), ("null", "HER2 0 (bez bojenja)"),
            ("zero_unsplit", "HER2 0 (bez podele)"), ("2plus_noish", "2+ bez ISH rezultata"), (ND, ND_LABEL)),
           frozenset({"low"}), derived="her2_status", positive_label="HER2-low",
           note="Izvedeno iz HER2 (dojka) i HER2 ISH istog slučaja. Stopa = udeo HER2-low."),
    Marker("ki67_breast", "Ki-67 (dojka), raspodela po 5 %", "Dojka", BANDS5,
           sources=(Src(("breast_bmk",), "ki_67_proliferative_index", number=True),
                    Src(("breast_invasive_res",), "ki67", {"cnd": ND}, number=True),
                    Src(("ihc_bmk",), "specify_tumor_cell_percent_positive_3", number=True, sites=BREAST)),
           rows=Rows("num", sites=BREAST), names=_n(r"ki-?67", r"mib-?1"), numcat=band5),
    # ---- HER2 other sites
    Marker("her2_gastric", "HER2 (želudac i jednjak)", "GIT",
           (("0", "0"), ("1+", "1+"), ("2+", "2+"), ("3+", "3+"), (ND, ND_LABEL)), frozenset({"3+"}),
           (Src(("cp_gastric_her2biomarker17_1001",), "her2",
                {"negative": "0", "negative_2": "1+", "equivocal": "2+", "positive": "3+", "cannot_be_determined": ND}),
            Src(("ihc_bmk",), "score", {"0": "0", "1": "1+", "2": "2+", "3": "3+"}, sites=GASTRIC)),
           positive_label="3+", note="Samo iz protokola (red „Imunofenotip” nema HER2 skor van dojke)."),
    Marker("her2_other", "HER2 (ostala sedišta)", "Ostalo",
           (("0", "Skor 0"), ("1+", "Skor 1+"), ("2+", "Skor 2+"), ("3+", "Skor 3+"),
            ("pos", "Pozitivan (red IHH, bez skora)"), ("neg", "Negativan (red IHH, bez skora)"), (ND, ND_LABEL)),
           frozenset({"3+", "pos"}),
           (Src(("ihc_bmk",), "score", {"0": "0", "1": "1+", "2": "2+", "3": "3+"}, not_sites=BREAST + "|" + GASTRIC),),
           Rows("binary", not_sites=BREAST + "|" + GASTRIC), names="her2"),
    # ---- MMR
    _mmr("mlh1"), _mmr("pms2"), _mmr("msh2"), _mmr("msh6"),
    Marker("mmr_any", "MMR zajedno (gubitak bilo kog proteina)", "MMR",
           (("dmmr", "Gubitak bar jednog (dMMR)"), ("pmmr", "Sva četiri očuvana (pMMR)"),
            ("incomplete", "Nepotpuno (nisu sva četiri)"), (ND, ND_LABEL)),
           frozenset({"dmmr"}), derived="mmr_any", positive_label="dMMR",
           note="Izvedeno iz MLH1, PMS2, MSH2, MSH6 istog slučaja. Stopa = udeo dMMR među slučajevima sa sva četiri ili sa gubitkom."),
    # ---- endometrium, ovary, vulva
    Marker("er_endometrium", "ER (endometrijum)", "Ginekologija", POS_NEG, frozenset({"pos"}),
           (Src(("gynecologic_bmk",), "estrogen_receptor_status", _PN, sites=ENDOMETRIUM),),
           Rows("binary", sites=ENDOMETRIUM), _n("er", "er-?α", "er-?alfa", "er-?alpha", r"estrogen\w*", r"estrogensk\w*")),
    Marker("pr_endometrium", "PR (endometrijum)", "Ginekologija", POS_NEG, frozenset({"pos"}),
           (Src(("gynecologic_bmk",), "progesterone_receptor_status", _PN, sites=ENDOMETRIUM),),
           Rows("binary", sites=ENDOMETRIUM), _n("pr", "pgr", r"progesteron\w*")),
    Marker("p53_gyn", "p53 (endometrijum, jajnik, vulva)", "Ginekologija",
           (("aberrant", "Aberantan (mutacioni obrazac)"), ("subclonal", "Subklonalno aberantan"),
            ("wt", "Divlji tip (normalan obrazac)"), (ND, ND_LABEL)),
           frozenset({"aberrant", "subclonal"}),
           (Src(("uterus", "ovary_ft_perit", "vulva"), "p53_immunohistochemistry", _P53),
            Src(("gynecologic_bmk",), "p53_status", _P53, sites=GYN_P53)),
           note="Samo iz protokola: red „Imunofenotip” (pozitivan/negativan) ne razlikuje divlji tip od aberantnog.",
           positive_label="aberantnih"),
    Marker("fra", "FRα (folatni receptor alfa)", "Ginekologija", THRESH_CATS, frozenset({"pos"}),
           (Src(("gynecologic_bmk",), "folate_receptor_alpha_status", {"positive": "pos", "negative": "neg",
                                                                        "cannot_be_evaluated": ND}),),
           Rows("threshold", pct=75, strong=("jak", "umeren")),
           _n("fr-?α", "fr-?alfa", "fr-?alpha", "fra", "folr1", r"folat\w*(\s+receptor\w*)?", r"folate\s+receptor\w*"),
           note="Prag iz reda IHH: ≥ 75 % ćelija umerenog ili jakog intenziteta."),
    # ---- p16
    Marker("p16", "p16 (orofarinks, nazofarinks, cerviks, vulva, vagina, penis)", "Glava i vrat / ginekologija",
           (("pos", "Pozitivan"), ("equivocal", "Granično"), ("neg", "Negativan"), (ND, ND_LABEL)), frozenset({"pos"}),
           (Src(("hn_bmk", "hn_hpv_assoc_oropharynx_res", "hn_hpv_ind_oropharynx_hypopharynx"),
                "p16_ihc_as_a_surrogate_for_transcription",
                {"positive": "pos", "negative": "neg", "equivocal": "equivocal", "cannot_be_determined": ND}),
            Src(("hn_nasopharynx_res",), "p16_ihc",
                {"positive": "pos", "negative": "neg", "equivocal": "equivocal", "cannot_be_determined": ND}),
            Src(("cervix", "cervix_bx", "penis", "vulva", "vagina"), "p16_immunohistochemistry", _PN),
            Src(("nt_cervix_bx",), "p16", {"block": "pos", "negative": "neg"})),
           Rows("binary", sites=OROPHARYNX_VULVA), _n("p16", r"p16ink4a?")),
    # ---- lung and other predictive
    Marker("pdl1_tps", "PD-L1 TPS", "Pluća i drugi", TPS_CATS, frozenset({"1-49", ">=50", "pos_nonum"}),
           tuple([Src(("lung_bmk",), it, {"positive": "pos_nonum", "negative": "neg_nonum", "cannot_be_determined": ND})
                  for it in _PD_L1_LUNG]
                 + [Src(("lung_bmk",), it, number=True) for it in _TPS_LUNG]
                 + [Src(("ihc_bmk",), "interpretation",
                        {"positive": "pos_nonum", "negative": "neg_nonum", "cannot_be_determined": ND}),
                    Src(("ihc_bmk",), "specify_percentage_of_tumor_cells_with_s", number=True)]),
           Rows("tps"), _n("pd-?l1", "22c3", "sp263", "sp142", "28-8"), numcat=tps_band,
           note="Po tipu tumora: izaberite sedište / protokol. Iz reda IHH procenat ćelija se čita kao TPS."),
    Marker("pdl1_cps", "PD-L1 CPS", "Pluća i drugi", CPS_CATS, frozenset({"1-9", ">=10", "pos_nonum"}),
           tuple([Src(("lung_bmk",), it, number=True) for it in _CPS_LUNG]
                 + [Src(("ihc_bmk",), "item", number=True),
                    Src(("gynecologic_bmk",), "pd_l1_status", {"combined_positive_score_pd_l1": "pos_nonum",
                                                               "combined_positive_score_no_pd": "<1",
                                                               "cannot_be_determined": ND})]),
           numcat=cps_band, note="Samo iz protokola (CPS se ne može izvesti iz reda IHH)."),
    Marker("alk", "ALK", "Pluća i drugi", POS_NEG, frozenset({"pos"}),
           (Src(("lung_bmk",), "alk_immunohistochemistry", _PN),), Rows("binary"), _n("alk", "d5f3", "5a4", "alk1")),
    Marker("ros1", "ROS1", "Pluća i drugi", POS_NEG, frozenset({"pos"}),
           (Src(("lung_bmk",), "ros1_by_immunohistochemistry", _PN),), Rows("binary"), _n("ros-?1")),
    Marker("pantrk", "pan-TRK", "Pluća i drugi", POS_NEG, frozenset({"pos"}),
           (Src(("lung_bmk",), "ntrk_by_immunohistochemistry", _PN),), Rows("binary"),
           _n("pan-?trk", "trk", "ntrk", "epr17341")),
    Marker("braf", "BRAF V600E (IHH)", "Pluća i drugi", POS_NEG, frozenset({"pos"}),
           (Src(("colorectal_bmk",), "braf_cytoplasmic_expression", _PN),), Rows("binary"),
           _n("braf", r"braf\s*v600e", "ve1", "v600e")),
    Marker("cmet", "c-MET", "Pluća i drugi",
           (("pos", "Visok (≥ 50 % jakog intenziteta)"), ("mid", "Srednji (25–49 % jakog intenziteta)"),
            ("below", "Pozitivan ispod praga"), ("neg", "Negativan"), (ND, "Ne može se odrediti / bez procenta")),
           frozenset({"pos", "mid"}), rows=Rows("threshold", pct=50, mid=25, strong=("jak",)),
           names=_n("c-?met", "met", "sp44"), note="Samo iz reda IHH (nema polja u protokolima)."),
    Marker("claudin", "Claudin 18.2", "GIT", THRESH_CATS, frozenset({"pos"}),
           rows=Rows("threshold", pct=75, strong=("jak", "umeren")), names=_n(r"claudin[\s-]*18(\.2)?", r"cldn[\s-]*18(\.2)?", "43-14a"),
           note="Samo iz reda IHH: ≥ 75 % ćelija umerenog ili jakog membranskog bojenja."),
    Marker("sstr2", "SSTR2", "NET", POS_NEG, frozenset({"pos"}), rows=Rows("binary"),
           names=_n("sstr-?2a?", r"somatostatin\w*(\s+receptor\w*)?(\s*2)?"), note="Samo iz reda IHH."),
    Marker("ki67_net", "Ki-67 (NET), raspodela po 5 %", "NET", BANDS5,
           sources=tuple(Src((p,), _NET_ITEM, number=True) for p in _NET_KI67),
           rows=Rows("num", sites=NET), names=_n(r"ki-?67", r"mib-?1"), numcat=band5),
    Marker("ki67_net_grade", "Ki-67 (NET), gradus", "NET",
           (("G1", "G1 (< 3 %)"), ("G2", "G2 (3–20 %)"), ("G3", "G3 (> 20 %)"), (ND, ND_LABEL)), frozenset({"G3"}),
           tuple(Src((p,), _NET_ITEM, _NET_GRADE, number=True) for p in _NET_KI67),
           Rows("num", sites=NET), _n(r"ki-?67", r"mib-?1"), numcat=net_grade, positive_label="G3"),
    # ---- lymphoma
    Marker("cd20", "CD20", "Limfomi", POS_NEG, frozenset({"pos"}), rows=Rows("binary"), names=_n("cd20", "l26"),
           note="Samo iz reda IHH."),
    Marker("cd30", "CD30", "Limfomi", POS_NEG, frozenset({"pos"}),
           (Src(("exgonad_gct", "exgonad_gct_bx"), "cd30_ihc", _PN),), Rows("binary"), _n("cd30", "ber-?h2")),
    Marker("ki67_lymphoma", "Ki-67 (limfomi), raspodela po 5 %", "Limfomi", BANDS5,
           rows=Rows("num", sites=LYMPHOMA), names=_n(r"ki-?67", r"mib-?1"), numcat=band5, note="Samo iz reda IHH."),
    Marker("myc_dlbcl", "MYC (limfomi)", "Limfomi", (), rows=Rows("num", sites=LYMPHOMA), names=_n("c-?myc", "myc"),
           numcat=as_is, hidden=True),
    Marker("bcl2_dlbcl", "BCL2 (limfomi)", "Limfomi", (), rows=Rows("num", sites=LYMPHOMA), names=_n("bcl-?2"),
           numcat=as_is, hidden=True),
    Marker("double_expressor", "MYC + BCL2 (DLBCL, dvostruki eksprimer)", "Limfomi",
           (("de", "Dvostruki eksprimer (MYC ≥ 40 %, BCL2 ≥ 50 %)"), ("not_de", "Nije dvostruki eksprimer"),
            (ND, "Ne može se odrediti (nedostaje procenat)")), frozenset({"de"}), derived="double",
           positive_label="dvostrukih", note="Samo iz redova IHH (MYC i BCL2 na istom slučaju)."),
    # ---- CNS and loss markers
    Marker("idh1", "IDH1 R132H", "CNS", POS_NEG, frozenset({"pos"}), rows=Rows("binary"),
           names=_n(r"idh-?1(\s*r132h)?", "r132h", "h09"), note="Samo iz reda IHH."),
    Marker("h3k27m", "H3 K27M", "CNS", POS_NEG, frozenset({"pos"}), rows=Rows("binary"),
           names=_n(r"h3\s*-?\s*k27-?m", "k27m", r"h3\.3\s*k27m"), note="Samo iz reda IHH."),
    Marker("atrx", "ATRX", "CNS", LOSS, frozenset({"loss", "subclonal"}),
           (Src(("paragang_pheochrom", "pituitary_net"), "atrx", _LOSS),), Rows("loss"), _n("atrx"),
           positive_label="sa gubitkom"),
    Marker("bap1", "BAP1", "Ostalo", LOSS, frozenset({"loss", "subclonal"}),
           (Src(("uvea_mel",), "bap1_result_by_immunohistochemistry", _LOSS),), Rows("loss"), _n("bap-?1"),
           positive_label="sa gubitkom"),
    Marker("sdhb", "SDHB", "Ostalo", LOSS, frozenset({"loss", "subclonal"}),
           (Src(("gist", "gist_bmk", "gist_bx", "paragang_pheochrom"), "sdhb", _LOSS),
            Src(("hn_bmk",), "sdhb_ihc", _LOSS)), Rows("loss"), _n("sdhb"), positive_label="sa gubitkom"),
    Marker("ini1", "INI1 (SMARCB1)", "Ostalo", LOSS, frozenset({"loss", "subclonal"}),
           (Src(("hn_bmk",), "ini1_ihc", _LOSS),), Rows("loss"), _n("ini-?1", "smarcb1", "baf47"),
           positive_label="sa gubitkom"),
)
BY_KEY = {m.key: m for m in MARKERS}
SHOWN = tuple(m for m in MARKERS if not m.hidden)


# ---------------------------------------------------------------- settings
def settings(conn) -> dict[str, dict]:
    """{marker key: {"enabled", "low", "high", "aliases"}} for every shown marker (defaults where nothing is set)."""
    out = {m.key: {"enabled": True, "low": None, "high": None, "aliases": ""} for m in SHOWN}
    try:
        rows = conn.execute("SELECT marker, enabled, low, high, aliases FROM positivity_settings").fetchall()
    except Exception:                    # an old database before create() ran: defaults
        rows = []
    for r in rows:
        if r[0] in out:
            out[r[0]] = {"enabled": bool(r[1]), "low": r[2], "high": r[3], "aliases": r[4] or ""}
    return out


class SettingsError(Exception):
    pass


def _range_value(v):
    if v in (None, ""):
        return None
    try:
        f = float(str(v).replace(",", ".").rstrip("%").strip())
    except ValueError:
        raise SettingsError(f"Očekivani opseg: „{v}” nije broj.")
    if not 0 <= f <= 100:
        raise SettingsError("Očekivani opseg je od 0 do 100.")
    return f


def save_settings(conn, values: dict, user=None) -> None:
    """values: {marker key: {"enabled", "low", "high", "aliases"}}. Only the Administrator."""
    if user is not None and getattr(user, "role", None) != "admin":
        raise SettingsError("Podešavanja stopa pozitivnosti menja samo administrator.")
    rows = []
    for key, v in values.items():
        if key not in BY_KEY or BY_KEY[key].hidden:
            continue
        low, high = _range_value(v.get("low")), _range_value(v.get("high"))
        if low is not None and high is not None and low > high:
            raise SettingsError(f"{BY_KEY[key].label}: donja granica je veća od gornje.")
        aliases = ", ".join(a.strip() for a in str(v.get("aliases") or "").split(",") if a.strip())[:300]
        rows.append((key, 1 if v.get("enabled", True) else 0, low, high, aliases or None,
                     getattr(user, "username", None), datetime.now().isoformat(timespec="seconds")))
    with conn:
        conn.executemany(
            "INSERT INTO positivity_settings (marker, enabled, low, high, aliases, set_by, set_at) VALUES (?,?,?,?,?,?,?)"
            " ON CONFLICT(marker) DO UPDATE SET enabled=excluded.enabled, low=excluded.low, high=excluded.high,"
            " aliases=excluded.aliases, set_by=excluded.set_by, set_at=excluded.set_at", rows)


# ---------------------------------------------------------------- reading the results
@dataclass
class Fact:
    case_id: int
    marker: str
    cat: object                 # category code (or the number itself for hidden percent markers)
    day: str                    # YYYY-MM-DD
    protocol: str               # the case's protocol
    source: str                 # "p" protocol | "i" IHC row
    num: float | None = None
    rank: float = 0.0           # IHC rows: which row of a case tells most


def _match(pattern: str | None, protocol_id: str) -> bool:
    return pattern is None or re.search(pattern, protocol_id or "") is not None


def _site_ok(spec, protocol_id: str) -> bool:
    return _match(spec.sites, protocol_id) and not (spec.not_sites and _match(spec.not_sites, protocol_id))


def _day(iso) -> str:
    return str(iso or "")[:10]


CHUNK = 500


def _chunks(ids) -> list[list[int]]:
    ids = sorted(ids)
    return [ids[i:i + CHUNK] for i in range(0, len(ids), CHUNK)]


def _protocol_facts(conn, ids=None) -> list[Fact]:
    index: dict[tuple, list[tuple[Marker, Src]]] = {}
    for m in MARKERS:
        for s in m.sources:
            for p in s.protocols:
                index.setdefault((p, s.item), []).append((m, s))
    if not index:
        return []
    items = sorted({k[1] for k in index})
    q_added = ("SELECT case_id, protocol_id, MIN(created_at) FROM addenda WHERE protocol_id IS NOT NULL{} GROUP BY 1, 2")
    q = ("SELECT c.id, c.protocol_id AS cp, c.finalized_at, v.protocol_id AS vp, v.item_id, v.code, v.num, v.text"
         " FROM case_values v JOIN cases c ON c.id = v.case_id WHERE c.status = 'final' AND v.item_id IN ("
         + ",".join("?" * len(items)) + "){}")
    if ids is None:
        added = {(r[0], r[1]): r[2] for r in conn.execute(q_added.format(""))}
        rows = list(conn.execute(q.format(""), items))
    else:
        added, rows = {}, []
        for part in _chunks(ids):
            marks = ",".join("?" * len(part))
            added.update({(r[0], r[1]): r[2] for r in conn.execute(
                q_added.format(f" AND case_id IN ({marks})"), part)})
            rows += conn.execute(q.format(f" AND v.case_id IN ({marks})"), items + part).fetchall()
    out = []
    for r in rows:
        for m, s in index.get((r[3], r[4]), ()):
            if not _site_ok(s, r[1]):
                continue
            num = None
            if s.number:
                num = r[6] if r[6] is not None else number_in(r[7]) if r[5] is None else None
            if num is not None and m.numcat is not None:
                cat = m.numcat(num)
            else:
                cat = s.cats.get(r[5])
            if cat is None:
                continue
            day = _day(added.get((r[0], r[3])) if r[3] != r[1] and (r[0], r[3]) in added else r[2])
            out.append(Fact(r[0], m.key, cat, day, r[1], "p", num))
    return out


def _names(m: Marker, extra: str) -> object:
    pats = []
    if m.names == "her2":
        pats.append(IHC.HER2_NAME)
    elif m.names:
        pats.append(re.compile(m.names, re.I))
    names = {a.strip().casefold() for a in (extra or "").split(",") if a.strip()}
    return lambda name: bool(name) and (any(p.search(name) for p in pats) or name.strip().casefold() in names)


def _row_cat(m: Marker, row: dict):
    """(category, number, rank) of one IHC row for the marker; None when the row says nothing for it."""
    rule = m.rows.rule
    group = IHC.group_of(row.get("result"))
    pct = row.get("percent")
    if rule == "her2score":
        score = row.get("her2_score")
        cat = {"0": "0", "ultralow": "ultralow", "1+": "1+", "2+": "2+", "3+": "3+"}.get(score)
        return (cat, None, ["0", "ultralow", "1+", "2+", "3+"].index(cat)) if cat else None
    if group is None:
        return None
    if group == "uninterpretable":
        return ND, None, -1
    if rule == "binary":
        return ("pos", None, 2) if group in ("positive", "partial") else ("neg", None, 0)
    if rule == "loss":
        cat = {"negative": "loss", "partial": "subclonal", "positive": "intact"}[group]
        return cat, None, {"loss": 3, "subclonal": 2, "intact": 1}[cat]
    if rule in ("num", "er", "tps"):
        if group == "negative":
            v = 0.0
        elif pct:
            v = float(pct)
        else:                             # positive without a percent
            if rule == "er":
                return "pos", None, 50
            if rule == "tps":
                return "pos_nonum", None, 50
            return None
        return m.numcat(v), v, v
    if rule == "threshold":
        if group == "negative":
            return "neg", 0.0, 0
        if not pct:
            return ND, None, -1
        strong = row.get("intensity") in m.rows.strong
        if strong and pct >= m.rows.pct:
            return "pos", float(pct), 300 + pct
        if strong and m.rows.mid and pct >= m.rows.mid:
            return "mid", float(pct), 200 + pct
        return "below", float(pct), 100 + pct
    return None


def _ihc_rows(conn, ids=None):
    """(case_id, case protocol, day, row) of every result row of signed cases and of signed addenda (only of the
    cases `ids` when given)."""
    q_cases = ("SELECT id, protocol_id, finalized_at, answers FROM cases WHERE status = 'final'"
               " AND instr(answers, '\"_ihc\"') > 0{}")
    q_addenda = ("SELECT a.case_id, c.protocol_id, a.created_at, a.answers FROM addenda a"
                 " JOIN cases c ON c.id = a.case_id WHERE a.answers IS NOT NULL"
                 " AND instr(a.answers, '\"_ihc\"') > 0{}")
    parts = [None] if ids is None else _chunks(ids)
    for part in parts:
        where = "" if part is None else f" AND id IN ({','.join('?' * len(part))})"
        for c in conn.execute(q_cases.format(where), part or ()):
            yield from _rows_of(c[0], c[1], c[2], c[3])
    for part in parts:
        where = "" if part is None else f" AND a.case_id IN ({','.join('?' * len(part))})"
        for a in conn.execute(q_addenda.format(where), part or ()):
            yield from _rows_of(a[0], a[1], a[2], a[3])


def _rows_of(case_id, protocol_id, at, blob):
    try:
        answers = json.loads(blob or "{}")
    except ValueError:
        return
    value = answers.get(IHC_KEY) if isinstance(answers, dict) else None
    for row in IHC.rows_of(value):
        if row.get("result") and IHC.complete(row) or row.get("her2_score"):
            yield case_id, protocol_id, _day(at), row


def _row_facts(conn, conf: dict, ids=None) -> list[Fact]:
    with_rows = [m for m in MARKERS if m.rows is not None]
    matchers = {m.key: _names(m, conf.get(m.key, {}).get("aliases", "")) for m in with_rows}
    out = []
    for case_id, protocol_id, day, row in _ihc_rows(conn, ids):
        name = row.get("antibody") or ""
        for m in with_rows:
            if not _site_ok(m.rows, protocol_id) or not matchers[m.key](name):
                continue
            got = _row_cat(m, row)
            if got is None:
                continue
            out.append(Fact(case_id, m.key, got[0], day, protocol_id, "i", got[1], got[2]))
    return out


def _pick(facts: list[Fact]) -> Fact:
    """One result of a case for a marker: a protocol answer wins (one with a number before one without, then the
    latest); else the IHC row that tells most."""
    proto = [f for f in facts if f.source == "p"]
    if proto:
        return max(proto, key=lambda f: (f.cat != ND, f.num is not None, f.day))
    return max(facts, key=lambda f: (f.rank, f.day))


def _facts_by_case(conn, conf: dict, ids=None) -> dict[int, list[Fact]]:
    by_case: dict[int, list[Fact]] = {}
    for f in _protocol_facts(conn, ids) + _row_facts(conn, conf, ids):
        by_case.setdefault(f.case_id, []).append(f)
    return by_case


def _put(out: dict[str, dict[int, Fact]], cid: int, facts: list[Fact]) -> None:
    grouped: dict[str, list[Fact]] = {}
    for f in facts:
        grouped.setdefault(f.marker, []).append(f)
    for key, fs in grouped.items():
        out[key][cid] = _pick(fs)


def _build(by_case: dict[int, list[Fact]]) -> dict[str, dict[int, Fact]]:
    out: dict[str, dict[int, Fact]] = {m.key: {} for m in MARKERS}
    for cid, facts in by_case.items():
        _put(out, cid, facts)
    _derive(out)
    return out


@dataclass
class _Memory:
    conf: dict
    seq: int
    by_case: dict
    out: dict


_MEMORY: dict[tuple, _Memory] = {}
_MEMORY_LOCK = threading.Lock()
_MEMORY_MAX = 4                     # databases kept in memory at once (the department's, an import's source …)


def _memory_key(conn) -> tuple[tuple, int] | None:
    """((file, token) of the database, its newest change number), or None when it has no change table (then every reading is whole)."""
    try:
        tok = conn.execute("SELECT value FROM settings WHERE key=?", (TOKEN_KEY,)).fetchone()
        top = conn.execute("SELECT MAX(seq) FROM positivity_changes").fetchone()
        path = next((r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main"), "")
    except storage.Errors:
        return None
    if not tok:
        return None
    return (path or "", tok[0]), (top[0] or 0)


def _copy(out: dict[str, dict[int, Fact]]) -> dict[str, dict[int, Fact]]:
    return {k: dict(v) for k, v in out.items()}


def results(conn, conf: dict | None = None, case_ids=None) -> dict[str, dict[int, Fact]]:
    """{marker key: {case_id: Fact}} of every signed case (only of `case_ids` when given), combined markers
    included. PO1: a whole reading is kept in memory per database; a later call re-reads only the signed cases
    noted in positivity_changes since then (or everything after a change of the settings)."""
    conf = conf if conf is not None else settings(conn)
    if case_ids is not None:
        return _build(_facts_by_case(conn, conf, set(case_ids)))
    got = _memory_key(conn)
    if got is None:
        return _build(_facts_by_case(conn, conf))
    key, top = got
    with _MEMORY_LOCK:
        mem = _MEMORY.get(key)
        if mem is None or mem.conf != conf or top < mem.seq:
            by_case = _facts_by_case(conn, conf)
            mem = _Memory(copy.deepcopy(conf), top, by_case, _build(by_case))
            _MEMORY.pop(key, None)
            while len(_MEMORY) >= _MEMORY_MAX:
                _MEMORY.pop(next(iter(_MEMORY)))
            _MEMORY[key] = mem
        elif top > mem.seq:
            changed = {r[0] for r in conn.execute("SELECT case_id FROM positivity_changes WHERE seq > ?", (mem.seq,))}
            fresh = _facts_by_case(conn, conf, changed)
            for cid in changed:
                for v in mem.out.values():
                    v.pop(cid, None)
                mem.by_case.pop(cid, None)
                if cid in fresh:
                    mem.by_case[cid] = fresh[cid]
                    _put(mem.out, cid, fresh[cid])
            _derive(mem.out, changed)
            mem.seq = top
        return _copy(mem.out)


def _derive(out: dict[str, dict[int, Fact]], only=None) -> None:
    """The combined markers; of the cases `only` when given (their old combined results already taken out)."""
    def chosen(cids):
        return cids if only is None else cids & set(only)
    # MMR together
    proteins = ("mlh1", "pms2", "msh2", "msh6")
    for cid in chosen(set().union(*(out[p].keys() for p in proteins))):
        fs = [out[p].get(cid) for p in proteins]
        got = [f for f in fs if f is not None]
        cats = [f.cat for f in got]
        if any(c in ("loss", "subclonal") for c in cats):
            cat = "dmmr"
        elif len(got) == 4 and all(c == "intact" for c in cats):
            cat = "pmmr"
        elif all(c == ND for c in cats):
            cat = ND
        else:
            cat = "incomplete"
        f0 = max(got, key=lambda f: f.day)
        out["mmr_any"][cid] = Fact(cid, "mmr_any", cat, f0.day, f0.protocol, f0.source)
    # HER2 categories of the breast
    for cid in chosen(set(out["her2_breast"])):
        f = out["her2_breast"][cid]
        ish = out["her2_ish_breast"].get(cid)
        ish_cat = ish.cat if ish else None
        cat = {"3+": "positive", "1+": "low", "ultralow": "ultralow", "0": "null", "0x": "zero_unsplit",
               ND: ND}.get(f.cat)
        if f.cat == "2+":
            cat = "positive" if ish_cat == "pos" else "low" if ish_cat == "neg" else "2plus_noish"
        if cat is None:
            continue
        day = max(f.day, ish.day) if ish and ish_cat in ("pos", "neg") else f.day
        out["her2_status_breast"][cid] = Fact(cid, "her2_status_breast", cat, day, f.protocol, f.source)
    # MYC + BCL2
    for cid in chosen(set(out["myc_dlbcl"]) | set(out["bcl2_dlbcl"])):
        myc, bcl2 = out["myc_dlbcl"].get(cid), out["bcl2_dlbcl"].get(cid)
        if myc is None or bcl2 is None:
            continue
        if myc.cat == ND or bcl2.cat == ND:
            cat = ND
        else:
            cat = "de" if myc.num >= 40 and bcl2.num >= 50 else "not_de"
        f0 = max((myc, bcl2), key=lambda f: f.day)
        out["double_expressor"][cid] = Fact(cid, "double_expressor", cat, f0.day, f0.protocol, "i")


# ---------------------------------------------------------------- periods
PERIODS = (("month", "Mesec"), ("quarter", "Kvartal"), ("year", "Godina"), ("custom", "Prilagođeno"))
MONTHS = ("januar", "februar", "mart", "april", "maj", "jun", "jul", "avgust", "septembar", "oktobar", "novembar",
          "decembar")


@dataclass(frozen=True)
class Period:
    start: date
    end: date                  # inclusive
    label: str

    def has(self, day: str) -> bool:
        return self.start.isoformat() <= day <= self.end.isoformat()


def period_of(kind: str, year: int, part: int = 1) -> Period:
    """part: the month (1-12) or the quarter (1-4)."""
    if kind == "month":
        start = date(year, part, 1)
        end = (date(year + (part == 12), part % 12 + 1, 1)) - timedelta(days=1)
        return Period(start, end, f"{MONTHS[part - 1]} {year}.")
    if kind == "quarter":
        start = date(year, 3 * part - 2, 1)
        end = date(year + (part == 4), (3 * part) % 12 + 1, 1) - timedelta(days=1)
        return Period(start, end, f"{part}. kvartal {year}.")
    return Period(date(year, 1, 1), date(year, 12, 31), f"{year}.")


def custom_period(start: date, end: date) -> Period:
    if end < start:
        start, end = end, start
    return Period(start, end, f"{start:%d.%m.%Y.} – {end:%d.%m.%Y.}")


def previous(kind: str, p: Period, n: int) -> list[Period]:
    """The n periods of the kind that end with p (oldest first), for the trend. custom: equal lengths back."""
    out = [p]
    for _ in range(n - 1):
        cur = out[0]
        if kind == "month":
            prev = cur.start - timedelta(days=1)
            out.insert(0, period_of("month", prev.year, prev.month))
        elif kind == "quarter":
            prev = cur.start - timedelta(days=1)
            out.insert(0, period_of("quarter", prev.year, (prev.month - 1) // 3 + 1))
        elif kind == "year":
            out.insert(0, period_of("year", cur.start.year - 1))
        else:
            length = (cur.end - cur.start).days + 1
            end = cur.start - timedelta(days=1)
            out.insert(0, custom_period(end - timedelta(days=length - 1), end))
    return out


def short_label(kind: str, p: Period) -> str:
    if kind == "month":
        return f"{p.start.month:02d}/{p.start.year % 100:02d}"
    if kind == "quarter":
        return f"Q{(p.start.month - 1) // 3 + 1}/{p.start.year % 100:02d}"
    if kind == "year":
        return str(p.start.year)
    return f"{p.start:%d.%m.}–{p.end:%d.%m.%y}"


# ---------------------------------------------------------------- sites
def site_ok(site: str | None, protocol_id: str, protocols: dict) -> bool:
    """site: None (all) | "cat:<category>" | "p:<protocol id>"."""
    if not site:
        return True
    if site.startswith("p:"):
        return protocol_id == site[2:]
    if site.startswith("cat:"):
        p = protocols.get(protocol_id)
        return p is not None and getattr(p, "category", None) == site[4:]
    return True


# ---------------------------------------------------------------- the numbers
@dataclass
class Stat:
    marker: Marker
    n: int = 0                      # results (one per case)
    evaluable: int = 0              # without „ne može se odrediti”
    positive: int = 0
    cats: list = field(default_factory=list)      # [(code, label, n, % of evaluable)]
    rate: float | None = None       # % positive of evaluable (categorical markers)
    median: float | None = None     # numbers (Ki-67 distributions)
    low: float | None = None
    high: float | None = None
    flag: str | None = None         # "low" | "high": the headline is outside the expected range

    @property
    def headline(self) -> float | None:
        return self.median if self.marker.numeric else self.rate


def stat(m: Marker, facts: dict[int, Fact], period: Period, site: str | None, protocols: dict,
         conf: dict | None = None) -> Stat:
    chosen = [f for f in facts.values() if period.has(f.day) and site_ok(site, f.protocol, protocols)]
    s = Stat(m, n=len(chosen))
    counts: dict = {}
    for f in chosen:
        counts[f.cat] = counts.get(f.cat, 0) + 1
    s.evaluable = sum(v for k, v in counts.items() if k != ND)
    s.positive = sum(v for k, v in counts.items() if k in m.positive)
    for code, label in m.cats:
        k = counts.get(code, 0)
        base = s.n if code == ND else s.evaluable
        s.cats.append((code, label, k, round(100 * k / base, 1) if base else None))
    if m.positive and s.evaluable:
        s.rate = round(100 * s.positive / s.evaluable, 1)
    if m.numeric:
        nums = [f.num for f in chosen if f.num is not None]
        s.median = round(statistics.median(nums), 1) if nums else None
    c = (conf or {}).get(m.key) or {}
    s.low, s.high = c.get("low"), c.get("high")
    h = s.headline
    if h is not None and s.evaluable:
        if s.low is not None and h < s.low:
            s.flag = "low"
        elif s.high is not None and h > s.high:
            s.flag = "high"
    return s


def enabled_markers(conf: dict) -> list[Marker]:
    return [m for m in SHOWN if conf.get(m.key, {}).get("enabled", True)]


def trend(m: Marker, facts: dict[int, Fact], kind: str, period: Period, site: str | None, protocols: dict,
          conf: dict | None = None, n: int = 12) -> list[tuple[Period, Stat]]:
    return [(p, stat(m, facts, p, site, protocols, conf)) for p in previous(kind, period, n)]


def sites_with_results(res: dict[str, dict[int, Fact]], protocols: dict) -> list[tuple[str, str]]:
    """[(site key, label)] of the categories and protocols that have at least one result: category, then its
    protocols indented."""
    used = {f.protocol for facts in res.values() for f in facts.values()}
    by_cat: dict[str, list[str]] = {}
    for pid in used:
        p = protocols.get(pid)
        by_cat.setdefault(getattr(p, "category", None) or "Ostalo", []).append(pid)
    out = []
    for cat in sorted(by_cat):
        out.append((f"cat:{cat}", cat))
        for pid in sorted(by_cat[cat], key=lambda x: getattr(protocols.get(x), "title", x)):
            out.append((f"p:{pid}", "    " + getattr(protocols.get(pid), "title", pid)))
    return out


def headline_text(s: Stat) -> str:
    if s.marker.numeric:
        return f"medijana {s.median:g} %".replace(".", ",") if s.median is not None else "—"
    return f"{s.rate:g} %".replace(".", ",") if s.rate is not None else "—"


def range_text(s: Stat) -> str:
    if s.low is None and s.high is None:
        return ""
    lo = "" if s.low is None else f"{s.low:g}".replace(".", ",")
    hi = "" if s.high is None else f"{s.high:g}".replace(".", ",")
    return f"{lo}–{hi} %"


FLAG_TEXT = {"low": "ispod očekivanog", "high": "iznad očekivanog"}


# ---------------------------------------------------------------- Excel
def export_xlsx(path, conn, protocols: dict, kind: str, period: Period, site: str | None, site_label: str = "",
                n_trend: int = 12) -> None:
    """Three sheets: Pregled (every enabled marker), Kategorije (each category), Trend (the headline per period)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    conf = settings(conn)
    res = results(conn, conf)
    markers = enabled_markers(conf)
    wb = Workbook()
    ws = wb.active
    ws.title = "Pregled"
    xlsx_out.append(ws, [f"Stope pozitivnosti – {period.label}"
                         + (f" – {site_label.strip()}" if site_label else "")])
    ws["A1"].font = Font(bold=True, size=13)
    xlsx_out.append(ws, ["Samo potpisani slučajevi; jedan rezultat po slučaju i markeru."])
    xlsx_out.append(ws)
    xlsx_out.append(ws, ["Marker", "Grupa", "Rezultata", "Ocenjivih", "Pozitivnih / gubitak", "Stopa ili medijana",
                         "Očekivani opseg", "Van opsega"])
    for c in ws[4]:
        c.font = Font(bold=True)
    stats = {m.key: stat(m, res[m.key], period, site, protocols, conf) for m in markers}
    for m in markers:
        s = stats[m.key]
        xlsx_out.append(ws, [m.label, m.group, s.n, s.evaluable, None if m.numeric else s.positive,
                             s.headline, range_text(s) or None, FLAG_TEXT.get(s.flag)])
    ws2 = wb.create_sheet("Kategorije")
    xlsx_out.append(ws2, ["Marker", "Kategorija", "Broj", "% ocenjivih"])
    for c in ws2[1]:
        c.font = Font(bold=True)
    for m in markers:
        for code, label, k, pct in stats[m.key].cats:
            xlsx_out.append(ws2, [m.label, label, k, pct])
    ws3 = wb.create_sheet("Trend")
    periods = previous(kind, period, n_trend)
    xlsx_out.append(ws3, ["Marker"] + [short_label(kind, p) for p in periods])
    for c in ws3[1]:
        c.font = Font(bold=True)
    for m in markers:
        row = [m.label]
        for p in periods:
            row.append(stat(m, res[m.key], p, site, protocols, conf).headline)
        xlsx_out.append(ws3, row)
    for sheet, widths in ((ws, (52, 26, 11, 11, 18, 18, 16, 18)), (ws2, (52, 46, 8, 12)), (ws3, (52,) + (10,) * n_trend)):
        for i, w in enumerate(widths):
            sheet.column_dimensions[chr(65 + i) if i < 26 else "A"].width = w
    xlsx_out.save(wb, path)
