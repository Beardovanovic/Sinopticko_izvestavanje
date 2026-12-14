"""Auto-calculations. Each suggester returns (option_id, explanation) or None.
Suggestions are only shown to the pathologist; they are never applied
automatically."""
from __future__ import annotations

import re


def _num(answers, key):
    try:
        v = answers.get(key)
        return None if v in (None, "") else float(str(v).replace(",", "."))
    except ValueError:
        return None


# ------------------------------------------------------------------ breast

_SCORES = {"s1": 1, "s2": 2, "s3": 3}


def nottingham(a):
    parts = [a.get("tubules"), a.get("pleomorphism"), a.get("mitoses")]
    if "micro" in parts:
        return "micro", "Samo mikroinvazija – ne gradira se"
    if not all(p in _SCORES for p in parts):
        return None
    total = sum(_SCORES[p] for p in parts)
    grade = "g1" if total <= 5 else "g2" if total <= 7 else "g3"
    return grade, f"Zbir skorova {total} (tubuli {_SCORES[parts[0]]} + pleomorfizam {_SCORES[parts[1]]} + mitoze {_SCORES[parts[2]]})"


# CAP Breast Invasive Resection 4.11, Table 1 (NHSBSP/RCPath):
# field diameter (mm) -> (max count for score 1, min count for score 3), per 10 HPF
MITOSIS_TABLE = {
    0.40: (4, 10), 0.41: (4, 10), 0.42: (5, 11), 0.43: (5, 11), 0.44: (5, 12), 0.45: (5, 12),
    0.46: (6, 13), 0.47: (6, 13), 0.48: (6, 14), 0.49: (6, 14), 0.50: (7, 15), 0.51: (7, 15),
    0.52: (7, 16), 0.53: (8, 17), 0.54: (8, 17), 0.55: (8, 18), 0.56: (8, 18), 0.57: (9, 19),
    0.58: (9, 20), 0.59: (9, 20), 0.60: (10, 21), 0.61: (10, 22), 0.62: (11, 23), 0.63: (11, 23),
    0.64: (11, 24), 0.65: (12, 25), 0.66: (12, 25), 0.67: (12, 26), 0.68: (13, 27), 0.69: (13, 28),
}


def mitotic_score(a):
    count, diam = _num(a, "mitotic_count"), _num(a, "field_diameter")
    if count is None or diam is None:
        return None
    key = round(diam, 2)
    if key not in MITOSIS_TABLE:
        return None
    s1_max, s3_min = MITOSIS_TABLE[key]
    score = "s1" if count <= s1_max else "s3" if count >= s3_min else "s2"
    return score, (f"{int(count)} mitoza / 10 HPF, prečnik polja {_fmt(key)} mm "
                   f"(skor 1: ≤ {s1_max}; skor 2: {s1_max + 1}–{s3_min - 1}; skor 3: ≥ {s3_min})")


def er_status(a):
    pct = _num(a, "er_percent")
    if pct is None:
        return None
    if pct < 1:
        return "negative", f"{_fmt(pct)}% pozitivnih ćelija (< 1%)"
    if pct <= 10:
        return "low", f"{_fmt(pct)}% pozitivnih ćelija (1–10%)"
    return "positive", f"{_fmt(pct)}% pozitivnih ćelija (> 10%)"


def pr_status(a):
    pct = _num(a, "pr_percent")
    if pct is None:
        return None
    if pct < 1:
        return "negative", f"{_fmt(pct)}% pozitivnih ćelija (< 1%)"
    return "positive", f"{_fmt(pct)}% pozitivnih ćelija (≥ 1%)"


_INTENSITY = {"none": 0, "weak": 1, "moderate": 2, "strong": 3}
_ALLRED_BAND = {0: "negativan", 2: "negativan", 3: "slabo pozitivan", 4: "slabo pozitivan",
                5: "umereno pozitivan", 6: "umereno pozitivan", 7: "izrazito pozitivan", 8: "izrazito pozitivan"}


def allred_proportion(pct: float) -> int:
    if pct <= 0:
        return 0
    if pct < 1:
        return 1
    if pct <= 10:
        return 2
    if pct <= 33:
        return 3
    if pct <= 66:
        return 4
    return 5


def _allred_parts(a, r):
    pct = _num(a, f"{r}_percent")
    if pct is None:
        return None
    ps = allred_proportion(pct)
    if ps == 0:
        return 0, 0
    is_ = _INTENSITY.get(a.get(f"{r}_intensity"))
    if is_ is None:
        return None
    return ps, is_


def _allred_suggest(r):
    def f(a):
        parts = _allred_parts(a, r)
        if parts is None:
            return None
        ps, is_ = parts
        if ps == 0 or is_ == 0:
            return ("ps0" if ps == 0 else None), "Bez pozitivnih ćelija"
        total = ps + is_
        return f"ps{ps}_is{is_}", (f"{_fmt(_num(a, f'{r}_percent'))}% pozitivnih ćelija → PS {ps}; "
                                   f"intenzitet → IS {is_}; ukupno {total} ({_ALLRED_BAND[total]})")
    return f


def _allred_check(r):
    def f(a):
        parts = _allred_parts(a, r)
        pct = _num(a, f"{r}_percent")
        if parts is None or pct is None:
            return None
        ps, is_ = parts
        total = ps + is_ if ps else 0
        allred_pos = total >= 3
        asco_pos = pct >= 1
        if allred_pos == asco_pos:
            return None
        verdict = "pozitivan" if asco_pos else "negativan"
        return (f"Allred {total} je „{'pozitivan' if allred_pos else 'negativan'}”, a prema ASCO/CAP "
                f"({_fmt(pct)}%) status je: {verdict}. U izveštaju važi ASCO/CAP kategorija.",
                "status određen prema ASCO/CAP smernicama (procenat pozitivnih ćelija).")
    return f


# MD Anderson Residual Cancer Burden (Symmans WF et al., J Clin Oncol 2007;25:4414-22):
#   RCB = 1.4 (f_inv · d_prim)^0.17 + [4 (1 − 0.75^LN) · d_met]^0.17
#   d_prim = √(d1 · d2) [mm];  f_inv = (1 − %CIS/100) · (%CA/100)
RCB_INPUTS = ("rcb_d1", "rcb_d2", "rcb_cellularity", "rcb_insitu", "rcb_ln", "rcb_dmet")


def rcb_index(d1, d2, ca, cis, ln, dmet):
    if min(d1, d2, ca, cis, ln, dmet) < 0 or ca > 100 or cis > 100:
        raise ValueError("RCB input out of range")
    d_prim = (d1 * d2) ** 0.5
    f_inv = (1 - cis / 100) * (ca / 100)
    primary = 1.4 * (f_inv * d_prim) ** 0.17
    nodes = (4 * (1 - 0.75 ** ln) * dmet) ** 0.17
    return primary + nodes


def _rcb_from_inputs(a):
    vals = [_num(a, k) for k in RCB_INPUTS]
    if any(v is None for v in vals):
        return None
    try:
        return rcb_index(*vals)
    except ValueError:
        return None


def rcb_score(a):
    r = _rcb_from_inputs(a)
    if r is None:
        return None
    d1, d2, ca, cis, ln, dmet = (_num(a, k) for k in RCB_INPUTS)
    return f"{r:.3f}", (f"MD Anderson formula: d1 × d2 = {_fmt(d1)} × {_fmt(d2)} mm, celularnost {_fmt(ca)}%, "
                        f"in situ {_fmt(cis)}%, pozitivnih čvorova {_fmt(ln)}, najveća metastaza {_fmt(dmet)} mm")


def rcb_ln(a):
    if a.get("ln_status") in ("negative", "na"):
        return "0", "Nema pozitivnih limfnih čvorova"
    if a.get("ln_status") != "positive":
        return None
    macro = _num(a, "ln_macro:exact") if a.get("ln_macro") == "exact" else None
    micro = _num(a, "ln_micro:exact") if a.get("ln_micro") == "exact" else None
    if macro is None or micro is None:
        return None
    return f"{int(macro + micro)}", f"Makrometastaze {int(macro)} + mikrometastaze {int(micro)} (bez ITC)"


def rcb_dmet(a):
    if a.get("ln_status") in ("negative", "na"):
        return "0", "Nema metastaza u limfnim čvorovima"
    if a.get("ln_largest") == "exact":
        v = _num(a, "ln_largest:exact")
        if v is not None:
            return _fmt(v).replace(",", "."), "Veličina najvećeg metastatskog depozita (odeljak Limfni čvorovi)"
    return None


def bmi(a):
    """Body mass index = weight (kg) / height (m)² (autopsy)."""
    w, h = _num(a, "body_weight_in_kilograms"), _num(a, "body_length_in_centimeters")
    if not w or not h:
        return None
    v = w / (h / 100) ** 2
    return f"{v:.1f}", f"Telesna masa {_fmt(w)} kg / (dužina {_fmt(h / 100)} m)²"


def rcb_class(a):
    s = _num(a, "rcb_score")
    if s is None:
        s = _rcb_from_inputs(a)
    if s is None:
        return None
    if s == 0:
        return "rcb0", "RCB skor 0"
    if s <= 1.36:
        return "rcb1", f"RCB skor {_fmt(s)} (> 0 i ≤ 1,36)"
    if s <= 3.28:
        return "rcb2", f"RCB skor {_fmt(s)} (> 1,36 i ≤ 3,28)"
    return "rcb3", f"RCB skor {_fmt(s)} (> 3,28)"


def breast_pt(a):
    # T4 features take precedence over size
    chest = a.get("tumor_extent") == "applicable" and a.get("skeletal_muscle") == "chest_wall"
    skin_t4b = a.get("tumor_extent") == "applicable" and (
        a.get("skin") == "ulcer" or a.get("satellite") == "present")
    if chest and skin_t4b:
        return "pT4c", "Invazija zida grudnog koša i ulceracija kože / satelitski čvorići"
    if chest:
        return "pT4a", "Invazija zida grudnog koša (dublje od pektoralnog mišića)"
    if skin_t4b:
        return "pT4b", "Makroskopska ulceracija kože i/ili satelitski čvorići u koži"

    size = a.get("tumor_size")
    if size == "micro":
        return "pT1mi", "Samo mikroinvazija (≤ 1 mm)"
    if size == "no_residual":
        if a.get("dcis") == "present":
            return "pTis_dcis", "Bez invazivnog karcinoma, prisutan DCIS"
        return "pT0", "Bez rezidualnog tumora"
    if size != "largest":
        return None
    mm = _num(a, "tumor_size:largest")
    if mm is None:
        return None
    if mm <= 1:
        code = "pT1mi"
    elif mm <= 5:
        code = "pT1a"
    elif mm <= 10:
        code = "pT1b"
    elif mm <= 20:
        code = "pT1c"
    elif mm <= 50:
        code = "pT2"
    else:
        code = "pT3"
    return code, f"Najveći invazivni fokus {_fmt(mm)} mm"


def breast_pn(a):
    status = a.get("ln_status")
    if status == "na":
        return "na_none", "Limfni čvorovi nisu dostavljeni"
    if status == "negative":
        return "pN0", "Svi limfni čvorovi negativni"
    if status != "positive":
        return None
    macro = _num(a, "ln_macro:exact") if a.get("ln_macro") == "exact" else None
    micro = _num(a, "ln_micro:exact") if a.get("ln_micro") == "exact" else None
    itc = _num(a, "ln_itc:exact") if a.get("ln_itc") == "exact" else 0
    if a.get("ln_itc") == "na":
        itc = 0
    if macro is None or micro is None:
        return None
    note = " (pretpostavka: aksilarni čvorovi; unutrašnji mamarni i supraklavikularni nisu uzeti u obzir)"
    if macro == 0 and micro == 0:
        if itc and itc > 0:
            return "pN0i", "Samo izolovane tumorske ćelije" + note
        return "pN0", "Bez metastaza" + note
    if macro == 0:
        if micro <= 3:
            return "pN1mi", f"Samo mikrometastaze (broj čvorova: {int(micro)})" + note
        return None  # micrometastases only in ≥4 nodes – leave to the pathologist
    total = macro + micro
    if total <= 3:
        code = "pN1a"
    elif total <= 9:
        code = "pN2a"
    else:
        code = "pN3a"
    return code, f"Broj pozitivnih čvorova: {int(total)} (makro {int(macro)}, mikro {int(micro)})" + note


# ---------------------------------------------------------------- colorectal

_CRC_EXTENT_PT = {
    "intramucosal": "pTis", "submucosa": "pT1", "mp": "pT2", "pericolic": "pT3",
    "peritoneum": "pT4a", "adjacent": "pT4b", "no_evidence": "pT0",
}


def crc_pt(a):
    ext = a.get("tumor_extent")
    if ext in _CRC_EXTENT_PT:
        return _CRC_EXTENT_PT[ext], "Na osnovu dubine invazije tumora"
    return None


def crc_pn(a):
    status = a.get("ln_status")
    deposits = a.get("tumor_deposits") == "present"
    if status == "na":
        return "na_none", "Limfni čvorovi nisu dostavljeni"
    if status == "negative":
        if deposits:
            return "pN1c", "Negativni limfni čvorovi, prisutni tumorski depoziti"
        return "pN0", "Svi limfni čvorovi negativni"
    if status != "positive" or a.get("ln_positive") != "exact":
        return None
    n = _num(a, "ln_positive:exact")
    if n is None:
        return None
    if n <= 0:
        return ("pN1c", "Prisutni tumorski depoziti") if deposits else ("pN0", "Bez pozitivnih čvorova")
    code = "pN1a" if n == 1 else "pN1b" if n <= 3 else "pN2a" if n <= 6 else "pN2b"
    return code, f"Broj pozitivnih limfnih čvorova: {int(n)}"


def crc_budding(a):
    n = _num(a, "buds_number")
    if n is None:
        return None
    code = "low" if n <= 4 else "intermediate" if n <= 9 else "high"
    return code, f"{int(n)} pupoljaka u \"hotspot\" polju (0,785 mm²)"


def mmr_interpretation(a):
    vals = {g: a.get(g) for g in ("mlh1", "pms2", "msh2", "msh6")}
    if not all(v in ("intact", "loss") for v in vals.values()):
        return None
    lost = {g for g, v in vals.items() if v == "loss"}
    if not lost:
        return "proficient", "Sva četiri proteina očuvana"
    if lost == {"mlh1", "pms2"}:
        return "mlh1_pms2", "Gubitak MLH1 i PMS2"
    if lost == {"msh2", "msh6"}:
        return "msh2_msh6", "Gubitak MSH2 i MSH6"
    if lost == {"msh6"}:
        return "msh6_only", "Izolovan gubitak MSH6"
    if lost == {"pms2"}:
        return "pms2_only", "Izolovan gubitak PMS2"
    return "other", "Neuobičajen obrazac gubitka ekspresije – opisati"


# ----------------------------------------------------------------- summaries

# pTNM suffixes by option id (v0.150.0). The hand-made templates use the short ids ("m", "sn", "f"); the CAP-converted
# ones keep the ids the converter gave them (saved answers use them), so every id variant is listed here. An id mapped
# to "" stands for "no suffix" ("Not applicable"). tests/test_cap_audit_a.py fails when a template has a T/N suffix
# option whose id is not in these tables.
T_SUFFIX = {"na": "", "not_applicable": "", "m": "(m)", "multiple_primary_synchronous_t": "(m)"}
N_SUFFIX = {"not_applicable": "", "sn": "(sn)", "f": "(f)",
            "sentinel_node_procedure": "(sn)", "sentinel_node_evaluated_if_6_o": "(sn)",
            "metastasis_is_identified_only": "(sn)",
            "fna_or_core_needle_biopsy": "(f)", "fna_or_core_biopsy": "(f)", "nodal_metastasis_confirmed_by": "(f)",
            "metastasis_is_identified_only_2": "(f)",
            "item": "(sn)(i-)", "item_2": "(sn)(i+)"}       # cervix: "(sn)(i-)", "(sn)(i+)" as CAP writes them
_SUFFIX_ORDER = {"(m)": 0, "(sn)": 1, "(sn)(i-)": 1, "(sn)(i+)": 1, "(f)": 2}


def suffix_items(protocol, base: str):
    """The T suffix (base "t_suffix") or N suffix ("n_suffix") items of a template: "t_suffix", "t_suffix_2", …"""
    return [it for it in protocol.items()
            if it.id == base or (it.id.startswith(base + "_") and it.id[len(base) + 1:].isdigit())]


def _suffix(protocol, a, base: str, table: dict) -> str:
    """Suffix text of the first visible, answered suffix item (choice or multi). Before v0.150.0 only the ids
    "m", "sn" and "f" were read, so the converted templates never printed a suffix (and a choice answer whose id held
    the letter "f" printed "(f)")."""
    excluded = set(a.get("_excluded") or [])
    for it in suffix_items(protocol, base):
        if it.id in excluded or not protocol.is_visible(it, a):
            continue
        v = a.get(it.id)
        chosen = [v] if isinstance(v, str) else list(v or [])
        out = []
        for oid in chosen:
            sfx = table.get(oid, "")
            if sfx and sfx not in out:
                out.append(sfx)
        if out:
            return "".join(sorted(out, key=lambda x: _SUFFIX_ORDER.get(x, 9)))
    return ""


def _descriptors(protocol, a) -> list[str]:
    """Answers of the CAP "TNM Descriptors" item (ids m / r / y), when it is visible and not excluded."""
    if "tnm_descriptors" in set(a.get("_excluded") or []):
        return []
    try:
        it = protocol.item("tnm_descriptors")
    except (KeyError, AttributeError):
        return []
    if it is None or not protocol.is_visible(it, a):
        return []
    v = a.get("tnm_descriptors") or []
    return [v] if isinstance(v, str) else list(v)


def tnm_core(protocol, a) -> str | None:
    """Compact pTNM string (e.g. 'ypT1c(m)N1a(sn)M1') from the answered pT/pN/pM items.

    Works for the hand-made protocols (items pt / pn / pm, modifier, t_suffix,
    n_suffix) and for the CAP-converted ones (pt_category[_N], pn_category,
    pm_category, modified_classification); the first visible answered pT item wins."""
    excluded = set(a.get("_excluded") or [])

    def code(letter):
        # any visible, answered item whose option codes are pT… / pN… / pM…
        for sec in protocol.sections:
            for it in sec.items:
                if it.id in excluded or not isinstance(a.get(it.id), str):
                    continue
                if not any((o.code or "").startswith("p" + letter) for o in it.options):
                    continue
                if not protocol.is_visible(it, a):
                    continue
                opt = it.option(a[it.id])
                if opt and opt.code:
                    return opt.code
        return ""

    pt, pn = code("T"), code("N")
    if not pt and not pn:
        return None
    mods = []
    for key in ("modifier", "modified_classification"):
        v = a.get(key) or []
        mods += [v] if isinstance(v, str) else list(v)
    desc = _descriptors(protocol, a)                 # CAP "TNM Descriptors" (m, r, y) in anus, esophagus, vagina, ...
    mods += desc
    prefix = "".join(m for m in ("r", "y") if m in mods)
    t_suffix = _suffix(protocol, a, "t_suffix", T_SUFFIX)
    if not t_suffix and "m" in desc:
        t_suffix = "(m)"
    n_suffix = _suffix(protocol, a, "n_suffix", N_SUFFIX)
    pm = code("M")
    return compact_tnm(prefix, pt + t_suffix if pt else "", pn + n_suffix if pn else "", pm)


def tnm_summary(protocol, a):
    """Composite pTNM line, e.g. 'pTNM (AJCC 8): ypT1c(m)N1a(sn)' (+ optional extended line)."""
    core = tnm_core(protocol, a)
    if not core:
        return None
    staging = protocol.staging.split(",")[0].strip() or "AJCC"
    line = f"pTNM ({staging}): {core}"
    ext = extended_tnm(protocol, a, core)
    return line + ("\n" + ext if ext else "")


def compact_tnm(prefix: str, t: str, n: str, m: str) -> str:
    """Join categories the way pathologists write them: ypT1c(m)N1a(sn)M1 –
    the 'p' (and y/r) is written once, in front of the first category."""
    out = ""
    for part in (t, n, m):
        if not part:
            continue
        if out and part[:1] == "p" and part[1:2] in "TNM":
            part = part[1:]
        out += part
    return prefix + out


def _fmt(x):
    return f"{x:g}".replace(".", ",")


# ---------------------------------------------------------------- extended TNM
# Optional line combining pTNM with the UICC TNM descriptors (L, V, Pn, G, R) and
# site-specific prognostic / predictive factors, e.g.
#   UICC style:    Prošireni TNM: pT4bN2aM1c L1 V1 Pn1 G3 R0 | Bd3 TD2 dMMR
#   compact style: Prošireni TNM: pT4bN2aM1cL1V1Pn1G3R0Bd3TD2dMMR
# Turned on per case with answers["_ext_tnm"] = "uicc" | "compact".
EXT_KEY = "_ext_tnm"


def _vals(a, item_id):
    v = a.get(item_id)
    if v is None:
        return set()
    return {v} if isinstance(v, str) else set(v)


def _visible(protocol, a, item_id):
    try:
        it = protocol.item(item_id)
    except KeyError:
        return False
    return protocol.is_visible(it, a) and item_id not in set(a.get("_excluded") or [])


def _lv_from_options(sel: set[str]) -> list[str]:
    """Map CAP lymphovascular answers to UICC L / V (LV1 when the type is not stated)."""
    if not sel:
        return []
    if all(s.startswith(("not_identified", "none")) for s in sel):
        return ["L0", "V0"]
    if all(s.startswith(("cannot", "cnd")) for s in sel):
        return ["LX", "VX"]
    lym = any(k in s for s in sel for k in ("small", "lymphatic", "lymph"))
    ven = any(k in s for s in sel for k in ("large", "venous", "vein", "angioinvasion", "vascular_invasion"))
    if not lym and not ven:
        return ["LV1"]          # present, type not specified (not an official UICC symbol)
    return [("L1" if lym else "L0"), ("V1" if ven else "V0")]


def _pn(sel):
    if not sel:
        return []
    s = next(iter(sel))
    if s.startswith("not_identified"):
        return ["Pn0"]
    if s.startswith("present"):
        return ["Pn1"]
    if s.startswith(("cannot", "cnd")):
        return ["PnX"]
    return []


def _grade(sel):
    for s in sel:
        m = re.match(r"^(?:figo_)?(?:g|grade_)([1-4x])(?:_|$)", s)
        if m:
            return ["G" + m.group(1).upper()]
    return []


def _descriptors_colorectal(protocol, a):
    d, x = [], []
    if _visible(protocol, a, "lvi"):
        sel = _vals(a, "lvi")
        if "nos" in sel and not sel & {"small", "large_intramural", "large_extramural"}:
            d.append("LV1")
        else:
            d += _lv_from_options(sel - {"nos"})
    if _visible(protocol, a, "pni"):
        d += _pn(_vals(a, "pni"))
    if _visible(protocol, a, "grade"):
        d += _grade(_vals(a, "grade"))
    if _visible(protocol, a, "margin_invasive"):
        d += {"negative": ["R0"], "involved": ["R1"], "cnd": ["RX"]}.get(a.get("margin_invasive"), [])
    if _visible(protocol, a, "budding"):
        b = {"low": "Bd1", "intermediate": "Bd2", "high": "Bd3"}.get(a.get("budding"))
        if b:
            x.append(b)
    if _visible(protocol, a, "tumor_deposits") and a.get("tumor_deposits") == "present":
        n = _num(a, "deposits_number:exact") if a.get("deposits_number") == "exact" else None
        x.append(f"TD{int(n)}" if n else "TD+")
    if _visible(protocol, a, "mmr_interpretation") and a.get("mmr_interpretation"):
        x.append("pMMR" if a["mmr_interpretation"] == "proficient" else "dMMR")
    return d, x


def _descriptors_breast(protocol, a):
    d, x = [], []
    if _visible(protocol, a, "lvi"):
        sel = _vals(a, "lvi")
        d += (["L0", "V0"] if sel == {"not_identified"} else ["LX", "VX"] if sel == {"cnd"}
              else ["LV1"] if sel & {"focal", "extensive"} else [])
    if _visible(protocol, a, "overall_grade"):
        d += _grade(_vals(a, "overall_grade"))
    if a.get("inv_margin_ink") == "specify":
        d.append("R1")
    elif a.get("margin_invasive") in ("gt2", "within2"):
        d.append("R0")
    elif a.get("margin_invasive") == "cnd":
        d.append("RX")
    er = {"positive": "ER+", "low": "ER low+", "negative": "ER−"}.get(a.get("er"))
    pr = {"positive": "PR+", "negative": "PR−"}.get(a.get("pr"))
    x += [v for v in (er, pr) if v]
    ihc, ish = a.get("her2_ihc"), a.get("her2_ish")
    her2 = {"0": "HER2 0", "0plus": "HER2-ultralow", "1plus": "HER2 1+", "3plus": "HER2 3+"}.get(ihc)
    if ihc == "2plus":
        her2 = "HER2 2+/ISH+" if ish == "positive" else "HER2 2+/ISH−" if ish == "negative" else "HER2 2+"
    if her2:
        x.append(her2)
    if a.get("ki67") == "exact":
        k = _num(a, "ki67:exact")
        if k is not None:
            x.append(f"Ki-67 {_fmt(k)}%")
    return d, x


_NON_INVASIVE = ("non_invasive", "noninvasive", "dysplasia", "hsil", "in_situ", "intraepi",
                 "precursor", "paget", "high_grade", "ais", "melanoma_in")


def _descriptors_generic(protocol, a):
    d = []
    for it in protocol.items():
        if not protocol.is_visible(it, a) or it.id in set(a.get("_excluded") or []):
            continue
        sel = _vals(a, it.id)
        if not sel:
            continue
        iid = it.id
        if not any(x.startswith(("L", "LV")) for x in d) and (
                "lymphovascular" in iid or iid.startswith(("lymphatic_and_or_vascular", "lymphatic_invasion"))):
            d += _lv_from_options(sel)
        elif "perineural_invasion" == iid and not any(x.startswith("Pn") for x in d):
            d += _pn(sel)
        elif iid == "histologic_grade" and not any(x.startswith("G") for x in d):
            d += _grade(sel)
        elif "margin_status" in iid and not any(k in iid for k in _NON_INVASIVE) \
                and not any(x.startswith("R") for x in d):
            s = next(iter(sel))
            if s.startswith("all_") or "negative" in s:
                d.append("R0")
            elif "present" in s or "involved" in s:
                d.append("R1")
            elif s.startswith("cannot"):
                d.append("RX")
    order = {"L": 0, "V": 1, "P": 2, "G": 3, "R": 4}
    return sorted(d, key=lambda t: order.get(t[0], 9)), []


def extended_tnm(protocol, a, core=None):
    style = a.get(EXT_KEY)
    if style not in ("uicc", "compact"):
        return None
    core = core or tnm_core(protocol, a)
    if not core:
        return None
    if protocol.id == "colorectal_res":
        d, x = _descriptors_colorectal(protocol, a)
    elif protocol.id == "breast_invasive_res":
        d, x = _descriptors_breast(protocol, a)
    else:
        d, x = _descriptors_generic(protocol, a)
    if style == "compact":
        text = core + "".join(d) + "".join(v.replace(" ", "") for v in x)
    else:
        text = " ".join([core] + d) + (" | " + " ".join(x) if x else "")
    return "Prošireni TNM: " + text


# ---------------------------------------------------------------- pM

def _sites(a, item_id):
    v = a.get(item_id)
    if v is None:
        return set()
    return {v} if isinstance(v, str) else set(v)


def breast_pm(a):
    s = _sites(a, "distant_sites")
    if not s or "cnd" in s and len(s) == 1:
        return None
    real = s - {"na", "cnd"}
    if not real:
        return "na", "Udaljene metastaze nisu patološki potvrđene"
    return "pM1", "Histološki potvrđena udaljena metastaza (veća od 0,2 mm)"


def crc_pm(a):
    s = _sites(a, "distant_sites")
    real = s - {"na", "cnd"}
    if not s or (not real and "cnd" in s):
        return None
    if not real:
        return "na", "Udaljene metastaze nisu patološki potvrđene"
    if "peritoneum" in real:
        uicc = "pM1c1" if real == {"peritoneum"} else "pM1c2"
        return "pM1c", f"Metastaze na peritonealnoj površini (po UICC TNM 9: {uicc})"
    if len(real) >= 2:
        return "pM1b", "Metastaze u dva ili više organa / mesta, bez peritoneuma"
    if real == {"other"}:
        return "pM1a", "Jedno mesto „drugo” – ako je zahvaćeno više organa, izabrati pM1b"
    return "pM1a", "Metastaza u jednom organu / mestu, bez peritoneuma"


_NET = {"stomach_net", "panc_endo", "appendix_net", "colorectal_net", "duodamp_net", "jejunum_ileum_net"}


def generic_pm(a, protocol):
    """pM suggestion for CAP-converted protocols from the 'Distant Site(s) Involved' answer."""
    ds = next((it for it in protocol.items() if it.id.startswith("distant_site")), None)
    pm = next((it for it in protocol.items() if it.id.startswith("pm_category")), None)
    if not ds or not pm:
        return None
    s = _sites(a, ds.id)
    if not s:
        return None
    na = {o for o in s if o.startswith("not_applicable")}
    cnd = {o for o in s if o.startswith("cannot_be_determined")}
    real = s - na - cnd
    by_code = {o.code: o.id for o in pm.options if o.code}
    if not real:
        if cnd:
            return None
        na_opt = next((o.id for o in pm.options if o.id.startswith("not_applicable")), None)
        return (na_opt, "Udaljene metastaze nisu patološki potvrđene") if na_opt else None
    pid = protocol.id
    code = why = None
    if set(by_code) == {"pM1"}:
        code, why = "pM1", "Patološki potvrđena udaljena metastaza"
    elif pid in _NET:
        liver = "liver" in real
        extra = bool(real - {"liver"})
        code = "pM1c" if liver and extra else "pM1a" if liver else "pM1b"
        why = {"pM1a": "Metastaze samo u jetri", "pM1b": "Samo ekstrahepatične metastaze",
               "pM1c": "Metastaze u jetri i ekstrahepatično"}[code]
    elif pid == "prostate":
        code = ("pM1c" if real - {"nonregional_lymph_node", "bone"} else
                "pM1b" if "bone" in real else "pM1a")
        why = {"pM1a": "Samo neregionalni limfni čvorovi", "pM1b": "Metastaze u kostima",
               "pM1c": "Druga mesta, sa ili bez kostiju"}[code]
    elif pid == "skin_inv_melanoma_res":
        if "cns_site" in real:
            code, why = "pM1d", "Metastaza u CNS"
        elif real & {"liver", "other_non_cns_site", "other"}:
            code, why = "pM1c", "Visceralna mesta van CNS"
        elif "lung" in real:
            code, why = "pM1b", "Metastaza u plućima"
        else:
            code, why = "pM1a", "Koža, potkožno / meko tkivo ili neregionalni limfni čvor"
    if code and code in by_code:
        return by_code[code], why
    return None


generic_pm.wants_protocol = True


SUGGESTERS = {
    "nottingham": nottingham,
    "mitotic_score": mitotic_score,
    "er_status": er_status,
    "pr_status": pr_status,
    "rcb_class": rcb_class,
    "rcb_score": rcb_score,
    "bmi": bmi,
    "rcb_ln": rcb_ln,
    "rcb_dmet": rcb_dmet,
    "crc_budding": crc_budding,
    "er_allred": _allred_suggest("er"),
    "pr_allred": _allred_suggest("pr"),
    "breast_pt": breast_pt,
    "breast_pn": breast_pn,
    "crc_pt": crc_pt,
    "crc_pn": crc_pn,
    "breast_pm": breast_pm,
    "crc_pm": crc_pm,
    "generic_pm": generic_pm,
    "mmr_interpretation": mmr_interpretation,
}

SUMMARIES = {"tnm": tnm_summary}

CHECKS = {
    "er_allred_vs_asco": _allred_check("er"),
    "pr_allred_vs_asco": _allred_check("pr"),
}


from . import icdo as _icdo  # noqa: E402  (v0.22 – ICD-O-3 / ICD-10 codes)
SUGGESTERS.update(_icdo.SUGGESTERS)
CHECKS.update(_icdo.CHECKS)

from . import nt_codes as _nt  # noqa: E402  (v0.36 – MKB-10 for non-tumour templates)
SUGGESTERS.update(_nt.SUGGESTERS)
CHECKS.update(_nt.CHECKS)

from . import cyto as _cyto  # noqa: E402  (cytology templates: risk of malignancy and management)
SUGGESTERS.update(_cyto.SUGGESTERS)

from . import cyto_link as _cyto_link  # noqa: E402  (serous fluid cytology -> CAP gyn fluid field)
SUGGESTERS.update(_cyto_link.SUGGESTERS)

from . import ovary_bx as _ovary_bx  # noqa: E402  (v0.143.0: „Jajnik – biopsija”, the one-line diagnosis)
SUGGESTERS.update(_ovary_bx.SUGGESTERS)

from . import liver_bx as _liver_bx  # noqa: E402  (v0.145.0: „Jetra – iglena biopsija”, conclusion, adequacy, NAS)
SUGGESTERS.update(_liver_bx.SUGGESTERS)
