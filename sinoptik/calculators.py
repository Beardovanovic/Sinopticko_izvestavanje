"""Auto-calculations. Each suggester returns (option_id, explanation) or None.
Suggestions are only shown to the pathologist; they are never applied
automatically."""
from __future__ import annotations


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


def rcb_class(a):
    s = _num(a, "rcb_score")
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

def tnm_summary(protocol, a):
    """Composite pTNM line, e.g. 'pTNM (AJCC 8): ypT1c(m) pN1a(sn)'.

    Works for the hand-made protocols (items pt / pn / pm, modifier, t_suffix,
    n_suffix) and for the CAP-converted ones (pt_category[_N], pn_category,
    pm_category, modified_classification)."""
    excluded = set(a.get("_excluded") or [])

    def code(*prefixes):
        for sec in protocol.sections:
            for it in sec.items:
                if not any(it.id == p or it.id.startswith(p + "_") for p in prefixes):
                    continue
                if it.id in excluded or not protocol.is_visible(it, a):
                    continue
                opt = it.option(a.get(it.id) or "") if isinstance(a.get(it.id), str) else None
                if opt and opt.code:
                    return opt.code
        return ""

    pt, pn = code("pt", "pt_category"), code("pn", "pn_category")
    if not pt and not pn:
        return None
    mods = []
    for key in ("modifier", "modified_classification"):
        v = a.get(key) or []
        mods += [v] if isinstance(v, str) else list(v)
    prefix = "".join(m for m in ("r", "y") if m in mods)
    t_suffix = "(m)" if a.get("t_suffix") == "m" else ""
    n_suffix = "".join(f"({s})" for s in ("sn", "f") if s in (a.get("n_suffix") or []))
    parts = []
    if pt:
        parts.append(prefix + pt + t_suffix)
    if pn:
        parts.append(prefix + pn + n_suffix)
    pm = code("pm", "pm_category")
    if pm:
        parts.append(pm)
    staging = protocol.staging.split(",")[0].strip() or "AJCC"
    return f"pTNM ({staging}): " + " ".join(parts)


def _fmt(x):
    return f"{x:g}".replace(".", ",")


SUGGESTERS = {
    "nottingham": nottingham,
    "mitotic_score": mitotic_score,
    "er_status": er_status,
    "pr_status": pr_status,
    "rcb_class": rcb_class,
    "crc_budding": crc_budding,
    "er_allred": _allred_suggest("er"),
    "pr_allred": _allred_suggest("pr"),
    "breast_pt": breast_pt,
    "breast_pn": breast_pn,
    "crc_pt": crc_pt,
    "crc_pn": crc_pn,
    "mmr_interpretation": mmr_interpretation,
}

SUMMARIES = {"tnm": tnm_summary}

CHECKS = {
    "er_allred_vs_asco": _allred_check("er"),
    "pr_allred_vs_asco": _allred_check("pr"),
}
