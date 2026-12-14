"""Protocol-specific calculators for the CAP-converted protocols (v0.8, extended in v0.9).

Every rule only SUGGESTS an answer (the pathologist confirms it with "Primeni"),
exactly like the hand-made breast / colon calculators.

A rule is attached to a target item of a protocol: RULES[protocol_id][item_id] = fn,
fn(answers, protocol) -> (code_or_option_id, explanation) | None.
The returned value is matched against the target item's options by option code
(pT1a…), by the stage label before the colon (FIGO "IIIC1"), or by option id.

EXTRA_ITEMS adds a few input items that CAP leaves out but a calculator needs
(Gleason patterns, FNCLCC differentiation score); they are inserted at load time.

Sources of the rules: AJCC 8th edition / Version 9 TNM definitions as printed in
the CAP protocols, FIGO 2009/2014/2018/2021/2023, ISUP 2014 grade groups, FNCLCC
grading, AFIP/Miettinen GIST risk table, WHO 2019/2022 NET grading, ITBCC.
"""
from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP



# ------------------------------------------------------------------ helpers
def _sel(a, iid) -> set[str]:
    v = a.get(iid)
    if v is None:
        return set()
    return {v} if isinstance(v, str) else set(v)


def _one(a, iid):
    v = a.get(iid)
    if isinstance(v, list):
        return v[0] if v else None
    return v


def _parse(s):
    if s is None:
        return None
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(s))
    return float(m.group(0).replace(",", ".")) if m else None


def num(a, p, iid, prefer=None):
    """Numeric value of an item: number item, or the input attached to the chosen option."""
    try:
        it = p.item(iid)
    except KeyError:
        return None
    v = a.get(iid)
    if it.type in ("number", "text"):
        return _parse(v)
    for o in (_sel(a, iid) if v is not None else []):
        if prefer and not o.startswith(prefer):
            continue
        x = _parse(a.get(f"{iid}:{o}"))
        if x is not None:
            return x
    return None


def _starts(v, *prefixes):
    return v is not None and any(v.startswith(x) for x in prefixes)


def resolve(item, value):
    """Option id for a code / stage label / option id; None if the item lacks it."""
    if value is None:
        return None
    if item.option(value):
        return value
    for o in item.options:
        if o.code == value:
            return o.id
    if value in ("pNX", "pTX"):     # "not assigned" answers carry no X code since the CAP check of 14 Dec 2026
        for o in item.options:
            en, sr = (o.label_en or "").lower(), (o.label or "").lower()
            if not o.code and (en.startswith(f"{value[:2].lower()} not assigned")
                               or sr.startswith(f"{value[:2].lower()} nije dodeljen")):
                return o.id
    for o in item.options:
        lab = (o.label_en or o.label or "")
        if lab.split(":")[0].strip() == value:
            return o.id
    m = re.match(r"^(y?r?p[TNM]\d)[a-z]+(\(.*\))?$", value)
    if m:                       # subcategory not offered by this protocol → its main category
        return resolve(item, m.group(1))
    return None


def nodes_positive(a, p, iid="number_of_lymph_nodes_with_tumor"):
    if iid not in {i.id for i in p.items()}:
        return None
    if _one(a, iid) == "exact_number":
        return num(a, p, iid, "exact_number")
    return None


def _code_of(a, p, letter):
    """Answered pT/pN/pM code (first visible item with such codes)."""
    for it in p.items():
        v = a.get(it.id)
        if not isinstance(v, str) or not any((o.code or "").startswith("p" + letter) for o in it.options):
            continue
        if p.is_visible(it, a):
            o = it.option(v)
            if o and o.code:
                return o.code
    return None


# ------------------------------------------------------------------ generic factories
def pn_by_count(cuts, why="Broj limfnih čvorova sa tumorom"):
    """cuts: [(max_count, code), …, (None, code)] ; 0 nodes -> pN0."""
    def fn(a, p):
        n = nodes_positive(a, p)
        if n is None:
            return None
        if n == 0:
            return "pN0", f"{why}: 0"
        for mx, code in cuts:
            if mx is None or n <= mx:
                return code, f"{why}: {int(n)}"
        return None
    return fn


def pt_from_extent(item_id, mapping, why="Na osnovu proširenosti tumora"):
    """mapping: list of (option-id prefix, code); multi-select uses the highest listed match."""
    def fn(a, p):
        chosen = _sel(a, item_id)
        best = None
        for prefix, code in mapping:
            if any(c.startswith(prefix) for c in chosen):
                best = code      # later entries = more advanced
        return (best, why) if best else None
    return fn


def pt_by_size(size_item, cuts, prefer=None, unit="mm", why="Na osnovu najveće dimenzije tumora", guard=None):
    def fn(a, p):
        if guard and not guard(a, p):
            return None
        s = num(a, p, size_item, prefer)
        if s is None:
            return None
        for mx, code in cuts:
            if mx is None or s <= mx:
                return code, f"{why} ({_fmt(s)} {unit})"
        return None
    return fn


def _fmt(x):
    return f"{x:g}".replace(".", ",")


def first(*fns):
    def fn(a, p):
        for f in fns:
            r = f(a, p)
            if r:
                return r
        return None
    return fn


# ------------------------------------------------------------------ FIGO
def _figo(t, n, m, rules):
    for cond, stage, why in rules:
        if cond(t or "", n or "", m or ""):
            return stage, why
    return None


def _tnm(a, p):
    return _code_of(a, p, "T") or "", _code_of(a, p, "N") or "", _code_of(a, p, "M") or ""


def figo_cervix(a, p):
    t, n, m = _tnm(a, p)
    if m.startswith("pM1"):
        return "IVB", "pM1 – udaljene metastaze"
    if t.startswith("pT4"):
        return "IVA", "pT4 – invazija sluznice mokraćne bešike ili rektuma"
    if n.startswith("pN2"):
        return "IIIC2", "Metastaze u paraaortnim limfnim čvorovima (FIGO: IIIC2p)"
    if n.startswith("pN1"):
        return "IIIC1", "Metastaze u karličnim limfnim čvorovima (FIGO: IIIC1p)"
    tmap = {"pT1a1": "IA1", "pT1a2": "IA2", "pT1a": "IA", "pT1b1": "IB1", "pT1b2": "IB2", "pT1b3": "IB3",
            "pT1b": "IB", "pT1": "I", "pT2a1": "IIA1", "pT2a2": "IIA2", "pT2a": "IIA", "pT2b": "IIB",
            "pT2": "II", "pT3a": "IIIA", "pT3b": "IIIB", "pT3": "III"}
    if t in tmap and n in ("", "pN0", "pN0(i+)", "pNX"):
        return tmap[t], f"Na osnovu {t}{n and ' ' + n}"
    return None


def figo_endometrium_2009(a, p):
    t, n, m = _tnm(a, p)
    if m.startswith("pM1"):
        return "IVB", "pM1 – udaljene metastaze"
    if t.startswith("pT4"):
        return "IVA", "pT4 – invazija sluznice mokraćne bešike i/ili creva"
    if n.startswith("pN2"):
        return "IIIC2", "Pozitivni paraaortni limfni čvorovi"
    if n.startswith("pN1"):
        return "IIIC1", "Pozitivni karlični limfni čvorovi"
    tmap = {"pT1a": "IA", "pT1b": "IB", "pT1": "I", "pT2": "II", "pT3a": "IIIA", "pT3b": "IIIB", "pT3": "III"}
    return (tmap[t], f"Na osnovu {t}") if t in tmap else None


_AGGRESSIVE = ("serous", "clear_cell", "dedifferentiated", "undifferentiated", "carcinosarcoma",
               "mesonephric", "gastric_type", "mixed", "small_cell", "large_cell")


def figo_endometrium_2023(a, p):
    t, n, m = _tnm(a, p)
    sites = _sel(a, "distant_site_involved_if_applicable")
    if m.startswith("pM1") or sites - {"not_applicable", "cannot_be_determined"}:
        if sites & {"inguinal_lymph_node", "lung", "liver", "bone", "other"}:
            return "IVC", "Udaljene metastaze (uključujući ingvinalne čvorove, plućne, jetrene, koštane)"
        if sites & {"omentum", "extrapelvic_peritoneum"}:
            return "IVB", "Abdominalne peritonealne metastaze van karlice"
    other = _sel(a, "other_tissue_organ_involvement")
    if t.startswith("pT4") or other & {"bladder_wall_with_mucosal_invo", "bowel_wall_with_mucosal_involv"}:
        return "IVA", "Invazija sluznice mokraćne bešike i/ili creva"
    if n in ("pN2mi",):
        return "IIIC2i", "Mikrometastaze u paraaortnim limfnim čvorovima"
    if n.startswith("pN2"):
        return "IIIC2ii", "Makrometastaze u paraaortnim limfnim čvorovima"
    if n == "pN1mi":
        return "IIIC1i", "Mikrometastaze u karličnim limfnim čvorovima"
    if n.startswith("pN1"):
        return "IIIC1ii", "Makrometastaze u karličnim limfnim čvorovima"
    if t == "pT3b" or other & {"vagina", "right_parametrium", "left_parametrium", "parametrium"}:
        return "IIIB1", "Širenje na vaginu i/ili parametrijum"
    hist, grade = _one(a, "histologic_type"), _one(a, "histologic_grade")
    if hist is None:
        return None
    aggressive = any(k in hist for k in _AGGRESSIVE) or (hist.startswith("endometrioid") and grade in ("figo_grade_3", "high_grade"))
    if hist.startswith("endometrioid") and grade not in ("figo_grade_1", "figo_grade_2", "figo_grade_3", "high_grade"):
        return None
    myo = _one(a, "myometrial_invasion")
    lvsi = _one(a, "lymphatic_and_or_vascular_invasion")
    substantial = lvsi == "present_greater_than_or_equal"
    adnexa = other & {"right_ovary", "left_ovary", "ovary", "right_fallopian_tube", "left_fallopian_tube", "fallopian_tube"}
    serosa = _one(a, "uterine_serosal_involvement") == "present"
    if adnexa or serosa or t == "pT3a":
        only_ovary = adnexa and adnexa <= {"right_ovary", "left_ovary", "ovary"} and not serosa
        if (only_ovary and not aggressive and myo != "present_outer_half" and not substantial
                and len(adnexa & {"right_ovary", "left_ovary"}) < 2):
            return "IA3", ("Endometrioidni karcinom niskog gradusa ograničen na matericu i jajnik – "
                           "proveriti uslove FIGO IA3 (jednostrano, bez rupture kapsule)")
        if serosa:
            return "IIIA2", "Zahvatanje seroze materice"
        return "IIIA1", "Širenje na jajnik ili jajovod"
    # stage I–II: molecular classification first
    pole = _one(a, "pole_status") == "mutated" or _one(a, "promise_classification") == "pole_mutated_carcinoma"
    p53 = _starts(_one(a, "p53_immunohistochemistry"), "abnormal") or \
        _one(a, "promise_classification") == "p53_abnormal_carcinoma"
    myo_present = myo in ("present_inner_half", "present_outer_half")
    if pole:
        return "IAm (POLEmut)", "POLE-mutirani karcinom, stadijum I–II"
    if p53 and myo_present:
        return "IICm (p53abn)", "p53-abnormalni karcinom sa invazijom miometrijuma, stadijum I–II"
    cervical = _one(a, "cervical_involvement") == "cervical_stromal_invasion" or t == "pT2"
    if aggressive:
        if myo_present or cervical:
            return "IIC", "Agresivni histološki tip sa invazijom miometrijuma"
        if myo in ("not_identified", "not_applicable"):
            return "IC", "Agresivni histološki tip ograničen na endometrijum / polip"
        return None
    if cervical:
        return ("IIB", "Neagresivni tip sa opsežnom LVSI") if substantial else \
            ("IIA", "Neagresivni tip sa invazijom strome grlića")
    if substantial:
        return "IIB", "Neagresivni tip sa opsežnom (substantial) LVSI"
    if myo in ("not_identified", "not_applicable"):
        return "IA1", "Neagresivni tip ograničen na endometrijum / polip"
    if myo == "present_inner_half":
        return "IA2", "Neagresivni tip, invazija manje od polovine miometrijuma, bez opsežne LVSI"
    if myo == "present_outer_half":
        return "IB", "Neagresivni tip, invazija polovine ili više miometrijuma, bez opsežne LVSI"
    return None


def figo_ovary(a, p):
    t, n, m = _tnm(a, p)
    if m == "pM1a":
        return "IVA", "Pleuralni izliv sa pozitivnom citologijom"
    if m == "pM1b":
        return "IVB", "Parenhimske / ekstraabdominalne metastaze"
    if m.startswith("pM1"):
        return "IV", "Udaljene metastaze"
    if t == "pT3c":
        return "IIIC", "Makroskopske peritonealne metastaze van karlice veće od 20 mm"
    if t == "pT3b":
        return "IIIB", "Makroskopske peritonealne metastaze van karlice do 20 mm"
    if t == "pT3a":
        return "IIIA2", "Mikroskopsko ekstrapelvično peritonealno zahvatanje"
    if n.startswith("pN1") and t.startswith(("pT1", "pT2")):
        return ({"pN1a": "IIIA1(i)", "pN1b": "IIIA1(ii)"}.get(n, "IIIA1"),
                "Pozitivni retroperitonealni limfni čvorovi uz tumor ograničen na karlicu")
    tmap = {"pT1a": "IA", "pT1b": "IB", "pT1c1": "IC1", "pT1c2": "IC2", "pT1c3": "IC3", "pT1": "I",
            "pT2a": "IIA", "pT2b": "IIB", "pT2": "II"}
    return (tmap[t], f"Na osnovu {t}") if t in tmap else None


def figo_vulva(a, p):
    t, n, m = _tnm(a, p)
    if m.startswith("pM1"):
        return "IVB", "Udaljene metastaze"
    if t.startswith("pT4") or n.startswith("pN2"):
        return "IVA", "Tumor fiksiran za karličnu kost ili fiksirani / ulcerisani regionalni čvorovi"
    if n == "pN1c":
        return "IIIC", "Regionalne metastaze sa ekstrakapsularnim širenjem"
    if n == "pN1b":
        return "IIIB", "Regionalne metastaze veće od 5 mm"
    if t == "pT3" or n in ("pN1a", "pN1mi", "pN1"):
        return "IIIA", "pT3 ili regionalne metastaze do 5 mm"
    tmap = {"pT1a": "IA", "pT1b": "IB", "pT1": "I", "pT2": "II"}
    return (tmap[t], f"Na osnovu {t}") if t in tmap else None


def figo_vagina(a, p):
    t, n, m = _tnm(a, p)
    if m.startswith("pM1"):
        return "IVB", "Udaljene metastaze"
    if t.startswith("pT4"):
        return "IVA", "Invazija sluznice mokraćne bešike / rektuma ili širenje van male karlice"
    if t.startswith("pT3") or n.startswith("pN1"):
        return "III", "Širenje do zida karlice ili regionalne metastaze"
    if t.startswith("pT2"):
        return "II", "Invazija paravaginalnih tkiva"
    if t.startswith("pT1"):
        return "I", "Tumor ograničen na vaginu"
    return None


def _figo_sarcoma(adeno):
    def fn(a, p):
        t, n, m = _tnm(a, p)
        if m.startswith("pM1"):
            return "IVB", "Udaljene metastaze"
        if t.startswith("pT4"):
            return "IVA", "Invazija mokraćne bešike i/ili rektuma"
        if n.startswith("pN1"):
            return "IIIC", "Metastaze u karličnim i/ili paraaortnim čvorovima"
        tmap = {"pT3a": "IIIA", "pT3b": "IIIB", "pT3": "III", "pT2a": "IIA", "pT2b": "IIB", "pT2": "II",
                "pT1a": "IA", "pT1b": "IB", "pT1": "I"}
        if adeno:
            tmap["pT1c"] = "IC"
        return (tmap[t], f"Na osnovu {t}") if t in tmap else None
    return fn


def figo_trophoblast(a, p):
    t, n, m = _tnm(a, p)
    if m == "pM1b":
        return "IV", "Druge udaljene metastaze"
    if m == "pM1a":
        return "III", "Metastaze u plućima"
    if t == "pT2":
        return "II", "Širenje van materice, ograničeno na genitalne strukture"
    if t == "pT1":
        return "I", "Bolest ograničena na matericu"
    return None


# ------------------------------------------------------------------ grades / scores
_GLEASON = {(3, 3): "3 + 3", (3, 4): "3 + 4", (4, 3): "4 + 3", (4, 4): "4 + 4", (3, 5): "3 + 5",
            (5, 3): "5 + 3", (4, 5): "4 + 5", (5, 4): "5 + 4", (5, 5): "5 + 5"}
_GG = {(3, 3): 1, (3, 4): 2, (4, 3): 3, (4, 4): 4, (3, 5): 4, (5, 3): 4, (4, 5): 5, (5, 4): 5, (5, 5): 5}


def isup_from_gleason(target):
    def fn(a, p):
        pr, sc = _parse(_one(a, "gleason_primary")), _parse(_one(a, "gleason_secondary"))
        if pr is None or sc is None:
            return None
        key = (int(pr), int(sc))
        if key not in _GG:
            return None
        it = p.item(target)
        txt = _GLEASON[key]
        for o in it.options:
            if txt in (o.label_en or ""):
                return o.id, f"Gleason {txt} = {sum(key)} → ISUP gradusna grupa {_GG[key]}"
        return None
    return fn


def fnclcc_grade(a, p):
    d = _parse(_one(a, "fnclcc_differentiation"))
    if d is None:
        return None
    # mitotic score: per 10 HPF (0.1734 mm²) or per mm² (x 1.7 ≈ 10 HPF)
    mit = None
    sel = _one(a, "mitotic_rate")
    if sel == "specify_mitotic_rate_per_10_hi":
        mit = _parse(a.get("mitotic_rate:specify_mitotic_rate_per_10_hi"))
    elif sel == "specify_mitotic_rate_per_mm2":
        x = _parse(a.get("mitotic_rate:specify_mitotic_rate_per_mm2"))
        mit = None if x is None else x * 1.7
    if mit is None:
        return None
    ms = 1 if mit < 10 else 2 if mit < 20 else 3
    nec = _one(a, "necrosis")
    if nec == "not_identified":
        ns = 0
    elif nec == "present":
        pct = num(a, p, "extent_of_necrosis", "specify_percentage")
        if pct is None:
            return None
        ns = 1 if pct < 50 else 2
    else:
        return None
    tot = int(d) + ms + ns
    g = "g1" if tot <= 3 else "g2" if tot <= 5 else "g3"
    return (next(o.id for o in p.item("histologic_grade").options if o.id.startswith(g)),
            f"FNCLCC: diferencijacija {int(d)} + mitoze {ms} + nekroza {ns} = {tot}")


def _gist_mitoses(a):
    if _one(a, "mitotic_rate") != "specify_mitotic_rate_per_5_mm2":
        return None
    return _parse(a.get("mitotic_rate:specify_mitotic_rate_per_5_mm2"))


def gist_grade(a, p):
    m = _gist_mitoses(a)
    if m is None:
        return None
    return ("g1_low_grade", f"{_fmt(m)} mitoza / 5 mm² (≤5)") if m <= 5 else \
        ("g2_high_grade", f"{_fmt(m)} mitoza / 5 mm² (>5)")


# AFIP / Miettinen & Lasota: (site group) -> [(size_max in mm, low_mit_risk, high_mit_risk)]
_GIST = {
    "stomach": [(20, "none", "none"), (50, "very_low_risk", "moderate_risk"),
                (100, "low_risk", "high_risk"), (None, "moderate_risk", "high_risk")],
    "small": [(20, "none", "high_risk"), (50, "low_risk", "high_risk"),
              (100, "moderate_risk", "high_risk"), (None, "high_risk", "high_risk")],
    "duodenum": [(20, "none", None), (50, "low_risk", "high_risk"), (100, None, "high_risk"),
                 (None, "high_risk", "high_risk")],
    "rectum": [(20, "none", "high_risk"), (50, "low_risk", "high_risk"), (100, None, "high_risk"),
               (None, "high_risk", "high_risk")],
}


def gist_risk(a, p):
    site = _one(a, "tumor_site")
    if site in ("stomach", "gastroesophageal_junction"):
        grp = "stomach"
    elif site in ("jejunum", "ileum", "small_intestine_nos", "meckel_diverticulum"):
        grp = "small"
    elif site == "duodenum":
        grp = "duodenum"
    elif site in ("rectum", "rectosigmoid_junction"):
        grp = "rectum"
    elif site in (None, "cannot_be_determined", "not_specified"):
        return None
    else:
        grp = "small"   # CAP GIST Table 1: sites not listed (esophagus, mesentery, peritoneum ...) use jejunum/ileum
    s, m = num(a, p, "tumor_size", "greatest"), _gist_mitoses(a)
    if s is None or m is None:
        return None
    for (mx, low, high), (_, s_low, s_high) in zip(_GIST[grp], _GIST["small"]):
        if mx is None or s <= mx:
            r = low if m <= 5 else high
            if r is None:   # "insufficient data" cell: CAP says use the jejunum/ileum criteria
                r = s_low if m <= 5 else s_high
                return r, (f"AFIP/Miettinen: {grp}, {_fmt(s)} mm, {_fmt(m)} mitoza / 5 mm² – nedovoljno podataka "
                           "za ovu lokalizaciju, primenjeni kriterijumi za jejunum/ileum (CAP)")
            return r, f"AFIP/Miettinen: {grp}, {_fmt(s)} mm, {_fmt(m)} mitoza / 5 mm²"
    return None


def net_grade(mit_item):
    def fn(a, p):
        ki = None
        k = _one(a, "ki_67_labeling_index")
        if k == "specify_ki_67_percentage":
            ki = _parse(a.get("ki_67_labeling_index:specify_ki_67_percentage"))
        elif k in ("less_than_3", "3_to_20", "greater_than_20"):
            ki = {"less_than_3": 1, "3_to_20": 10, "greater_than_20": 30}[k]
        mi = None
        mk = _one(a, mit_item)
        if mk == "specify_number_of_mitoses_per":
            mi = _parse(a.get(f"{mit_item}:specify_number_of_mitoses_per"))
        elif mk in ("less_than_2_mitoses_per_2_mm2", "2_to_20_mitoses_per_2_mm2", "greater_than_20_mitoses_per_2"):
            mi = {"less_than_2_mitoses_per_2_mm2": 1, "2_to_20_mitoses_per_2_mm2": 5,
                  "greater_than_20_mitoses_per_2": 30}[mk]
        if ki is None and mi is None:
            return None
        gk = None if ki is None else 1 if ki < 3 else 2 if ki <= 20 else 3
        gm = None if mi is None else 1 if mi < 2 else 2 if mi <= 20 else 3
        g = max(x for x in (gk, gm) if x is not None)
        basis = ", ".join(x for x in ((f"Ki-67 → G{gk}" if gk else ""), (f"mitoze → G{gm}" if gm else "")) if x)
        note = "" if (gk and gm) else " (procenjeno samo iz jednog parametra)"
        return f"g{g}_well_differentiated_neuroen", f"WHO: viši od dva gradusa – {basis}{note}"
    return fn


def ki67_range(a, p):
    if _one(a, "ki_67_labeling_index") != "specify_ki_67_percentage":
        return None
    return None   # the number itself is the answer; ranges are an alternative, nothing to suggest


def nottingham_bx(a, p):
    sc = [_parse(_one(a, i)) for i in ("tubule_formation", "nuclear_pleomorphism", "see_table_1_in_note_b")]
    if any(x is None for x in sc):
        return None
    t = int(sum(sc))
    g = 1 if t <= 5 else 2 if t <= 7 else 3
    return f"grade_{g}", f"Nottingham: {int(sc[0])} + {int(sc[1])} + {int(sc[2])} = {t}"


# ------------------------------------------------------------------ site-specific pT rules
def melanoma_pt(a, p):
    if _one(a, "maximum_tumor_thickness_in_millimeters") != "specify_in_millimeters":
        return None     # "at least" thickness gives no definitive pT
    th = num(a, p, "maximum_tumor_thickness_in_millimeters")
    ulc = _one(a, "ulceration")
    if th is None or ulc not in ("present", "not_identified"):
        return None
    # AJCC: thickness rounded to 0.1 mm, half up (2.05 -> 2.1); Python round() is half-even on binary floats
    th = float(Decimal(str(th)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
    u = ulc == "present"
    if th < 0.8:
        code = "pT1b" if u else "pT1a"
    elif th <= 1.0:
        code = "pT1b"
    elif th <= 2.0:
        code = "pT2b" if u else "pT2a"
    elif th <= 4.0:
        code = "pT3b" if u else "pT3a"
    else:
        code = "pT4b" if u else "pT4a"
    return code, f"Debljina {_fmt(th)} mm, ulceracija {'prisutna' if u else 'nije prisutna'}"


def merkel_pt(a, p):
    ext = _sel(a, "tumor_extent")
    if ext == {"no_evidence_of_primary_tumor"}:
        return "pT0", "Bez dokaza primarnog tumora"
    if ext == {"invasion_not_identified"}:
        return "pTis", "Samo intraepitelni tumor (in situ)"
    if ext & {"invades_fascia", "invades_skeletal_muscle", "invades_cartilage", "invades_bone"}:
        return "pT4", "Invazija fascije, mišića, hrskavice ili kosti"
    s = num(a, p, "maximum_tumor_dimension_in_centimeters")
    if s is None:
        return None
    return ("pT1" if s <= 20 else "pT2" if s <= 50 else "pT3"), f"Najveća dimenzija {_fmt(s)} mm"


def thyroid_pt(a, p):
    ete = _one(a, "extrathyroidal_extension")
    if ete == "present_clinical_macroscopic_a":
        return "pT3b", "Makroskopsko ekstratiroidno širenje samo u pretiroidne mišiće"
    if ete == "present_clinical_macroscopic_a_2":
        return "pT4a", "Makroskopsko širenje u potkožje, larinks, traheju, jednjak ili n. laryngeus recurrens"
    s = num(a, p, "tumor_size", "greatest")
    if s is None:
        return None
    code = "pT1a" if s <= 10 else "pT1b" if s <= 20 else "pT2" if s <= 40 else "pT3a"
    return code, f"Najveća dimenzija {_fmt(s)} mm, ograničen na štitastu žlezdu"


def kidney_pt(a, p):
    ext = _sel(a, "tumor_extent")
    if any(e.startswith(("extends_beyond_renal_gerota", "directly_invades_adrenal")) for e in ext):
        return "pT4", "Širenje van Gerotine fascije / direktna invazija nadbubrega"
    if any(e.startswith(("extends_into_perinephric", "extends_into_renal_sinus", "extends_into_pelvicalyceal",
                         "extends_into_renal_vein")) for e in ext):
        return "pT3a", "Perinefrično / sinusno masno tkivo, pijelokaliksni sistem ili renalna vena"
    if "limited_to_kidney" not in ext:
        return None
    s = None
    # v0.57: CAP Kidney records the (largest) tumour under "If multiple tumors are present, document the size of
    # the largest tumor" – before, that item was missed and no size-based pT was suggested
    for k in ("if_multiple_tumors_are_present_document", "tumor_size", "greatest_dimension_in_centimeters",
              "greatest_dimension_in_centimet"):
        s = s or num(a, p, k)
    if s is None:
        for it in p.items():
            if it.id.startswith("greatest_dimension") and "other" not in it.id:
                s = num(a, p, it.id)
                if s is not None:
                    break
    if s is None:
        return None
    code = "pT1a" if s <= 40 else "pT1b" if s <= 70 else "pT2a" if s <= 100 else "pT2b"
    return code, f"Ograničen na bubreg, {_fmt(s)} mm"


def lung_pt(a, p):
    s = num(a, p, "invasive_tumor_size", "greatest")
    if s is None:
        return None
    code = ("pT1a" if s <= 10 else "pT1b" if s <= 20 else "pT1c" if s <= 30 else "pT2a" if s <= 40
            else "pT2b" if s <= 50 else "pT3" if s <= 70 else "pT4")
    return code, (f"Veličina invazivne komponente {_fmt(s)} mm – samo prema veličini; "
                  "proveriti visceralnu pleuru, bronh, satelitske čvorove i invaziju struktura")


def hcc_pt(a, p):
    ext = _sel(a, "tumor_extent")
    if any(e.startswith(("involves_a_major_branch", "involves_hepatic_vein", "perforates_visceral",
                         "directly_invades_diaphragm", "directly_invades_other")) for e in ext):
        return "pT4", "Velika grana vene porte / hepatična vena, perforacija peritoneuma ili invazija susednih organa"
    foc = _one(a, "tumor_focality")
    s = num(a, p, "tumor_size", "greatest")   # CAP Liver.HCC: only the size of VIABLE tumour is used for staging
    if s is None or foc not in ("solitary", "multiple"):
        return None
    vi = _one(a, "vascular_invasion")
    if foc == "multiple":
        return ("pT2", "Multipli tumori, nijedan veći od 50 mm") if s <= 50 else \
            ("pT3", "Multipli tumori, bar jedan veći od 50 mm")
    if s <= 20:
        return "pT1a", "Solitarni tumor 20 mm ili manji"
    if vi == "not_identified":
        return "pT1b", "Solitarni tumor veći od 20 mm bez vaskularne invazije"
    if vi in ("small_vessel_if_applicable", "present_if_applicable", "large_vessel_if_applicable"):
        return "pT2", "Solitarni tumor veći od 20 mm sa vaskularnom invazijom"
    return None


def uterus_pt(a, p):
    other = _sel(a, "other_tissue_organ_involvement")
    if other & {"bladder_wall_with_mucosal_invo", "bowel_wall_with_mucosal_involv"}:
        return "pT4", "Invazija sluznice mokraćne bešike / creva"
    if other & {"vagina", "right_parametrium", "left_parametrium", "parametrium"}:
        return "pT3b", "Zahvatanje vagine i/ili parametrijuma"
    if _one(a, "uterine_serosal_involvement") == "present" or other & {
            "right_ovary", "left_ovary", "ovary", "right_fallopian_tube", "left_fallopian_tube", "fallopian_tube"}:
        return "pT3a", "Zahvatanje seroze i/ili adneksa"
    if _one(a, "cervical_involvement") == "cervical_stromal_invasion":
        return "pT2", "Invazija strome grlića"
    myo = _one(a, "myometrial_invasion")
    if myo in ("not_identified", "present_inner_half"):
        return "pT1a", "Bez invazije ili invazija manje od polovine miometrijuma"
    if myo == "present_outer_half":
        return "pT1b", "Invazija polovine ili više miometrijuma"
    return None


def cervix_pt(a, p):
    sel = _one(a, "depth_of_stromal_invasion")
    d = num(a, p, "depth_of_stromal_invasion", "specify")
    if d is None:
        d = {"not_more_than_3_mm": 3, "greater_than_3_mm_but_not_more": 4, "greater_than_5_mm": 6}.get(sel)
    if d is None:
        return None
    if d <= 3:
        return "pT1a1", "Dubina invazije strome 3 mm ili manje (ako je tumor ograničen na grlić)"
    if d <= 5:
        return "pT1a2", "Dubina invazije strome veća od 3 mm i do 5 mm (ako je ograničen na grlić)"
    s = num(a, p, "tumor_size", "greatest")
    if s is None:
        return "pT1b", "Dubina invazije veća od 5 mm (ako je ograničen na grlić)"
    code = "pT1b1" if s <= 20 else "pT1b2" if s <= 40 else "pT1b3"
    return code, f"Dubina veća od 5 mm, najveća dimenzija {_fmt(s)} mm (ako je ograničen na grlić)"


def vulva_pt(a, p):
    s = num(a, p, "tumor_size", "greatest")
    d = num(a, p, "depth_of_invasion_in_millimeters", "specify")
    if s is None or d is None:
        return None
    if s <= 20 and d <= 1:
        return "pT1a", f"{_fmt(s)} mm, dubina invazije {_fmt(d)} mm (ograničen na vulvu / perineum)"
    return "pT1b", f"{_fmt(s)} mm, dubina invazije {_fmt(d)} mm (ograničen na vulvu / perineum)"


def oral_pt(a, p):
    s = num(a, p, "tumor_size", "greatest")
    sel = _one(a, "tumor_depth_of_invasion")
    d = num(a, p, "tumor_depth_of_invasion") if sel in ("specify_depth_in_millimeters", "at_least_in_millimeters") \
        else (0.5 if sel == "less_than_1_mm" else None)
    if s is None or d is None:
        return None
    if s <= 20:
        code = "pT1" if d <= 5 else "pT2" if d <= 10 else "pT3"
    elif s <= 40:
        code = "pT2" if d <= 10 else "pT3"
    else:
        code = "pT3" if d <= 10 else "pT4a"
    return code, f"{_fmt(s)} mm, DOI {_fmt(d)} mm (bez invazije susednih struktura)"


def salivary_pt(a, p):
    ext = _sel(a, "macroscopic_tumor_extent")
    # CAP HN.Salivary.Res 1.0.0.0 (AJCC 9) extent options carry their pT category
    if ext & {"skull_base", "pterygoid_plates", "carotid_artery_encasement"}:
        return "pT4b", "Invazija baze lobanje ili pterigoidnih nastavaka, ili obuhvatanje karotidne arterije"
    if ext & {"facial_nerve", "skin", "ear_canal"}:
        return "pT4a", "Invazija facijalnog nerva, kože ili spoljašnjeg ušnog kanala"
    if "extraparenchymal_soft_tissue" in ext and not ext & {"other", "cannot_be_determined"}:
        return "pT3", "Makroskopsko ekstraparenhimsko širenje u meka tkiva"
    s = num(a, p, "tumor_size", "greatest")
    if s is None:
        return None
    if ext and not ext <= {"no_gross_extraparenchymal_exte"}:
        return None
    code = "pT1" if s <= 20 else "pT2" if s <= 40 else "pT3"
    return code, f"{_fmt(s)} mm, bez makroskopskog ekstraparenhimskog širenja"


def sarcoma_uterus_pt(a, p):
    s = num(a, p, "tumor_size", "greatest")
    if s is None:
        return None
    return ("pT1a" if s <= 50 else "pT1b"), f"{_fmt(s)} mm (ako je tumor ograničen na matericu)"


def adenosarcoma_pt(a, p):
    sel = _one(a, "percentage_of_myometrial_invasion")
    pct = num(a, p, "percentage_of_myometrial_invasion", "specify")
    if pct is None:
        pct = {"estimated_to_be_less_than_50": 25, "estimated_to_be_50_or_greater": 75}.get(sel)
    if pct is None:
        return None
    if pct == 0:
        return "pT1a", "Bez invazije miometrijuma"
    return ("pT1b", "Invazija polovine miometrijuma ili manje") if pct <= 50 else \
        ("pT1c", "Invazija više od polovine miometrijuma")


def net_pt_luminal(colorectal=False, appendix=False):
    def fn(a, p):
        ext = _one(a, "tumor_extent")
        s = num(a, p, "tumor_size", "greatest") or num(a, p, "specify_size_of_largest_tumor_if_multipl", "greatest")
        if appendix:
            if _starts(ext, "perforates", "directly_invades"):
                return "pT4", "Perforacija visceralnog peritoneuma ili invazija drugih organa"
            if _starts(ext, "invades_subserosa"):
                return "pT3", "Invazija subseroze ili mezoapendiksa"
            if s is None:
                return None
            return ("pT1" if s <= 20 else "pT2" if s <= 40 else "pT3"), f"Najveća dimenzija {_fmt(s)} mm"
        if _starts(ext, "invades_visceral", "penetrates_visceral", "invades_other", "directly_invades"):
            return "pT4", "Invazija visceralnog peritoneuma ili drugih organa"
        if _starts(ext, "invades_through_muscularis"):
            return "pT3", "Invazija kroz muscularis propriju"
        if _starts(ext, "invades_muscularis_propria"):
            return "pT2", "Invazija muscularis proprije"
        if _starts(ext, "invades_lamina_propria", "invades_submucosa") and s is not None:
            if colorectal:
                return ("pT1a", "Lamina propria / submukoza, 10 mm ili manji") if s <= 10 else \
                    ("pT1b", "Lamina propria / submukoza, 10–20 mm") if s <= 20 else \
                    ("pT2", "Veći od 20 mm")
            return ("pT1", "Lamina propria / submukoza, 10 mm ili manji") if s <= 10 else \
                ("pT2", "Veći od 10 mm")
        return None
    return fn


_PANC_NET_T4 = {"stomach", "spleen", "colon", "adrenal_gland", "celiac_axis", "superior_mesenteric_artery",
                "superior_mesenteric_vein", "splenic_artery", "splenic_vein", "gastroduodenal_artery",
                "gastroduodenal_vein", "portal_vein"}


def panc_net_pt(a, p):
    # CAP Panc.Endo 5.0.1.0 (AJCC 9): extension first – adjacent organs / large vessel wall = pT4 at any size;
    # duodenum, ampulla, common bile duct = pT3; otherwise size while limited to the pancreas.
    ext = _sel(a, "site_involved_by_direct_tumor_extension")
    if ext & _PANC_NET_T4:
        return "pT4", "Invazija susednih organa (želudac, slezina, kolon, nadbubreg) ili zida velikih krvnih sudova"
    if ext & {"duodenum", "ampulla_of_vater", "common_bile_duct"}:
        return "pT3", "Invazija duodenuma, Faterove ampule ili holedohusa"
    s = num(a, p, "tumor_size", "greatest")
    if s is None:
        return None
    if "limited_to_pancreas" in ext:
        code = "pT1" if s <= 20 else "pT2" if s <= 40 else "pT3"
        return code, f"Ograničen na pankreas, {_fmt(s)} mm"
    code = "pT1" if s <= 20 else "pT2" if s <= 40 else "pT3"
    return code, f"{_fmt(s)} mm – samo prema veličini (proveriti invaziju duodenuma, holedohusa i susednih organa)"


def jejunum_net_pn(a, p):
    if _one(a, "large_mesenteric_masses") == "present":   # CAP Jejunum_Ileum.NET: pN2 = masses > 2 cm and/or 12+ nodes
        return "pN2", "Velike mezenterične mase (> 20 mm)"
    n = nodes_positive(a, p)
    if n is None:
        return None
    if n == 0:
        return "pN0", "Bez pozitivnih čvorova"
    return ("pN1", f"{int(n)} pozitivnih čvorova (manje od 12)") if n < 12 else \
        ("pN2", f"{int(n)} pozitivnih čvorova (12 ili više)")


def esophagus_t4(a, p):
    v = _one(a, "tumor_extent")
    if not _starts(v, "invades_adjacent_structure_or"):
        return None
    lab = next((o.label_en for o in p.item("tumor_extent").options if o.id == v), "")
    if any(k in lab for k in ("aorta", "vertebral", "airway")):
        return "pT4b", "Invazija aorte, tela pršljena ili disajnog puta"
    if any(k in lab for k in ("pleura", "pericardium", "azygos", "diaphragm", "peritoneum")):
        return "pT4a", "Invazija pleure, perikarda, v. azygos, dijafragme ili peritoneuma"
    return None


def bileduct_de_pt(a, p):
    ext = _sel(a, "tumor_extent")
    if ext & {"invades_other_adjacent_structu_7", "invades_other_adjacent_structu_8", "invades_other_adjacent_structu_9"}:
        return "pT4", "Zahvatanje celijačnog stabla, gornje mezenterične ili zajedničke hepatične arterije"
    d = _one(a, "depth_of_tumor_invasion")
    return {"less_than_5_mm": ("pT1", "Dubina invazije manja od 5 mm"),
            "5_to_12_mm": ("pT2", "Dubina invazije 5–12 mm"),
            "greater_than_12_mm": ("pT3", "Dubina invazije veća od 12 mm")}.get(d)


def panc_exo_pt(a, p):
    # CAP Panc.Exo 4.3.0.0 (AJCC 8): pT4 = celiac axis, SMA and/or common hepatic artery regardless of size;
    # pT1b = > 5 mm and LESS than 10 mm, pT1c = 10-20 mm.
    if _sel(a, "site_involved_by_direct_tumor_extension") & {"celiac_axis", "superior_mesenteric_artery",
                                                             "common_hepatic_artery"}:
        return "pT4", "Zahvatanje celijačnog stabla, gornje mezenterične arterije i/ili zajedničke hepatične arterije"
    s = num(a, p, "tumor_size", "unifocal_invasive_carcinoma_gr") or num(a, p, "tumor_size", "multifocal_invasive_carcinoma")
    if s is None:
        return None
    code = "pT1a" if s <= 5 else "pT1b" if s < 10 else "pT1c" if s <= 20 else "pT2" if s <= 40 else "pT3"
    return code, f"Najveća dimenzija invazivnog karcinoma {_fmt(s)} mm (bez zahvatanja celijačnog stabla / AMS / AHC)"


def soft_tissue_pt(region_cuts):
    def fn(a, p):
        s = num(a, p, "tumor_size", "greatest")
        if s is None:
            return None
        for mx, code in region_cuts:
            if mx is None or s <= mx:
                return code, f"Najveća dimenzija {_fmt(s)} mm"
        return None
    return fn


def gist_pt(a, p):
    s = num(a, p, "tumor_size", "greatest")
    if s is None:
        return None
    return ("pT1" if s <= 20 else "pT2" if s <= 50 else "pT3" if s <= 100 else "pT4"), f"Najveća dimenzija {_fmt(s)} mm"


def paraganglioma_pt(a, p):
    ext = _sel(a, "tumor_extent")
    if any(e.startswith("adjacent_organ") for e in ext):
        return "pT3", "Invazija okolnih organa / tkiva"
    t = _one(a, "histologic_type") or ""
    if t == "paraganglioma" or t.startswith("composite_paraganglioma"):
        return "pT2", "Simpatički paragangliom bilo koje veličine (CAP/AJCC); parasimpatički se po AJCC ne stadira"
    if not (t in ("pheochromocytoma", "micro_pheochromocytoma") or t.startswith("composite_pheochromocytoma")):
        return None
    s = num(a, p, "tumor_size", "greatest")
    if s is None:
        return None
    return ("pT1", "Feohromocitom manji od 50 mm bez ekstraadrenalne invazije") if s < 50 else \
        ("pT2", "Feohromocitom 50 mm ili veći")


# ------------------------------------------------------------------ rule table
GASTRIC_EXT = [("carcinoma_in_situ", "pTis"), ("invades_lamina_propria", "pT1a"), ("invades_muscularis_mucosae", "pT1a"),
               ("invades_submucosa", "pT1b"), ("invades_muscularis_propria", "pT2"),
               ("penetrates_subserosal", "pT3"), ("invades_serosa", "pT4a"), ("directly_invades_adjacent", "pT4b")]
ESO_EXT = [("high_grade_dysplasia", "pTis"), ("invades_lamina_propria", "pT1a"), ("invades_muscularis_mucosae", "pT1a"),
           ("invades_submucosa", "pT1b"), ("invades_muscularis_propria", "pT2"), ("invades_adventitia", "pT3")]
SI_EXT = [("high_grade_dysplasia", "pTis"), ("invades_lamina_propria", "pT1a"), ("invades_submucosa", "pT1b"),
          ("invades_muscularis_propria", "pT2"), ("invades_through_muscularis", "pT3"),
          ("extends_into_non_peritonealize", "pT3"), ("perforates_visceral", "pT4"), ("directly_invades_other", "pT4")]
GB_EXT = [("invades_lamina_propria", "pT1a"), ("invades_muscular_layer", "pT1b"),
          ("invades_perimuscular_connectiv", "pT2a"), ("invades_perimuscular_connectiv_2", "pT2b"),
          ("perforates_serosa", "pT3"), ("directly_invades_liver", "pT3")]

_N_1_2_3_6 = [(2, "pN1"), (6, "pN2"), (15, "pN3a"), (None, "pN3b")]
_N_13_4 = [(3, "pN1"), (None, "pN2")]

FIGO = {
    "cervix": {"figo_stage": figo_cervix},
    "uterus": {"figo_stage": figo_endometrium_2009, "figo_stage_2": figo_endometrium_2023},
    "ovary_ft_perit": {"figo_stage": figo_ovary},
    "vulva": {"figo_stage": figo_vulva},
    "vagina": {"figo_stage": figo_vagina},
    "uterus_sarc": {"figo_stage_for_all_sarcomas_except_adeno": _figo_sarcoma(False),
                    "figo_stage_for_adenosarcoma": _figo_sarcoma(True)},
    "trophoblast": {"figo_stage": figo_trophoblast},
}

_NET_GRADE_ITEMS = {"stomach_net": "mm2_needed_to_assign_tumor_grade", "appendix_net": "mm2_needed_to_assign_tumor_grade",
                    "colorectal_net": "mm2_needed_to_assign_tumor_grade", "jejunum_ileum_net": "mm2_needed_to_assign_tumor_grade",
                    "duodamp_net": "mitotic_rate", "panc_endo": "mitotic_rate"}

RULES: dict[str, dict] = {
    "stomach": {"pt_category": first(pt_from_extent("tumor_extent", GASTRIC_EXT)),
                "pn_category": pn_by_count(_N_1_2_3_6)},
    "esophagus": {"pt_category": first(esophagus_t4, pt_from_extent("tumor_extent", ESO_EXT)),
                  "pn_category": pn_by_count([(2, "pN1"), (6, "pN2"), (None, "pN3")])},
    "small_int": {"pt_category": pt_from_extent("tumor_extent", SI_EXT),
                  "pn_category": pn_by_count([(2, "pN1"), (None, "pN2")])},
    "gallbladder": {"pt_category": pt_from_extent("tumor_extent", GB_EXT), "pn_category": pn_by_count(_N_13_4)},
    "bileductde": {"pt_category": bileduct_de_pt, "pn_category": pn_by_count(_N_13_4)},
    "bileductph": {"pn_category": pn_by_count(_N_13_4)},
    "ampulla": {"pn_category": pn_by_count(_N_13_4)},
    "panc_exo": {"pt_category": panc_exo_pt, "pn_category": pn_by_count(_N_13_4)},
    "appendix": {"pn_category": pn_by_count([(1, "pN1a"), (3, "pN1b"), (None, "pN2")])},
    "liver_hcc": {"pt_category": hcc_pt, "pn_category": pn_by_count([(None, "pN1")])},
    "bileductih": {"pn_category": pn_by_count([(None, "pN1")])},
    "kidney": {"pt_category": kidney_pt, "pn_category": pn_by_count([(None, "pN1")])},
    "lung": {"pt_category": lung_pt},
    "thyroid": {"there_is_no_category_of_carcinoma_in_sit": thyroid_pt},
    "skin_inv_melanoma_res": {"pt_category": melanoma_pt},
    "skin_merkel": {"pt_category": merkel_pt},
    "gist": {"pt_category": gist_pt, "histologic_grade": gist_grade, "risk_assessment": gist_risk,
             "pn_category": pn_by_count([(None, "pN1")])},
    "gist_bx": {"histologic_grade": gist_grade, "risk_assessment": gist_risk},
    "soft_tissue": {"histologic_grade": fnclcc_grade,
                    "pt_category_2": soft_tissue_pt([(20, "pT1"), (40, "pT2"), (None, "pT3")]),
                    "pt_category_3": soft_tissue_pt([(50, "pT1"), (100, "pT2"), (150, "pT3"), (None, "pT4")]),
                    "pt_category_5": soft_tissue_pt([(50, "pT1"), (100, "pT2"), (150, "pT3"), (None, "pT4")]),
                    "pn_category": pn_by_count([(None, "pN1")])},
    "soft_tissue_bx": {"histologic_grade": fnclcc_grade},
    "breast_invasive_bx": {"overall_grade": nottingham_bx},
    "uterus": {"pt_category": uterus_pt},
    "cervix": {"pt_category": cervix_pt},
    "vulva": {"pt_category": vulva_pt},
    "hn_oral": {"doi_is_depth_of_invasion_and_not_tumor_t": oral_pt},
    "hn_salivary_res": {"pt_category": salivary_pt},
    "uterus_sarc": {"pt_category_2": sarcoma_uterus_pt, "pt_category_3": adenosarcoma_pt},
    "stomach_net": {"pt_category": net_pt_luminal()},
    "jejunum_ileum_net": {"pt_category": net_pt_luminal(), "pn_category": jejunum_net_pn},
    "colorectal_net": {"pt_category": net_pt_luminal(colorectal=True)},
    "appendix_net": {"pt_category": net_pt_luminal(appendix=True)},
    "panc_endo": {"pt_category": panc_net_pt},
    "paragang_pheochrom": {"pt_category": paraganglioma_pt},
}
for _pid, _mit in _NET_GRADE_ITEMS.items():
    RULES.setdefault(_pid, {})["histologic_type_and_grade"] = net_grade(_mit)
for _pid in ("stomach_net", "appendix_net", "colorectal_net", "duodamp_net", "panc_endo"):
    RULES[_pid].setdefault("pn_category", pn_by_count([(None, "pN1")]))
for _pid, _items in FIGO.items():
    RULES.setdefault(_pid, {}).update(_items)
for _pid, _target in (("prostate", "grade"), ("prostate_turp", "grade"),
                      ("prostate_needle_specimen_bx", "grade"), ("prostate_needle_case_bx", "highest_grade")):
    RULES.setdefault(_pid, {})[_target] = isup_from_gleason(_target)


# ================================================================== v0.9: remaining protocols
def has(p, iid):
    try:
        p.item(iid)
        return True
    except KeyError:
        return False


def _present(a, iid):
    return any(x.startswith("present") for x in _sel(a, iid))


def count_of(a, p, iid):
    """Number entered for an exact / at-least count item (None if not given)."""
    if not has(p, iid):
        return None
    v = _one(a, iid)
    if v is None or not v.startswith(("exact_number", "at_least")):
        return None
    return num(a, p, iid, v)


_COUNT_IDS = ("number_of_lymph_nodes_with_tumor", "total_number_of_lymph_nodes_with_tumor",
              "number_of_nodes_with_tumor", "number_of_regional_lymph_nodes_with_tumo")


def node_count(a, p):
    for iid in _COUNT_IDS:
        n = count_of(a, p, iid)
        if n is not None:
            return n
    return None


def size_mm(a, p, iid="tumor_size"):
    """Greatest dimension in mm. Since v0.57 every length of the templates is entered in mm (the option ids
    still say "centimet" where CAP had cm – see units.py)."""
    if not has(p, iid):
        return None
    return num(a, p, iid)


def node_size_mm(a, p):
    """Largest nodal deposit / node in mm (the CAP 'Specify in Centimeters' items, entered in mm since v0.57)."""
    vals = [num(a, p, iid) for iid in ("specify_in_centimeters", "specify_in_centimeters_2") if has(p, iid)]
    vals = [v for v in vals if v is not None]
    return max(vals) if vals else None


def pt_ranked(item_id, mapping, why="Na osnovu proširenosti tumora"):
    """Like pt_from_extent; a prefix ending in '$' must match the option id exactly."""
    def fn(a, p):
        chosen = _sel(a, item_id)
        best = None
        for prefix, code in mapping:
            hit = (prefix[:-1] in chosen) if prefix.endswith("$") else any(c.startswith(prefix) for c in chosen)
            if hit:
                best = code
        return (best, why) if best else None
    return fn


def _cuts(s, cuts):
    for mx, code in cuts:
        if mx is None or s <= mx:
            return code
    return None


def pn_counts(cuts, why="Broj limfnih čvorova sa tumorom"):
    def fn(a, p):
        n = node_count(a, p)
        if n is None:
            return None
        if n == 0:
            return "pN0", f"{why}: 0"
        return _cuts(n, cuts), f"{why}: {int(n)}"
    return fn


# ------------------------------------------------------------------ status / generic pN
def with_status(fn, item):
    """Regional lymph node status first (no nodes → pNX, all negative → pN0), then the rule."""
    neg = "pN0a" if any(o.code == "pN0a" for o in item.options) else "pN0"
    has_n1c = any(o.code == "pN1c" for o in item.options)

    def g(a, p):
        st = _one(a, "regional_lymph_node_status")
        if st == "not_applicable":
            return "pNX", "Regionalni limfni čvorovi nisu dostavljeni niti nađeni"
        if st and st.startswith("regional_lymph_nodes_present_a"):
            if has_n1c and _one(a, "tumor_deposits") == "present" and any(i.id == "tumor_deposits" for i in p.items()):
                return "pN1c", "Tumorski depoziti bez zahvaćenih limfnih čvorova = pN1c (AJCC/CAP)"
            return neg, "Svi pregledani limfni čvorovi bez tumora"
        return fn(a, p) if fn else None
    return g


def generic_pn(item):
    codes = {(o.code or "") for o in item.options}
    simple = {c for c in codes if c} <= {"pNX", "pN0", "pN1", "pN0(i+)"}

    def fn(a, p):
        n = node_count(a, p)
        if n is None:
            return None
        if n == 0:
            return "pN0", "Broj limfnih čvorova sa tumorom: 0"
        if simple:
            return "pN1", f"Broj limfnih čvorova sa tumorom: {int(n)} (svaka regionalna metastaza = pN1)"
        return None
    return fn


# ------------------------------------------------------------------ GI / hepatobiliary
AMPULLA_EXT = [("carcinoma_in_situ", "pTis"), ("limited_to_ampulla", "pT1a"), ("invades_beyond_sphincter", "pT1b"),
               ("invades_into_duodenal_submucos", "pT1b"), ("invades_into_muscularis_propri", "pT2"),
               ("directly_invades_pancreas", "pT3a"), ("extends_more_than_0_5", "pT3b"),
               ("extends_into_peripancreatic", "pT3b"), ("extends_into_periduodenal", "pT3b"),
               ("extends_into_duodenal_serosa", "pT3b"), ("invades_other_adjacent_organ_o_5$", "pT4"),
               ("invades_other_adjacent_organ_o_6$", "pT4"), ("invades_other_adjacent_organ_o_7$", "pT4")]

BILEPH_EXT = [("no_invasion", "pTis"), ("confined_to_bile_duct", "pT1"), ("invades_connective_tissue", "pT2a"),
              ("invades_adjacent_liver", "pT2b"), ("invades_unilateral_branches", "pT3"),
              ("invades_main_portal_vein", "pT4"), ("invades_common_hepatic_artery", "pT4")]
# Bilateral second-order biliary radicals alone are NOT pT4 in AJCC 8 / CAP BileDuctPH 4.4.0.0 (pT4 = main portal vein or
# bilateral branches, common hepatic artery, or unilateral radicals WITH contralateral vessel involvement); Bismuth IV only.

# CAP Appendix 5.1.0.0 pT list and note I: "pTis (LAMN) ... confined to the muscularis propria. Acellular mucin or mucinous
# epithelium may invade into the muscularis propria. (T1 and T2 are not applicable to LAMN ...)"; HAMN and all other types
# are staged like mucinous adenocarcinoma (acellular mucin counts as tumour: submucosa pT1, muscularis propria pT2).
_APPENDIX_BEYOND_MP = [("acellular_mucin_invades_subser", "pT3"), ("tumor_invades_through_muscular", "pT3"),
                       ("acellular_mucin_invades_viscer", "pT4a"), ("tumor_invades_visceral_periton", "pT4a"),
                       ("tumor_directly_invades_adjacen", "pT4b")]
APPENDIX_LAMN_EXT = [("tumor_invades_lamina_propria", "ptis_low_grade_appendiceal_muc"),
                     ("acellular_mucin_invades_submuc", "ptis_low_grade_appendiceal_muc"),
                     ("tumor_invades_submucosa", "ptis_low_grade_appendiceal_muc"),
                     ("acellular_mucin_invades_muscul", "ptis_low_grade_appendiceal_muc"),
                     ("tumor_invades_muscularis_propr", "ptis_low_grade_appendiceal_muc")] + _APPENDIX_BEYOND_MP
APPENDIX_OTHER_EXT = [("tumor_invades_lamina_propria", "ptis_carcinoma_in_situ"),
                      ("acellular_mucin_invades_submuc", "pT1"), ("tumor_invades_submucosa", "pT1"),
                      ("acellular_mucin_invades_muscul", "pT2"), ("tumor_invades_muscularis_propr", "pT2")] \
    + _APPENDIX_BEYOND_MP
APPENDIX_EXT = APPENDIX_OTHER_EXT


def appendix_pt(a, p):
    lamn = _one(a, "histologic_type") == "low_grade_appendiceal_mucinous"
    r = pt_ranked("tumor_extent", APPENDIX_LAMN_EXT if lamn else APPENDIX_OTHER_EXT)(a, p)
    if r and lamn and r[0].startswith("ptis"):
        return r[0], "LAMN ograničen na zid do muscularis propria = pTis (LAMN); T1 i T2 se ne primenjuju na LAMN (CAP)"
    return r


def bileductih_pt(a, p):
    ext = _sel(a, "tumor_extent")
    if any(x.startswith("directly_invades_adjacent") for x in ext):
        return "pT4", "Direktna invazija lokalnih ekstrahepatičnih struktura"
    if "involves_visceral_peritoneal_s" in ext:
        return "pT3", "Probijanje visceralnog peritoneuma"
    if "confined_to_intrahepatic_bile" in ext and len(ext) == 1:
        return "pTis", "Karcinom in situ / displazija visokog stepena"
    lvi = _one(a, "lymphatic_and_or_vascular_invasion")
    multi = _one(a, "tumor_focality") == "multiple_tumors"
    if multi:
        return "pT2", "Multipli tumori"
    if lvi == "present":    # Bojan 14 Dec 2026: keep pT2, but AJCC pT2 needs VASCULAR invasion – lymphatic alone is not pT2
        return "pT2", ("Prisutna limfovaskularna invazija: pT2 samo ako je invazija krvnih sudova (vaskularna); "
                       "samo limfatična invazija ne menja pT – proveriti")
    if "confined_to_hepatic_parenchyma" in ext:
        s = size_mm(a, p)
        if s is None or lvi != "not_identified":
            return "pT1", "Ograničen na jetru, bez vaskularne invazije"
        return ("pT1a" if s <= 50 else "pT1b"), f"Solitaran tumor {_fmt(s)} mm, bez vaskularne invazije"
    return None


def anus_pt(a, p):
    if any(x.startswith("directly_invades_adjacent") for x in _sel(a, "tumor_extent")):
        return "pT4", "Invazija susednih organa (vagina, uretra, bešika)"
    s = size_mm(a, p)
    if s is None:
        return None
    return _cuts(s, [(20, "pT1"), (50, "pT2"), (None, "pT3")]), f"Najveća dimenzija {_fmt(s)} mm"


def anus_pn(a, p):
    ext = count_of(a, p, "number_of_external_iliac_nodes_with_tumo") or 0
    other = {x for x in _sel(a, "other_regional_nodal_site_with_tumor")
             if x not in ("not_applicable", "cannot_be_determined", "other")}
    if ext and other:
        return "pN1c", "Spoljašnji ilijačni + drugi N1a čvorovi"
    if ext:
        return "pN1b", "Metastaze u spoljašnjim ilijačnim čvorovima"
    if other:
        return "pN1a", "Ingvinalni, mezorektalni, gornji rektalni, unutrašnji ilijačni ili obturatorni čvorovi"
    n = node_count(a, p)
    if n == 0:
        return "pN0", "Broj limfnih čvorova sa tumorom: 0"
    return None


def duodamp_net_pt(a, p):
    ext = _sel(a, "tumor_extent")
    s = size_mm(a, p)
    if s is None:   # CAP DuodAmp.NET: "Tumor Size" is a header; the size sits in the "largest tumor" item
        s = num(a, p, "specify_size_of_largest_tumor_if_multipl", "greatest")
    for side in ("duodenal_tumor", "ampullary_tumor"):
        sel = {x for x in ext if x.startswith(side + "_")}
        if not sel:
            continue
        if any(x.endswith(("viscer", "viscera", "other_o", "other")) for x in sel):
            return "pT4", "Invazija visceralnog peritoneuma ili drugih organa"
        if any("pancre" in x or "peripa" in x for x in sel):
            return "pT3", "Invazija pankreasa ili peripankreasnog masnog tkiva"
        if side == "duodenal_tumor":
            if "duodenal_tumor_invades_muscula" in sel or (s and s > 10):
                return "pT2", "Invazija muscularis propria ili tumor > 10 mm"
            if s is not None:
                return "pT1", f"Mukoza/submukoza, {_fmt(s)} mm"
        else:
            if sel & {"ampullary_tumor_invades_throug", "ampullary_tumor_invades_throug_2"} or (s and s > 10):
                return "pT2", "Prodor kroz sfinkter u submukozu/muscularis propria duodenuma ili tumor > 10 mm"
            if "ampullary_tumor_confined_withi" in sel and s is not None:
                return "pT1", f"Ograničen na Odijev sfinkter, {_fmt(s)} mm"
    return None


# ------------------------------------------------------------------ urinary / male genital
BLADDER_EXT = [("noninvasive_papillary", "pTa"), ("urothelial_carcinoma_in_situ", "pTis"),
               ("invades_lamina_propria", "pT1"), ("invades_superficial_muscularis", "pT2a"),
               ("invades_deep_muscularis", "pT2b"), ("invades_perivesical_soft_tissu$", "pT3a"),
               ("invades_perivesical_soft_tissu_2$", "pT3b"), ("invades_adjacent_structure$", "pT4"),
               ("invades_adjacent_structure_rec", "pT4"), ("invades_adjacent_structure_adn", "pT4"),
               ("invades_adjacent_structure_oth", "pT4"), ("invades_adjacent_structure_pro", "pT4a"),
               ("invades_adjacent_structure_sem", "pT4a"), ("invades_adjacent_structure_ute", "pT4a"),
               ("invades_adjacent_structure_vag", "pT4a"), ("invades_adjacent_structure_pel", "pT4b"),
               ("invades_adjacent_structure_abd", "pT4b")]

URETER_EXT = [("non_invasive_papillary", "pTa"), ("carcinoma_in_situ", "pTis"), ("invades_subepithelial", "pT1"),
              ("invades_muscularis$", "pT2"), ("invades_beyond_muscularis", "pT3"), ("invades_adjacent_organs", "pT4")]


def bladder_pn(a, p):
    n = node_count(a, p)
    if n is None:
        return None
    if n == 0:
        return "pN0", "Broj limfnih čvorova sa tumorom: 0"
    if n == 1:
        return "pN1", "Jedan čvor u maloj karlici (ako je zajednički ilijačni → pN3)"
    return "pN2", f"{int(n)} čvorova u maloj karlici (ako je zahvaćen zajednički ilijačni → pN3)"


def ureter_pn(a, p):
    n = node_count(a, p)
    if n is None:
        return None
    if n == 0:
        return "pN0", "Broj limfnih čvorova sa tumorom: 0"
    if n > 1:
        return "pN2", f"Multipli čvorovi sa tumorom ({int(n)})"
    s = node_size_mm(a, p)
    if s is None:
        return None
    return ("pN1" if s <= 20 else "pN2"), f"Jedan čvor, {_fmt(s)} mm"


_URETHRA_PENILE = {"": "pTa", "_2": "pTis", "_3": "pT1", "_4": "pT2", "_5": "pT2", "_7": "pT3",
                   "_8": "pT4", "_9": "pT4", "_10": "pT4"}
_URETHRA_PROST = {"": "pTa", "_2": "pTis", "_3": "pTis", "_4": "pT1", "_5": "pT2", "_6": "pT3",
                  "_7": "pT4", "_8": "pT4", "_9": "pT4"}
_URETHRA_FEMALE = {"noninvasive_urothelial_papilla": "pTa", "carcinoma_in_situ": "pTis",
                   "invades_subepithelial_connecti": "pT1", "invades_adjacent_structure_per": "pT2",
                   "invades_adjacent_structure_ant": "pT3", "invades_adjacent_structure_uri": "pT4",
                   "invades_adjacent_structure_rec": "pT4"}


def _urethra_code(a, prostatic):
    m = _one(a, "male") or ""
    base = "carcinoma_of_prostatic_urethra" if prostatic else "carcinoma_of_penile_and_bulbom"
    if m.startswith(base):
        return (_URETHRA_PROST if prostatic else _URETHRA_PENILE).get(m[len(base):])
    if not prostatic:
        return _URETHRA_FEMALE.get(_one(a, "female") or "")
    return None


def urethra_region(a, p):
    m = _one(a, "male") or ""
    if m.startswith("carcinoma_of_prostatic_urethra"):
        return "for_the_prostatic_urethra", "Karcinom prostatne uretre"
    if m.startswith("carcinoma_of_penile") or _one(a, "female"):
        return "for_the_male_penile_urethra_an", "Penilna / bulbomembranozna ili ženska uretra"
    return None


def urethra_pt(prostatic):
    def fn(a, p):
        c = _urethra_code(a, prostatic)
        return (c, "Na osnovu proširenosti tumora") if c else None
    return fn


PENIS_EXT = [("glans_penile_intraepithelial", "pTis"), ("foreskin_penile_intraepithelia", "pTis"),
             ("glans_invades_lamina", "pT1"), ("foreskin_invades_lamina", "pT1"), ("foreskin_invades_dartos", "pT1"),
             ("foreskin_invades_dermis", "pT1"), ("shaft_or_body_invades_dermis", "pT1"),
             ("shaft_or_body_invades_dartos", "pT1"), ("glans_invades_corpus_spongiosu", "pT2"),
             ("glans_invades_tunica_albuginea", "pT3"), ("glans_invades_corpus_cavernosu", "pT3"),
             ("shaft_or_body_invades_tunica_a", "pT3"), ("shaft_or_body_invades_corpus_c", "pT3"),
             ("extension_beyond_penis_invades_2$", "pT4")]


def penis_pt(a, p):
    r = pt_ranked("tumor_extent", PENIS_EXT)(a, p)
    if not r or r[0] != "pT1":
        return r
    lvi, pni = _one(a, "lymphatic_and_or_vascular_invasion"), _one(a, "perineural_invasion")
    g3 = (_one(a, "histologic_grade") or "").startswith("g3")
    if _one(a, "histologic_type") == "hpv_independent_squamous_cell_4":   # sarcomatoid = high grade (AJCC 8 pT1b)
        return "pT1b", "Subepitelna invazija, sarkomatoidni karcinom (visok gradus)"
    if "present" in (lvi, pni) or g3:
        return "pT1b", "Subepitelna invazija uz LVI, PNI ili G3"
    if lvi == "not_identified" and pni == "not_identified" and _one(a, "histologic_grade"):
        return "pT1a", "Subepitelna invazija bez LVI/PNI, nije G3"
    return r


def penis_pn(a, p):
    sites = _sel(a, "nodal_site_with_tumor")
    if _present(a, "extranodal_extension") or "pelvic" in sites:
        return "pN3", "Ekstranodalno širenje ili metastaze u karličnim čvorovima"
    n = count_of(a, p, "number_of_inguinal_lymph_nodes_with_tumo")
    if n is None:
        n = node_count(a, p)
    if n is None:
        return None
    if n == 0:
        return "pN0", "Broj limfnih čvorova sa tumorom: 0"
    if n >= 3 or _one(a, "laterality_of_inguinal_lymph_node_with_t") == "bilateral":
        return "pN2", f"{int(n)} ingvinalna čvora ili bilateralno, bez ENE"
    return "pN1", f"{int(n)} unilateralni ingvinalni čvor(a), bez ENE"


def prostate_pt(a, p):
    sv = _one(a, "seminal_vesicle_invasion") or ""
    if sv.startswith("present"):
        return "pT3b", "Invazija semenih kesica"
    epe = _one(a, "extraprostatic_extension") or ""
    if epe.startswith("present") or _one(a, "urinary_bladder_neck_invasion") == "present":
        return "pT3a", "Ekstraprostatsko širenje ili mikroskopska invazija vrata bešike"
    if epe == "not_identified" and sv in ("not_identified", "no_seminal_vesicle_present"):
        return "pT2", "Tumor ograničen na prostatu"
    return None


def testis_pt(a, p):
    ext = _sel(a, "tumor_extent")
    if not ext:
        return None
    if "invades_scrotum" in ext:
        return "pT4", "Invazija skrotuma"
    if "invades_spermatic_cord" in ext:
        return "pT3", "Direktna invazija semenične vrpce"
    if ext & {"invades_hilar_soft_tissue", "invades_epididymis", "invades_through_tunica_albugin"} \
            or _one(a, "lymphatic_and_or_vascular_invasion") == "present":
        return "pT2", "LVI ili invazija hilusa, epididimisa ili kroz tunicu albugineu"
    if ext <= {"germ_cell_neoplasia_in_situ_on"}:
        return "ptis_germ_cell_neoplasia_in_si", "Samo germinativna neoplazija in situ"
    if ext <= {"limited_to_testis", "invades_rete_testis"}:
        sem = (_one(a, "the_germinoma_family_of_tumors") or "").startswith("seminoma")
        others = any(_one(a, i) for i in ("non_seminomatous_germ_cell_tumors", "mixed_germ_cell_tumors",
                                           "mixed_germ_cell_tumor_components"))
        s = num(a, p, "tumor_size")
        if sem and not others and s is not None:
            return ("pT1a" if s < 30 else "pT1b"), f"Čist seminom, {_fmt(s)} mm, bez LVI"
        return "pT1", "Ograničen na testis (uklj. rete testis), bez LVI"
    return None


def testis_pn(count_ids):
    def fn(a, p):
        n = None
        for iid in count_ids:
            n = count_of(a, p, iid)
            if n is not None:
                break
        if n is None:
            return None
        if n == 0:
            return "pN0", "Broj limfnih čvorova sa tumorom: 0"
        s = node_size_mm(a, p)
        if s is not None and s > 50:
            return "pN3", f"Čvorna masa {_fmt(s)} mm"
        if (s is not None and s > 20) or n > 5 or _present(a, "extranodal_extension"):
            return "pN2", "Masa 20–50 mm, više od 5 pozitivnih čvorova ili ENE"
        if s is not None:
            return "pN1", f"Masa ≤ 20 mm, {int(n)} čvor(a)"
        return None
    return fn


def adrenal_pt(a, p):
    ext = _sel(a, "site_involved_by_direct_tumor_extension")
    if ext & {"kidney", "pancreas", "liver", "spleen", "diaphragm", "stomach", "large_blood_vessels",
              "other_adjacent_organs_and_stru"}:
        return "pT4", "Invazija susednih organa ili velikih krvnih sudova"
    if _sel(a, "lymphatic_and_or_vascular_invasion") & {"large_vessel_invasion_renal_ve", "large_vessel_invasion_vena_cav"}:
        return "pT4", "Tumorski tromb / invazija renalne vene ili donje šuplje vene (CAP Adrenal, napomena J)"
    if "peri_adrenal_adipose_tissue" in ext:
        return "pT3", "Invazija periadrenalnog masnog tkiva"
    s = size_mm(a, p)
    if s is None:
        return None
    return ("pT1" if s <= 50 else "pT2"), f"{_fmt(s)} mm, bez ekstraadrenalne invazije"


# ------------------------------------------------------------------ thorax
PLEURA_EXT = [("limited_to_parietal_pleura", "pT1"), ("all_ipsilateral_pleural", "pT1"),
              ("diaphragmatic_muscle", "pT2"), ("lung_parenchyma", "pT2"), ("endothoracic_fascia", "pT3"),
              ("mediastinal_fat", "pT3"), ("soft_tissues_of_chest_wall_in", "pT3"),
              ("into_but_not_through_the_peric", "pT3"), ("soft_tissues_of_chest_wall_dif", "pT4"),
              ("rib", "pT4"), ("mediastinal_organ", "pT4")]

THYMUS_EXT = [("tumor_limited_to_the_thymus", "pT1a"), ("mediastinal_fat", "pT1a"), ("mediastinal_pleura", "pT1b"),
              ("pericardium", "pT2"), ("phrenic_nerve", "pT3"), ("lung_involved", "pT3"),
              ("brachiocephalic_vein", "pT3"), ("superior_vena_cava", "pT3"), ("chest_wall", "pT3"),
              ("extrapericardial_pulmonary", "pT3"), ("ascending_aorta", "pT4"), ("aortic_arch", "pT4"),
              ("descending_aorta", "pT4"), ("arch_vessels", "pT4"), ("intrapericardial_pulmonary", "pT4"),
              ("myocardium", "pT4"), ("trachea", "pT4"), ("esophagus", "pT4")]


def pleura_pn(a, p):
    s = _sel(a, "nodal_site_with_tumor")
    if s & {"contralateral_mediastinal", "supraclavicular"}:
        return "pN2", "Kontralateralni medijastinalni ili supraklavikularni čvorovi"
    if s & {"bronchopulmonary", "hilar", "ipsilateral_mediastinal"}:
        return "pN1", "Ipsilateralni bronhopulmonalni, hilusni ili medijastinalni čvorovi"
    return ("pN0", "Broj limfnih čvorova sa tumorom: 0") if node_count(a, p) == 0 else None


def thymus_pn(a, p):
    s = _sel(a, "nodal_site_with_tumor")
    if s & {"deep_intrathoracic", "cervical"}:
        return "pN2", "Duboki intratorakalni ili cervikalni čvorovi"
    if "anterior" in s:
        return "pN1", "Prednji (peritimusni) čvorovi"
    return ("pN0", "Broj limfnih čvorova sa tumorom: 0") if node_count(a, p) == 0 else None


def lung_pn(a, p):
    side = _one(a, "specimen_laterality")
    stations = [x for iid in ("right_nodal_stations_involved", "central_nodal_stations_involved",
                              "left_nodal_stations_involved") for x in _sel(a, iid)]
    if not stations:
        return ("pN0", "Broj limfnih čvorova sa tumorom: 0") if node_count(a, p) == 0 else None
    if side not in ("right", "left"):
        return None
    me = side[0]
    n2, n1 = set(), False
    for st in stations:
        m = re.match(r"(\d+)([a-z]?)", st)
        if not m:
            continue
        no, lat = int(m.group(1)), m.group(2)
        if no == 1 or (lat in ("r", "l") and lat != me):
            return "pN3", f"Stanica {st.split('_')[0].upper()} – kontralateralna ili skalenska/supraklavikularna"
        if no >= 10:
            n1 = True
        else:
            n2.add(st.split("_")[0])
    if len(n2) > 1:
        return "pN2b", f"Više N2 stanica ({', '.join(sorted(x.upper() for x in n2))})"
    if n2:
        return "pN2a", f"Jedna N2 stanica ({next(iter(n2)).upper()})"
    if n1:
        return "pN1", "Samo ipsilateralni hilusni / intrapulmonalni čvorovi"
    return None


# ------------------------------------------------------------------ head & neck
def hn_pn(a, p):
    """AJCC 8 pathological N for HPV-unrelated head & neck carcinoma."""
    n = node_count(a, p)
    if n is None:
        return None
    if n == 0:
        return "pN0", "Broj limfnih čvorova sa tumorom: 0"
    lat = _one(a, "laterality_of_lymph_node_with_tumor")
    ene = _present(a, "extranodal_extension")
    s = node_size_mm(a, p)
    if lat is None or (s is None and not ene):
        return None
    sz = f", {_fmt(s)} mm" if s is not None else ""
    if ene:
        if n == 1 and lat == "ipsilateral" and s is not None and s <= 30:
            return "pN2a", f"Jedan ipsilateralni čvor ≤ 30 mm sa ENE{sz}"
        return "pN3b", "ENE (osim jednog ipsilateralnog čvora ≤ 30 mm)"
    if s is not None and s > 60:
        return "pN3a", f"Metastaza > 60 mm bez ENE{sz}"
    if lat in ("contralateral", "bilateral"):
        return "pN2c", f"Kontralateralni / bilateralni čvorovi ≤ 60 mm bez ENE{sz}"
    if n > 1:
        return "pN2b", f"Multipli ipsilateralni čvorovi ≤ 60 mm bez ENE{sz}"
    if s is None:
        return None
    return ("pN1" if s <= 30 else "pN2a"), f"Jedan ipsilateralni čvor bez ENE{sz}"


def _pn0_ajcc9(a, p):
    """AJCC 9 (CAP HN HPV-associated, nasopharynx, salivary): "A minimum of 6 lymph nodes is required to assign pN0"."""
    ex = count_of(a, p, "number_of_lymph_nodes_examined")
    if ex is not None and ex >= 6:
        return "pN0", f"Bez metastaza, pregledano {int(ex)} limfnih čvorova (AJCC 9: najmanje 6 za pN0)"
    return None


def hpv_oro_pn(a, p):
    n = node_count(a, p)
    if n is None:
        return None
    if n == 0:
        return _pn0_ajcc9(a, p)
    if _present(a, "extranodal_extension"):
        return ("pN2" if n <= 4 else "pN3"), f"{int(n)} čvor(a) sa definitivnim ENE"
    if _one(a, "extranodal_extension") != "not_identified":
        return None
    return ("pN1a" if n == 1 else "pN1b" if n <= 4 else "pN2"), f"{int(n)} čvor(a) bez ENE"


def salivary_pn(a, p):
    """AJCC 9 salivary gland: 1–3 nodes without ENE = pN1; > 3 nodes or any ENE = pN2."""
    n = node_count(a, p)
    if n is None:
        return None
    if n == 0:
        return _pn0_ajcc9(a, p)
    if n > 3 or _present(a, "extranodal_extension"):
        return "pN2", f"{int(n)} čvor(a){' sa definitivnim ENE' if _present(a, 'extranodal_extension') else ''}"
    if _one(a, "extranodal_extension") == "not_identified":
        return "pN1", f"{int(n)} čvor(a) bez ENE"
    return None


def nasopharynx_pn(a, p):
    n = node_count(a, p)
    if n is None:
        return None
    if n == 0:
        return _pn0_ajcc9(a, p)
    s = node_size_mm(a, p)
    if (s is not None and s > 60) or "level_iv" in _sel(a, "nodal_site_with_tumor"):
        return "pN3", "Metastaza > 60 mm ili ispod donje ivice krikoidne hrskavice (nivo IV)"
    lat = _one(a, "laterality_of_lymph_node_with_tumor")
    if lat == "bilateral":
        return "pN2", "Bilateralni cervikalni čvorovi ≤ 60 mm"
    if lat in ("ipsilateral", "contralateral") and s is not None:
        return "pN1", "Unilateralni cervikalni čvorovi ≤ 60 mm"
    return None


def oropharynx_pt(a, p):
    s = size_mm(a, p)
    if s is None:
        return None
    return _cuts(s, [(20, "pT1"), (40, "pT2"), (None, "pT3")]), \
        f"Najveća dimenzija {_fmt(s)} mm (pT3 i kod širenja na lingvalnu površinu epiglotisa; pT4 posebno)"


def skin_hn_pt(a, p):
    s = size_mm(a, p)
    if _one(a, "perineural_invasion") == "present_greater_than_or_equal":
        return "pT3", "Perineuralna invazija nerva ≥ 0,1 mm ili dublje od dermisa (CAP: pT3)"
    d = num(a, p, "tumor_depth_of_invasion")
    if d is not None and d > 6:
        return "pT3", f"Dubina invazije {_fmt(d)} mm (> 6 mm)"
    if s is None:
        return None
    if s > 40:
        return "pT3", f"Najveća dimenzija {_fmt(s)} mm (> 40 mm)"
    return ("pT1" if s <= 20 else "pT2"), \
        f"Najveća dimenzija {_fmt(s)} mm (pT3 i kod PNI, minorne erozije kosti ili dubine > 6 mm)"


# ------------------------------------------------------------------ skin
def _its(a):
    return _one(a, "macroscopic_satellite_lesion") == "present" or _one(a, "microsatellite") == "present"


def melanoma_pn(a, p):
    n = count_of(a, p, "total_number_of_lymph_nodes_with_tumor")
    st = _one(a, "regional_lymph_node_status") or ""
    if n is None and st.startswith("regional_lymph_nodes_present_a"):
        n = 0
    if n is None:
        return None
    its, matted = _its(a), _one(a, "matted_nodes") == "present"
    sn = count_of(a, p, "number_of_sentinel_lymph_nodes_with_tumo")
    occult = sn is not None and sn == n
    if n == 0:
        return ("pN1c", "Bez pozitivnih čvorova, ali sa satelitima / mikrosatelitima") if its else \
            ("pN0", "Broj limfnih čvorova sa tumorom: 0")
    if its:
        return ("pN2c" if n == 1 else "pN3c"), f"{int(n)} čvor(a) uz satelite / mikrosatelite"
    if n >= 4 or matted:
        return ("pN3a" if occult and not matted else "pN3b" if matted else "pN3"), \
            f"{int(n)} čvorova{' (srasli čvorovi)' if matted else ''}"
    sub = "a" if occult else ""
    return (f"pN1{sub}" if n == 1 else f"pN2{sub}"), \
        f"{int(n)} čvor(a){', otkriveni samo sentinel biopsijom' if occult else ''}"


def merkel_pn(a, p):
    n = count_of(a, p, "total_number_of_lymph_nodes_with_tumor")
    if _one(a, "locoregional_cutaneous_metastases") == "present":   # CAP Merkel: in-transit = pN2 / pN3
        if n == 0:
            return "pN2", "In-transit metastaza bez metastaza u limfnim čvorovima"
        if n:
            return "pN3", "In-transit metastaza i metastaze u limfnim čvorovima"
        return None
    if n is None:
        return None
    if n == 0:
        return "pN0", "Broj limfnih čvorova sa tumorom: 0"
    sn = count_of(a, p, "number_of_sentinel_lymph_nodes_with_tumo")
    if sn is not None and sn == n:
        return "pN1a(sn)", "Klinički okultne metastaze otkrivene samo sentinel biopsijom"
    return "pN1", f"{int(n)} čvor(a) – podkategoriju (a/b) odrediti prema kliničkom nalazu"


# ------------------------------------------------------------------ gynaecology
def _pick(a, p, iid, suffix):
    """Count in a merged CAP item where options exact_number{suffix} / at_least{suffix} mean one quantity."""
    v = _one(a, iid)
    if v in (f"exact_number{suffix}", f"at_least{suffix}"):
        return num(a, p, iid, v)
    return None


def _gyn_pn(pelvic_item, pa_item, itc_item):
    def fn(a, p):
        # merged CAP items (suffix _2 = micro, _3 = ITC) or, since the CAP check of 14 Dec 2026, separate count items
        pa_macro = _pick(a, p, pa_item, "")
        pa_micro = _pick(a, p, pa_item, "_2")
        if pa_micro is None:
            pa_micro = count_of(a, p, "total_number_of_para_aortic_nodes_with_micro")
        pa_itc = _pick(a, p, pa_item, "_3")
        if pa_itc is None:
            pa_itc = count_of(a, p, "total_number_of_para_aortic_nodes_with_itc")
        pel_macro = _pick(a, p, pelvic_item, "")
        pel_micro = _pick(a, p, pelvic_item, "_2")
        if pel_micro is None:
            pel_micro = count_of(a, p, "total_number_of_pelvic_nodes_with_micro")
        itc = count_of(a, p, itc_item) if itc_item else None
        if pa_macro:
            return "pN2a", "Paraaortne makrometastaze (> 2 mm)"
        if pa_micro:
            return "pN2mi", "Paraaortne mikrometastaze (0,2–2 mm)"
        if pel_macro:
            return "pN1a", "Karlične makrometastaze (> 2 mm)"
        if pel_micro:
            return "pN1mi", "Karlične mikrometastaze (0,2–2 mm)"
        if itc or pa_itc:
            return "pN0(i+)", "Samo izolovane tumorske ćelije (≤ 0,2 mm)"
        if pel_macro == 0 and pa_macro in (0, None) and pel_micro in (0, None) and pa_micro in (0, None):
            return "pN0", "Bez metastaza u karličnim / paraaortnim čvorovima"
        return None
    return fn


def vulva_pn(a, p):
    fx = _sel(a, "additional_lymph_node_findings")
    if "fixed_and_or_ulcerated_nodes" in fx:
        return "pN2", "Fiksirani ili ulcerisani regionalni čvorovi"
    if "extranodal_extension_extracaps" in fx:
        return "pN1c", "Regionalne metastaze sa ekstranodalnim širenjem"
    big = count_of(a, p, "number_of_nodes_with_metastasis_greater")
    mid = count_of(a, p, "number_of_nodes_with_metastasis_5_mm_or")
    mi = count_of(a, p, "number_of_nodes_with_micrometastasis_2_m")
    itc = count_of(a, p, "greater_than_0_2_mm_in_other_lymph_nodes")
    if big:
        return "pN1b", "Metastaza veća od 5 mm"
    if mid:
        return "pN1a", "Metastaza 2–5 mm"
    if mi:
        return "pN1mi", "Mikrometastaza 0,2–2 mm"
    if itc:
        return "pN0(i+)", "Samo izolovane tumorske ćelije"
    if big == 0 and mid == 0 and mi == 0:
        return "pN0", "Bez regionalnih metastaza"
    return None


def ovary_pn(a, p):
    big = count_of(a, p, "number_of_nodes_with_metastasis_greater")
    small = count_of(a, p, "number_of_nodes_with_metastasis_10_mm_or")
    itc = count_of(a, p, "greater_than_0_2_mm_in_other_lymph_nodes")
    if big:
        return "pN1b", "Metastaza veća od 10 mm"
    if small:
        return "pN1a", "Metastaze do 10 mm"
    if itc:
        return "pN0(i+)", "Samo izolovane tumorske ćelije"
    if big == 0 and small == 0:
        return "pN0", "Bez regionalnih metastaza"
    return None


def ovary_pt(a, p):
    foc = _one(a, "largest_extrapelvic_peritoneal_focus")
    if foc == "macroscopic_2":
        return "pT3c", "Makroskopske ekstrapelvične peritonealne metastaze > 20 mm"
    if foc == "macroscopic":
        return "pT3b", "Makroskopske ekstrapelvične peritonealne metastaze ≤ 20 mm"
    if foc == "microscopic":
        return "pT3a", "Mikroskopsko ekstrapelvično peritonealno zahvatanje"
    org = _sel(a, "any_organ_not_selected_is_either_not_inv")
    if org & {"abdominal_peritoneum", "omentum"}:
        return "pT3", "Zahvaćen abdominalni peritoneum / omentum (odrediti veličinu žarišta)"
    if org & {"pelvic_peritoneum", "other_organs_tissue"}:
        return "pT2b", "Širenje na druga karlična tkiva"
    if org & {"uterine_corpus", "uterine_cervix", "right_ovary", "left_ovary", "ovary", "right_fallopian_tube",
              "left_fallopian_tube", "fallopian_tube"}:
        return "pT2a", "Širenje / implantati na matericu, jajovode ili jajnike"
    site = _one(a, "tumor_site") or ""
    if site == "primary_peritoneum" or not site:
        return None
    if _one(a, "peritoneal_ascitic_fluid_involvement") == "malignant_cells_present":
        return "pT1c3", "Maligne ćelije u ascitesu ili peritonealnom ispirku"
    rupt = [(_one(a, f"{x}_integrity"), _one(a, f"time_of_rupture{s}"))
            for x, s in (("right_ovary", ""), ("left_ovary", "_2"), ("ovary", "_3"))]
    surf = (_one(a, "ovarian_surface_involvement") or "").startswith("present") or \
        (_one(a, "fallopian_tube_surface_involvement") or "").startswith("present")
    if surf or any(i == "capsule_ruptured" and t == "preoperative" for i, t in rupt):
        return "pT1c2", "Tumor na površini ili ruptura kapsule pre operacije"
    if any(i == "capsule_ruptured" and t == "intraoperative" for i, t in rupt):
        return "pT1c1", "Intraoperativna ruptura (surgical spill)"
    if site.startswith("bilateral"):
        return "pT1b", "Tumor ograničen na oba jajnika / jajovoda"
    if site.startswith(("right", "left")) and (_one(a, "ovarian_surface_involvement") or "") == "not_identified":
        return "pT1a", "Tumor ograničen na jedan jajnik / jajovod, površina intaktna"
    return None


def vagina_pt(a, p):
    ext = _sel(a, "any_organ_not_selected_is_either_not_inv")
    if ext & {"bladder_mucosa", "rectal_mucosa", "site_beyond_true_pelvis"}:
        return "pT4", "Invazija sluznice bešike / rektuma ili širenje van male karlice"
    if ext & {"pelvic_sidewall", "vagina_lower_third"}:
        return "pT3", "Širenje do zida karlice i/ili donje trećine vagine"
    s = size_mm(a, p)
    if "paravaginal_tissues" in ext:
        return (("pT2a" if s <= 20 else "pT2b"), f"Paravaginalna tkiva, {_fmt(s)} mm") if s is not None else \
            ("pT2", "Invazija paravaginalnih tkiva")
    if ext & {"confined_to_vaginal_wall", "confined_to_vaginal_wall_invol", "confined_to_vaginal_wall_invol_2"}:
        return (("pT1a" if s <= 20 else "pT1b"), f"Ograničen na vaginu, {_fmt(s)} mm") if s is not None else \
            ("pT1", "Tumor ograničen na vaginu")
    return None


def trophoblast_pt(a, p):
    ext = _sel(a, "any_organ_not_selected_is_either_not_inv")
    if ext & {"ovary", "fallopian_tube", "broad_ligament", "vagina"}:   # non-genital organs are M, not T (FIGO/AJCC)
        return "pT2", "Širenje na druge genitalne strukture"
    if ext == {"not_identified"}:
        return "pT1", "Tumor ograničen na matericu"
    return None


def vagina_pn(a, p):
    n = count_of(a, p, "number_of_nodes_with_tumor")
    if n:
        return "pN1", f"Metastaze u {int(n)} regionalnom(ih) čvoru(ova)"
    if count_of(a, p, "number_of_nodes_with_isolated_tumor_cell"):
        return "pN0(i+)", "Samo izolovane tumorske ćelije"
    return ("pN0", "Broj limfnih čvorova sa tumorom: 0") if n == 0 else None


# ------------------------------------------------------------------ eye
def _uvea_cat(lbd, th):
    if lbd > 18:
        return 4
    if th <= 3:
        return 1 if lbd <= 12 else 2
    if th <= 6:
        return 1 if lbd <= 9 else 2 if lbd <= 15 else 3
    if th <= 9:
        return 2 if lbd <= 12 else 3
    if th <= 12:
        return 3
    if th <= 15:
        return 3 if lbd <= 15 else 4
    return 4


def uvea_cb_pt(a, p):
    """AJCC 8 ciliary body / choroid melanoma: size category × CBI × extraocular extension."""
    lbds = [num(a, p, i) for i in ("specify_in_millimeters_3", "specify_in_millimeters_7")]
    ths = [num(a, p, i) for i in ("specify_in_millimeters_5", "specify_in_millimeters_8")]
    lbds, ths = [x for x in lbds if x is not None], [x for x in ths if x is not None]
    scl = _one(a, "scleral_involvement")
    if scl == "extrascleral_greater_than_5mm":
        return "pt4e_any_tumor_size_category_w", "Ekstraokularno širenje > 5 mm"
    if not lbds or not ths:
        return None
    lbd, th = max(lbds), max(ths)
    cat = _uvea_cat(lbd, th)
    cbi = "ciliary_body" in _sel(a, "other_ocular_structures_involved_by_tumo")
    exe = scl == "extrascleral_less_than_or_equa" or \
        bool(_sel(a, "other_ocular_structures_involved_by_tumo") & {"extrascleral_extension", "extrascleral_extension_2"})
    sub = "d" if cbi and exe else "c" if exe else "b" if cbi else "a"
    return f"pT{cat}{sub}", (f"Kategorija veličine {cat} (bazalni dijametar {_fmt(lbd)} mm, debljina {_fmt(th)} mm)"
                             f"{', zahvaćeno cilijarno telo' if cbi else ''}{', ekstraokularno ≤ 5 mm' if exe else ''}")


def uvea_pn(a, p):
    n = node_count(a, p)
    if n:
        return "pN1a", "Metastaze u regionalnim limfnim čvorovima"
    if _one(a, "discrete_tumor_deposits_in_orbit") == "present":
        return "pN1b", "Diskretni tumorski depoziti u orbiti bez pozitivnih čvorova"
    return ("pN0", "Broj limfnih čvorova sa tumorom: 0") if n == 0 else None


def retinoblastoma_pt(a, p):
    s = _sel(a, "other_ocular_structures_involved_by_tumo")
    on = _one(a, "extent_of_optic_nerve_invasion")
    if on == "to_cut_end_of_optic_nerve" or s & {"sclera_3", "orbit"}:
        return "pT4", "Ekstraokularno širenje (rez n. optikusa, episklera, orbita)"
    if "sclera_4" in s:
        return "pT3d", "Invazija u / oko intraskleralnih emisarnih kanala"
    if "sclera" in s:
        return "pT3c", "Parcijalna invazija sklere (unutrašnji deo)"
    if on == "posterior_to_lamina_cribrosa_b":
        return "pT3b", "Retrolaminarna invazija n. optikusa, rez slobodan"
    if "choroid_massive" in s:
        return "pT3a", "Masivna invazija horioideje (≥ 3 mm)"
    if s & {"iris", "angle"}:
        return "pT2b", "Invazija strome irisa i/ili trabekularne mreže / Šlemovog kanala"
    pre = on in ("anterior_to_lamina_cribrosa", "within_lamina_cribrosa")
    if "choroid_minimal" in s and pre:
        return "pT2a", "Fokalna invazija horioideje uz prelaminarno / intralaminarno zahvatanje n. optikusa"
    if on is not None and "sclera_2" not in s:
        return "pT1", "Intraokularni tumor bez značajne lokalne invazije"
    return None


# ------------------------------------------------------------------ bone / breast phyllodes
def bone_appendicular_pt(a, p):
    if _one(a, "multiple_sites") == "multifocal_tumor_discontinuous":
        return "pT3", "Diskontinuirani tumori na primarnom mestu kosti"
    s = size_mm(a, p)
    if s is None:
        return None
    return ("pT1" if s <= 80 else "pT2"), f"Najveća dimenzija {_fmt(s)} mm"


def bone_region(a, p):
    m = {"appendicular_skeleton_trunk_sk": "appendicular_skeleton_trunk_sk", "spine": "spine", "pelvis": "pelvis"}
    v = _one(a, "tumor_site")
    return (m[v], "Na osnovu lokalizacije tumora") if v in m else None


def phyllodes_pt(a, p):
    s = size_mm(a, p)
    if s is None:
        return None
    return _cuts(s, [(50, "pT1"), (100, "pT2"), (150, "pT3"), (None, "pT4")]), f"Najveća dimenzija {_fmt(s)} mm"


def thyroid_pn(a, p):
    lv = _sel(a, "nodal_level_involved")
    if not lv:
        return ("pN0a", "Pregledani čvorovi bez metastaza") if node_count(a, p) == 0 else None
    if any(x.startswith("level_vi") or x.startswith("level_vii") for x in lv) and \
            all(x.startswith(("level_vi", "level_vii")) for x in lv):
        return "pN1a", "Samo centralni čvorovi (nivo VI / VII)"
    return "pN1b", "Lateralni vratni (nivoi I–V) ili retrofaringealni čvorovi"


def breast_dcis_pt(a, p):
    return "ptis_ductal_carcinoma_in_situ", "Duktalni karcinom in situ (Paget bez DCIS → pTis(Paget))"


def breast_dcis_pn(a, p):
    macro = count_of(a, p, "number_of_lymph_nodes_with_macrometastas")
    micro = count_of(a, p, "number_of_lymph_nodes_with_micrometastas")
    if macro is None and micro is None:
        return None
    macro, micro = macro or 0, micro or 0
    tot = macro + micro
    if macro == 0 and micro:
        return "pN1mi", "Samo mikrometastaze (0,2–2 mm)"
    if tot == 0:
        return "pN0", "Bez makro- i mikrometastaza"
    if tot <= 3:
        return "pN1a", f"{int(tot)} aksilarna čvora sa metastazom"
    if tot <= 9:
        return "pN2a", f"{int(tot)} aksilarnih čvorova sa metastazom"
    return "pN3a", f"{int(tot)} aksilarnih čvorova sa metastazom"


RULES_V09 = {
    "ampulla": {"pt_category": pt_ranked("tumor_extent", AMPULLA_EXT)},
    "bileductph": {"pt_category": pt_ranked("tumor_extent", BILEPH_EXT)},
    "bileductih": {"pt_category": bileductih_pt},
    "appendix": {"pt_category": appendix_pt},
    "anus": {"pt_category": anus_pt, "pn_category": anus_pn},
    "anus_bx_tde": {"pt_category": anus_pt},
    "duodamp_net": {"pt_category": duodamp_net_pt},
    "bladder": {"pt_category": pt_ranked("tumor_extent", BLADDER_EXT), "pn_category": bladder_pn},
    "ureterrenalpelvis_res": {"pt_category": pt_ranked("tumor_extent", URETER_EXT), "pn_category": ureter_pn},
    "urethra": {"pt_category": urethra_region, "pt_category_2": urethra_pt(False), "pt_category_3": urethra_pt(True),
                "pn_category": pn_counts([(1, "pN1"), (None, "pN2")])},
    "penis": {"pt_category": penis_pt, "pn_category": penis_pn},
    "prostate": {"pt_category": prostate_pt},
    "testis": {"pt_category": testis_pt, "pn_category": testis_pn(["number_of_lymph_nodes_with_tumor"])},
    "testis_rpl": {"pn_category": testis_pn(["number_of_regional_lymph_nodes_with_tumo"])},
    "adrenal": {"there_is_no_category_of_carcinoma_in_sit": adrenal_pt},
    "pleurapericard": {"pt_category": pt_ranked("tumor_extent", PLEURA_EXT), "pn_category": pleura_pn},
    "thymus": {"pt_category": pt_ranked("site_involved_by_direct_tumor_invasion", THYMUS_EXT),
               "pn_category": thymus_pn},
    "lung": {"pn_category": lung_pn},
    "hn_larynx": {"pn_category": hn_pn},
    "hn_oral": {"pathological_ene_should_be_recorded_as_e": hn_pn},
    "hn_nasal": {"pn_category": hn_pn},
    "hn_salivary_res": {"pn_category": salivary_pn},
    "hn_skin_cutaneous": {"pt_category": skin_hn_pt, "pn_category": hn_pn},
    "hn_hpv_ind_oropharynx_hypopharynx": {"pt_category_2": oropharynx_pt, "pn_category": hn_pn},
    "hn_hpv_assoc_oropharynx_res": {"pt_category": oropharynx_pt, "pn_category": hpv_oro_pn},
    "hn_nasopharynx_res": {"pn_category": nasopharynx_pn},
    "skin_inv_melanoma_res": {"pn_category": melanoma_pn},
    "skin_merkel": {"pn_category": merkel_pn},
    "cervix": {"pn_category": _gyn_pn("total_number_of_pelvic_nodes_with_macrom", "para_aortic_nodes", "200_cells")},
    "uterus": {"pn_category": _gyn_pn("total_number_of_pelvic_nodes_with_macrom",
                                      "total_number_of_para_aortic_nodes_with_m",
                                      "clusters_of_cells_less_than_or_equal_to")},
    "vulva": {"pn_category": vulva_pn},
    "ovary_ft_perit": {"pt_category": ovary_pt, "pn_category": ovary_pn},
    "vagina": {"pt_category": vagina_pt, "pn_category": vagina_pn},
    "trophoblast": {"pt_category": trophoblast_pt},
    "uvea_mel": {"ciliary_body_and_choroid": uvea_cb_pt, "pn_category": uvea_pn},
    "retinoblastoma": {"pt_category": retinoblastoma_pt},
    "bone": {"pt_category": bone_region, "pt_category_2": bone_appendicular_pt},
    "breast_phyllodes": {"pt_category": phyllodes_pt},
    "breast_dcis": {"pt_category": breast_dcis_pt, "pn_category": breast_dcis_pn},
    "thyroid": {"pt_category_3": thyroid_pt, "pn_category": thyroid_pn},
}
for _pid, _items in RULES_V09.items():
    RULES.setdefault(_pid, {}).update(_items)


# ================================================================== v0.12: criteria checklists (AJCC 8)
# CAP leaves the anatomic extent of these sites as free text; a short checklist of the AJCC
# criteria is inserted above the pT question and the highest category reached is suggested.
_RANK = ["pTis", "pT1", "pT1a", "pT1b", "pT1c", "pT2", "pT2a", "pT2b", "pT2c", "pT3", "pT3a", "pT3b",
         "pT4", "pT4a", "pT4b", "pT4c"]


def _hi(*codes):
    codes = [c for c in codes if c]
    return max(codes, key=_RANK.index) if codes else None


def _crit(spec_id, codes):
    """codes: option id -> pT code; returns the highest code among the ticked criteria."""
    def fn(a, p):
        hit = [codes[o] for o in _sel(a, spec_id) if o in codes]
        if not hit:
            return None
        return _hi(*hit), "Najviša kategorija prema označenim AJCC kriterijumima"
    return fn


def _opts(pairs):
    return [{"id": i, "label": l} for i, l in pairs]


_T4B_HN = "Prevertebralni prostor, obuhvata karotidnu arteriju ili medijastinalne strukture"
_TIS = ("tis", "Samo karcinom in situ")
CRIT = {   # helper id -> (label, [(option id, label, code)])
    "crit_supraglottis": ("AJCC kriterijumi – supraglotis", [
        ("tis", _TIS[1], "pTis"),
        ("t1", "Ograničen na jedan podregion supraglotisa, normalna pokretljivost glasnice", "pT1"),
        ("t2", "Sluznica više od jednog susednog podregiona supraglotisa ili glotisa, ili regije van supraglotisa "
               "(baza jezika, valekula, medijalni zid piriformnog sinusa), bez fiksacije larinksa", "pT2"),
        ("t3", "Fiksacija glasnice, postkrikoidna regija, preepiglotisni ili paraglotisni prostor, "
               "ili unutrašnji korteks tiroidne hrskavice", "pT3"),
        ("t4a", "Kroz spoljašnji korteks tiroidne hrskavice ili tkiva van larinksa (traheja, meka tkiva vrata "
                "uključujući duboke spoljašnje mišiće jezika, prelaringealni mišići, štitasta žlezda, jednjak)", "pT4a"),
        ("t4b", _T4B_HN, "pT4b")]),
    "crit_glottis": ("AJCC kriterijumi – glotis", [
        ("tis", _TIS[1], "pTis"),
        ("t1a", "Ograničen na jednu glasnicu (može zahvatiti prednju ili zadnju komisuru), normalna pokretljivost", "pT1a"),
        ("t1b", "Zahvata obe glasnice, normalna pokretljivost", "pT1b"),
        ("t2", "Širenje na supraglotis i/ili subglotis, i/ili smanjena pokretljivost glasnice", "pT2"),
        ("t3", "Fiksacija glasnice, paraglotisni prostor i/ili unutrašnji korteks tiroidne hrskavice", "pT3"),
        ("t4a", "Kroz spoljašnji korteks tiroidne hrskavice ili tkiva van larinksa (traheja, krikoidna hrskavica, "
                "meka tkiva vrata, prelaringealni mišići, štitasta žlezda, jednjak)", "pT4a"),
        ("t4b", _T4B_HN, "pT4b")]),
    "crit_subglottis": ("AJCC kriterijumi – subglotis", [
        ("tis", _TIS[1], "pTis"),
        ("t1", "Ograničen na subglotis", "pT1"),
        ("t2", "Širenje na glasnicu(e), normalna ili smanjena pokretljivost", "pT2"),
        ("t3", "Fiksacija glasnice, paraglotisni prostor i/ili unutrašnji korteks tiroidne hrskavice", "pT3"),
        ("t4a", "Kroz krikoidnu ili tiroidnu hrskavicu i/ili tkiva van larinksa (traheja, meka tkiva vrata, "
                "prelaringealni mišići, štitasta žlezda, jednjak)", "pT4a"),
        ("t4b", _T4B_HN, "pT4b")]),
    "crit_maxillary": ("AJCC kriterijumi – maksilarni sinus", [
        ("tis", _TIS[1], "pTis"),
        ("t1", "Ograničen na sluznicu maksilarnog sinusa, bez erozije ili destrukcije kosti", "pT1"),
        ("t2", "Erozija ili destrukcija kosti, uključujući tvrdo nepce i/ili srednji nosni hodnik "
               "(osim zadnjeg zida sinusa i pterigoidnih nastavaka)", "pT2"),
        ("t3", "Kost zadnjeg zida maksilarnog sinusa, potkožno tkivo, pod ili medijalni zid orbite, "
               "pterigoidna jama ili etmoidni sinusi", "pT3"),
        ("t4a", "Prednji sadržaj orbite, koža obraza, pterigoidni nastavci, infratemporalna jama, "
                "lamina cribrosa, sfenoidni ili frontalni sinus", "pT4a"),
        ("t4b", "Apeks orbite, dura, mozak, srednja lobanjska jama, kranijalni nervi osim V2, nazofarinks ili klivus",
         "pT4b")]),
    "crit_nasal_ethmoid": ("AJCC kriterijumi – nosna duplja i etmoidni sinus", [
        ("tis", _TIS[1], "pTis"),
        ("t1", "Ograničen na jedan podregion, sa ili bez invazije kosti", "pT1"),
        ("t2", "Dva podregiona jedne regije ili širenje na susednu regiju unutar nazoetmoidnog kompleksa, "
               "sa ili bez invazije kosti", "pT2"),
        ("t3", "Medijalni zid ili pod orbite, maksilarni sinus, nepce ili lamina cribrosa", "pT3"),
        ("t4a", "Prednji sadržaj orbite, koža nosa ili obraza, minimalno širenje u prednju lobanjsku jamu, "
                "pterigoidni nastavci, sfenoidni ili frontalni sinus", "pT4a"),
        ("t4b", "Apeks orbite, dura, mozak, srednja lobanjska jama, kranijalni nervi osim V2, nazofarinks ili klivus",
         "pT4b")]),
    "crit_nasopharynx": ("AJCC kriterijumi – nazofarinks", [
        ("tis", _TIS[1], "pTis"),
        ("t1", "Ograničen na nazofarinks, ili širenje na orofarinks i/ili nosnu duplju bez zahvatanja "
               "parafaringealnog prostora", "pT1"),
        ("t2", "Parafaringealni prostor i/ili susedna meka tkiva (medijalni ili lateralni pterigoidni mišić, "
               "prevertebralni mišići)", "pT2"),
        ("t3", "Koštane strukture baze lobanje, vratni pršljen, pterigoidne strukture i/ili paranazalni sinusi", "pT3"),
        ("t4", "Intrakranijalno širenje, kranijalni nervi, hipofarinks, orbita, parotidna žlezda i/ili opsežna "
               "infiltracija mekih tkiva lateralno od lateralnog pterigoidnog mišića", "pT4")]),
    "crit_hypopharynx": ("AJCC kriterijumi – hipofarinks (veličina se uzima iz polja „Veličina tumora”)", [
        ("tis", _TIS[1], "pTis"),
        ("t1", "Ograničen na jedan podregion hipofarinksa", "pT1"),
        ("t2", "Više od jednog podregiona hipofarinksa ili susedna regija, bez fiksacije hemilarinksa", "pT2"),
        ("t3", "Fiksacija hemilarinksa ili širenje na sluznicu jednjaka", "pT3"),
        ("t4a", "Tiroidna ili krikoidna hrskavica, hioidna kost, štitasta žlezda, mišićni sloj jednjaka ili meko "
                "tkivo centralnog kompartmana (prelaringealni mišići, potkožno masno tkivo)", "pT4a"),
        ("t4b", "Prevertebralna fascija, obuhvata karotidnu arteriju ili medijastinalne strukture", "pT4b")]),
    "crit_mucosal_melanoma": ("AJCC kriterijumi – mukozni melanom", [
        ("t3", "Ograničen na sluznicu i neposredno ispod nje meko tkivo", "pT3"),
        ("t4a", "Duboko meko tkivo, hrskavica, kost ili koža iznad tumora", "pT4a"),
        ("t4b", "Mozak, dura, baza lobanje, donji kranijalni nervi (IX–XII), mastikatorni prostor, karotidna "
                "arterija, prevertebralni prostor ili medijastinalne strukture", "pT4b")]),
}
_CRIT_PLACE = {   # protocol -> [(helper id, insert before / target item)]
    "hn_larynx": [("crit_supraglottis", "pt_category_2"), ("crit_glottis", "pt_category_3"),
                  ("crit_subglottis", "pt_category_4")],
    "hn_nasal": [("crit_maxillary", "pt_category_2"), ("crit_nasal_ethmoid", "pt_category_3")],
    "hn_nasopharynx_res": [("crit_nasopharynx", "pt_category")],
    "hn_hpv_ind_oropharynx_hypopharynx": [("crit_hypopharynx", "pt_category_3")],
    "hn_mucosalmelanoma_res": [("crit_mucosal_melanoma", "pt_category")],
}


def _crit_item(cid):
    label, rows = CRIT[cid]
    return {"id": cid, "label": label, "type": "multi", "options": _opts((i, l) for i, l, _ in rows),
            "hint": "Pomoćno polje BRPIS-a: označiti sve što važi; predlaže se najviša pT kategorija"}


def hypopharynx_pt(a, p):
    c = _crit("crit_hypopharynx", {i: k for i, _, k in CRIT["crit_hypopharynx"][1]})(a, p)
    s = size_mm(a, p)
    sc = None if s is None else ("pT1" if s <= 20 else "pT2" if s <= 40 else "pT3")
    code = _hi(c and c[0], sc)
    if not code:
        return None
    why = ", ".join(x for x in ((c and "AJCC kriterijumi"), (s is not None and f"veličina {_fmt(s)} mm")) if x)
    return code, f"Najviša kategorija: {why}"


# ------------------------------------------------------------------ iris melanoma
def iris_pt(a, p):
    ext = _one(a, "iris_extent")
    if not ext:
        return None
    scl = _one(a, "scleral_involvement") or ""
    if scl == "extrascleral_greater_than_5mm":
        return "pT4b", "Ekstraskleralno širenje veće od 5 mm"
    if scl == "extrascleral_less_than_or_equa":
        return "pT4a", "Ekstraskleralno širenje do 5 mm"
    if scl.startswith("intrascleral"):
        return "pT3", "Širenje u skleru"
    glaucoma = _one(a, "iris_glaucoma") == "yes"
    if ext == "iris":
        if glaucoma:
            return "pT1c", "Ograničen na iris, sekundarni glaukom"
        h = num(a, p, "iris_clock_hours")
        if h is None:
            return None
        return ("pT1a" if h <= 3 else "pT1b"), f"Ograničen na iris, {_fmt(h)} sata kazaljke"
    if glaucoma:
        return "pT2c", "Širenje na cilijarno telo i/ili horioideju, sekundarni glaukom"
    return ("pT2a", "Širenje na cilijarno telo, bez glaukoma") if ext == "ciliary_body" else \
        ("pT2b", "Širenje na cilijarno telo i horioideju, bez glaukoma")


# ------------------------------------------------------------------ bone: spine, pelvis, grade
def spine_pt(a, p):
    f = _sel(a, "spine_flags")
    if "vessels" in f:
        return "pT4b", "Makroskopska vaskularna invazija ili tumorski tromb u velikim krvnim sudovima"
    if "canal" in f:
        return "pT4a", "Širenje u kičmeni kanal"
    n = num(a, p, "spine_segments")
    if "noncontiguous" in f:
        return "pT3", "Zahvaćeni nesusedni vertebralni segmenti"
    if n is None:
        return None
    return ("pT1" if n <= 2 else "pT2" if n == 3 else "pT3"), f"{_fmt(n)} susedna vertebralna segmenta"


def pelvis_pt(a, p):
    f = _sel(a, "pelvis_flags")
    if "vessels" in f:
        return "pT4b", "Obuhvata spoljašnje ilijačne krvne sudove ili tumorski tromb u velikim karličnim sudovima"
    if "si_joint_medial" in f:
        return "pT4a", "Zahvata sakroilijačni zglob i širi se medijalno od sakralnih neuroforamena"
    seg = _one(a, "pelvis_segments")
    if seg == "3" or "si_joint" in f:   # CAP Bone: pT4 = three segments or crossing the SI joint; pT4a needs the above
        return "pT4", "Tri karlična segmenta ili prelazi sakroilijačni zglob (podkategorija nije određena)"
    if seg not in ("1", "2"):
        return None
    extra = "extraosseous" in f
    base = "pT1" if seg == "1" and not extra else "pT3" if seg == "2" and extra else "pT2"
    s = size_mm(a, p)
    why = f"{seg} segment(a), {'sa' if extra else 'bez'} ekstraosealnog širenja"
    if s is None:
        return base, why
    return base + ("a" if s <= 80 else "b"), why + f", {_fmt(s)} mm"


_BONE_HIGH = ("osteogenic_tumors_low_grade_ce_2", "osteogenic_tumors_parosteal_os_2", "osteogenic_tumors_conventional",
              "osteogenic_tumors_telangiectat", "osteogenic_tumors_small_cell_o", "osteogenic_tumors_high_grade_s",
              "osteogenic_tumors_secondary_os", "chondrogenic_tumors_dedifferen", "chondrogenic_tumors_mesenchyma",
              "undifferentiated_small_round_c", "undifferentiated_small_round_c_2", "undifferentiated_small_round_c_3",
              "undifferentiated_small_round_c_4", "notochordal_tumors_poorly_diff",
              "notochordal_tumors_dedifferent", "epithelial_tumors_dedifferenti",
              "fibrogenic_fibrohistiocytic_hi_2", "fibrogenic_fibrohistiocytic_hi_3",
              # CAP Bone note F grade 3 list: leiomyosarcoma, rhabdomyosarcoma, UPS of bone (resection and biopsy ids)
              "other_mesenchymal_tumors_or_tu", "other_mesenchymal_tumors_or_tu_2", "other_mesenchymal_tumors_or_tu_4",
              "other_mesenchymal_or_tumors_of", "other_mesenchymal_or_tumors_of_2", "other_mesenchymal_or_tumors_of_4")
_BONE_LOW = ("osteogenic_tumors_low_grade_ce", "osteogenic_tumors_parosteal_os", "chondrogenic_tumors_atypical_c",
             "chondrogenic_tumors_clear_cell")
_BONE_INTERMEDIATE = ("osteogenic_tumors_periosteal_o",)
_BONE_UNGRADED = ("chondrogenic_tumors_synovial_c", "osteogenic_tumors_osteoblastom", "fibrogenic_fibrohistiocytic_hi_4",
                  "fibrogenic_fibrohistiocytic_hi_5", "fibrogenic_fibrohistiocytic_hi_6", "vascular_tumors_epithelioid_he",
                  "epithelial_tumors_osteofibrous", "notochordal_tumors_conventiona",
                  # CAP Bone note F: periosteal chondrosarcoma and adamantinoma are not graded
                  "chondrogenic_tumors_periosteal", "epithelial_tumors_adamantinoma")


def bone_grade(a, p):
    t = _one(a, "histologic_type") or ""
    if t in ("chondrogenic_tumors_chondrosar", "chondrogenic_tumors_chondrosar_2"):
        g = _one(a, "chondrosarcoma_grade")
        m = {"1": "g1_well_differentiated_low_gra", "2": "g2_moderately_differentiated_h",
             "3": "g3_poorly_differentiated_high"}
        return (m[g], f"Hondrosarkom, histološki gradus {g}") if g in m else None
    if t in _BONE_HIGH:
        return "g3_poorly_differentiated_high", "Gradus određen histološkim tipom: visok gradus (SZO)"
    if t in _BONE_INTERMEDIATE:
        return "g2_moderately_differentiated_h", "Periostalni osteosarkom: srednji gradus (SZO)"
    if t in _BONE_LOW:
        return "g1_well_differentiated_low_gra", "Gradus određen histološkim tipom: nizak gradus (SZO)"
    if t == "vascular_tumors_angiosarcoma":
        return "ungraded_tumor_not_applicable", "Angiosarkom kosti se ne graduira; uvek se smatra visokog gradusa (CAP)"
    if t in _BONE_UNGRADED:
        return "ungraded_tumor_not_applicable", "Ovaj tip tumora se ne graduira"
    return None


# ------------------------------------------------------------------ soft tissue: visceral organs, orbit
def st_visceral_pt(a, p):
    n = num(a, p, "visceral_sites")
    if n is not None and n >= 2:
        return ("pT4a" if n == 2 else "pT4b" if n <= 5 else "pT4c"), f"Multifokalni tumor, {_fmt(n)} žarišta"
    m = {"confined": ("pT1", "Ograničen na organ"), "serosa": ("pT2a", "Invazija seroze ili visceralnog peritoneuma"),
         "beyond": ("pT2b", "Širenje van seroze (mezenterijum)"), "organ": ("pT3", "Invazija drugog organa")}
    return m.get(_one(a, "visceral_extent"))


def st_orbit_pt(a, p):
    e = _one(a, "orbit_extent")
    if e == "globe":
        return "pT4", "Invazija bulbusa ili periorbitalnih struktura"
    if e == "bone":
        return "pT3", "Invazija koštanih zidova orbite"
    if e != "none":
        return None
    s = size_mm(a, p)
    return None if s is None else (("pT1" if s <= 20 else "pT2"), f"{_fmt(s)} mm, bez invazije kostiju i bulbusa")


_YESNO = _opts([("no", "Ne"), ("yes", "Da")])
EXTRA_V12 = {
    "uvea_mel": [("iris", [
        {"id": "iris_extent", "label": "Melanom irisa – proširenost", "type": "choice",
         "hint": "Pomoćno polje BRPIS-a, samo za melanom irisa (pT iz AJCC 8)",
         "options": _opts([("iris", "Ograničen na iris"), ("ciliary_body", "Širi se na cilijarno telo"),
                           ("ciliary_body_choroid", "Širi se na cilijarno telo i horioideju")])},
        {"id": "iris_clock_hours", "label": "Melanom irisa – veličina u satima kazaljke", "type": "number",
         "unit": "h", "show_if": {"item": "iris_extent", "in": ["iris"]}},
        {"id": "iris_glaucoma", "label": "Melanom irisa – sekundarni glaukom", "type": "choice", "options": _YESNO,
         "show_if": {"item": "iris_extent", "in": ["iris", "ciliary_body", "ciliary_body_choroid"]}}])],
    "bone": [
        ("pt_category_3", [
            {"id": "spine_segments", "label": "Kičma – broj zahvaćenih susednih vertebralnih segmenata", "type": "number",
             "hint": "Segmenti po AJCC: desni pedikl, desna polovina tela, leva polovina tela, levi pedikl, zadnji elementi"},
            {"id": "spine_flags", "label": "Kičma – dodatni nalazi", "type": "multi", "options": _opts([
                ("noncontiguous", "Zahvaćeni nesusedni segmenti"), ("canal", "Širenje u kičmeni kanal"),
                ("vessels", "Makroskopska vaskularna invazija ili tumorski tromb u velikim krvnim sudovima")])}]),
        ("pt_category_4", [
            {"id": "pelvis_segments", "label": "Karlica – broj zahvaćenih karličnih segmenata", "type": "choice",
             "hint": "Segmenti po AJCC: ilijačno krilo, acetabulum, pubis/ishijum, sakrum",
             "options": _opts([("1", "1"), ("2", "2"), ("3", "3 ili više")])},
            {"id": "pelvis_flags", "label": "Karlica – dodatni nalazi", "type": "multi", "options": _opts([
                ("extraosseous", "Ekstraosealno širenje"), ("si_joint", "Prelazi sakroilijačni zglob"),
                ("si_joint_medial", "Zahvata sakroilijačni zglob i širi se medijalno od sakralnih neuroforamena"),
                ("vessels", "Obuhvata spoljašnje ilijačne krvne sudove ili tumorski tromb u velikim karličnim sudovima")])}]),
        ("histologic_grade", [
            {"id": "chondrosarcoma_grade", "label": "Hondrosarkom – histološki gradus (1–3)", "type": "choice",
             "options": _opts([("1", "Gradus 1"), ("2", "Gradus 2"), ("3", "Gradus 3")]),
             "show_if": {"item": "histologic_type",
                         "in": ["chondrogenic_tumors_chondrosar", "chondrogenic_tumors_chondrosar_2"]}}])],
    "soft_tissue": [
        ("pt_category_4", [
            {"id": "visceral_extent", "label": "Visceralni organi – proširenost", "type": "choice", "options": _opts([
                ("confined", "Ograničen na organ"), ("serosa", "Invazija seroze ili visceralnog peritoneuma"),
                ("beyond", "Širenje van seroze (mezenterijum)"), ("organ", "Invazija drugog organa")])},
            {"id": "visceral_sites", "label": "Visceralni organi – broj žarišta (multifokalni tumor)", "type": "number"}]),
        ("pt_category_6", [
            {"id": "orbit_extent", "label": "Orbita – proširenost", "type": "choice", "options": _opts([
                ("none", "Bez invazije koštanih zidova i bulbusa"), ("bone", "Invazija koštanih zidova orbite"),
                ("globe", "Invazija bulbusa ili periorbitalnih struktura (kapak, konjunktiva, temporalna jama, "
                          "nosna duplja, paranazalni sinusi, CNS)")])}])],
}
for _pid, _places in _CRIT_PLACE.items():
    for _cid, _target in _places:
        EXTRA_V12.setdefault(_pid, []).append((_target, [_crit_item(_cid)]))
        RULES.setdefault(_pid, {})[_target] = _crit(_cid, {i: k for i, _, k in CRIT[_cid][1]})
RULES["hn_hpv_ind_oropharynx_hypopharynx"]["pt_category_3"] = hypopharynx_pt
RULES.setdefault("uvea_mel", {})["iris"] = iris_pt
RULES.setdefault("bone", {}).update({"pt_category_3": spine_pt, "pt_category_4": pelvis_pt,
                                     "histologic_grade": bone_grade})
RULES.setdefault("soft_tissue", {}).update({"pt_category_4": st_visceral_pt, "pt_category_6": st_orbit_pt})


# ================================================================== v0.13: rules that the CAP notes define
# Grade (or "not applicable") fixed by histologic type, and other note-level definitions that
# override the general rule. Every explanation names the source note.
_NEC = ("large_cell_neuroendocrine_carc", "small_cell_neuroendocrine_carc", "neuroendocrine_carcinoma",
        "high_grade_neuroendocrine_carc", "neuroendocrine_carcinoma_nos")
_W_NEC = "Ova shema gradiranja se ne primenjuje na slabo diferentovane neuroendokrine karcinome (CAP, napomena o gradusu)"
_W_SRC = "Karcinom prstenastih ćelija: gradus 3 po konvenciji (CAP, napomena o gradusu)"


def by_type(grade_item, rules):
    """rules: [(type item, type option ids, grade option id, explanation)] – first match wins."""
    def fn(a, p):
        for t_item, ids, target, why in rules:
            if _sel(a, t_item) & set(ids):
                return target, why
        return None
    fn.grade_item = grade_item
    return fn


def _gi_rules(signet_ids=(), nec_target="not_applicable", extra=()):
    r = list(extra)
    if signet_ids:
        r.append(("histologic_type", signet_ids, "g3_poorly_differentiated", _W_SRC))
    r.append(("histologic_type", _NEC, nec_target, _W_NEC))
    return r


_UC_SUBTYPES = ("urothelial_carcinoma_micropapi", "urothelial_carcinoma_nested", "urothelial_carcinoma_large_nes",
                "urothelial_carcinoma_tubular_a", "urothelial_carcinoma_lymphoepi", "urothelial_carcinoma_plasmacyt",
                "urothelial_carcinoma_sarcomato", "urothelial_carcinoma_giant_cel", "urothelial_carcinoma_poorly_di",
                "urothelial_carcinoma_lipid_ric", "urothelial_carcinoma_clear_cel")
_W_UC = "Podtipovi invazivnog urotelnog karcinoma se gradiraju kao visokog gradusa (CAP, napomena o gradusu)"
_UTERUS_NON_ENDOMETRIOID = ("serous_carcinoma", "clear_cell_carcinoma", "dedifferentiated_carcinoma",
                            "undifferentiated_carcinoma", "carcinosarcoma", "mesonephric_like_adenocarcinom",
                            "squamous_cell_carcinoma", "gastric_type_carcinoma", "mixed_carcinoma",
                            "small_cell_neuroendocrine_carc", "large_cell_neuroendocrine_carc")
_OVARY_NOT_GRADED = ("low_grade_serous_carcinoma", "microinvasive_low_grade_serous", "high_grade_serous_carcinoma",
                     "clear_cell_carcinoma", "malignant_brenner_tumor", "dedifferentiated_carcinoma",
                     "undifferentiated_carcinoma_nos", "mesonephric_like_adenocarcinom", "carcinosarcoma")

GRADE_BY_TYPE = {
    "ampulla": by_type("histologic_grade", _gi_rules(("signet_ring_cell_carcinoma",))),
    "bileductde": by_type("histologic_grade", _gi_rules(("signet_ring_cell_carcinoma",))),
    "bileductph": by_type("histologic_grade", _gi_rules(("signet_ring_cell_carcinoma",))),
    "gallbladder": by_type("histologic_grade", _gi_rules(("signet_ring_cell_carcinoma",))),
    "panc_exo": by_type("histologic_grade", _gi_rules(("signet_ring_carcinoma",))),
    "bileductih": by_type("histologic_grade", [("other", _NEC, "not_applicable", _W_NEC)]),
    "anus": by_type("histologic_grade", _gi_rules()),
    "anus_bx_tde": by_type("histologic_grade", _gi_rules()),
    "appendix": by_type("histologic_grade", [
        ("histologic_type", _NEC + ("goblet_cell_adenocarcinoma",), "not_applicable",
         "Gradiranje se ne primenjuje na neuroendokrini karcinom i adenokarcinom peharastih ćelija (CAP)"),
        ("histologic_type", ("low_grade_appendiceal_mucinous",), "g1_well_differentiated",
         "LAMN odgovara G1 (CAP Appendix, napomena D)"),
        ("histologic_type", ("high_grade_appendiceal_mucinou",), "g2_moderately_differentiated",
         "HAMN odgovara G2 (CAP Appendix, napomena D)"),
        ("histologic_type", ("signet_ring_cell_carcinoma",), "g3_poorly_differentiated",
         "Karcinom prstenastih ćelija je G3 (CAP Appendix, napomena D: G3 obično sa komponentom prstenastih ćelija)")]),
    "colorectal_bx": by_type("histologic_grade", [
        ("histologic_type", ("signet_ring_cell_carcinoma", "micropapillary_carcinoma", "adenosquamous_carcinoma"),
         "g3_poorly_differentiated",
         "Prstenasto-ćelijski, mikropapilarni i adenoskvamozni tip su visokog gradusa (CAP; SZO Digestive 6. izd.)"),
        ("histologic_type", ("medullary_adenocarcinoma",), "not_applicable",
         "Medularni karcinom: gradus nije primenljiv (SZO Digestive 6. izd.)"),
        ("histologic_type", _NEC, "not_applicable", _W_NEC)]),
    "colorectal_res": by_type("grade", [
        ("histologic_type", ("signet", "micropapillary", "adenosquamous"), "g3",
         "Prstenasto-ćelijski, mikropapilarni i adenoskvamozni tip su visokog gradusa (CAP; SZO Digestive 6. izd.)"),
        ("histologic_type", ("medullary",), "na", "Medularni karcinom: gradus nije primenljiv (SZO Digestive 6. izd.)"),
        ("histologic_type", ("lcnec", "scnec"), "na", _W_NEC)]),
    "esophagus": by_type("histologic_grade", [
        ("histologic_type", ("adenoid_cystic_carcinoma", "mucoepidermoid_carcinoma", "g1_well_differentiated_neuroen",
                             "g2_well_differentiated_neuroen", "g3_well_differentiated_neuroen") + _NEC,
         "not_applicable", "Gradus se ne primenjuje na adenoidno-cistični, mukoepidermoidni karcinom, NET i NEC (CAP)"),
        ("histologic_type", ("undifferentiated_carcinoma",), "g3_poorly_differentiated_undif",
         "Nediferentovani karcinom se stadira kao G3 skvamocelularni karcinom (CAP)")]),
    "cervix": by_type("histologic_grade", [
        ("histologic_type", ("small_cell_neuroendocrine_carc", "large_cell_neuroendocrine_carc",
                             "neuroendocrine_carcinoma_nos"), "g3_poorly_differentiated",
         "Neuroendokrini karcinomi visokog gradusa su po definiciji gradus 3 (CAP)")]),
    "vagina": by_type("histologic_grade", [
        ("histologic_type", ("undifferentiated_carcinoma",), "not_applicable",
         "Nediferentovani karcinom se ne gradira (CAP)")]),
    "uterus": by_type("histologic_grade", [
        ("histologic_type", _UTERUS_NON_ENDOMETRIOID, "high_grade",
         "FIGO gradus važi samo za endometrioidni karcinom; svi ostali tipovi (i mešoviti sa seroznom ili svetloćelijskom "
         "komponentom) su visokog gradusa (CAP)")]),
    "uterus_sarc": by_type("histologic_grade", [
        ("histologic_type", ("endometrial_stromal_sarcoma_lo",), "low_grade", "Endometrijalni stromalni sarkom niskog gradusa"),
        ("histologic_type", ("endometrial_stromal_sarcoma_hi", "undifferentiated_sarcoma"), "high_grade",
         "Endometrijalni stromalni sarkom visokog gradusa / nediferentovani sarkom")]),
    "ovary_ft_perit": by_type("histologic_grade", [
        ("histologic_type", _OVARY_NOT_GRADED, "not_applicable",
         "Serozni karcinomi (niskog i visokog gradusa su posebni tipovi), svetloćelijski, maligni Brennerov, "
         "ne-/dediferentovani, mezonefroidni karcinom i karcinosarkom se ne gradiraju (CAP)")]),
    "hn_skin_cutaneous": by_type("histologic_grade", [
        ("squamous_cell_carcinomas", ("verrucous_squamous_cell_carcin",), "not_applicable",
         "Verukozni skvamocelularni karcinom: preporučeno „nije primenljivo” kada podtip čini veći deo tumora (CAP)")]),
}
GRADE_BY_TYPE["cervix_bx"] = GRADE_BY_TYPE["cervix"]


def urothelial_grade(a, p):
    for it in p.items():
        if it.id.startswith("specify_percentages"):
            continue
        if any(o.id in _UC_SUBTYPES for o in it.options) and _sel(a, it.id) & set(_UC_SUBTYPES):
            return "high_grade", _W_UC
    return None


def immature_teratoma_two_tier(a, p):
    g = _one(a, "3_tier_grading_system")
    m = {"grade_1": ("low_grade", "Gradus 1 = niskog gradusa"), "grade_2": ("high_grade", "Gradus 2 i 3 = visokog gradusa"),
         "grade_3": ("high_grade", "Gradus 2 i 3 = visokog gradusa")}
    return (m[g][0], m[g][1] + " (CAP, dvostepeni sistem za nezreli teratom)") if g in m else None


def mesothelioma_grade(a, p):
    t = _one(a, "histologic_type")
    if t in ("sarcomatoid_mesothelioma", "biphasic_mesothelioma"):
        return "not_applicable", "Gradiranje se preporučuje samo za epiteloidni mezoteliom (SZO 2021, CAP)"
    if t != "epithelioid_mesothelioma":
        return None
    ng, nec = _one(a, "nuclear_grade"), _one(a, "necrosis")
    if ng == "1" or (ng == "2" and nec == "not_identified"):
        return "low_grade", f"Nuklearni gradus {ng}{' bez nekroze' if ng == '2' else ''}: niskog gradusa (CAP)"
    if ng == "3" or (ng == "2" and nec == "present"):
        return "high_grade", f"Nuklearni gradus {ng}{' sa nekrozom' if ng == '2' else ''}: visokog gradusa (CAP)"
    return None


def kidney_grade(a, p):
    if _one(a, "oncocytic_and_chromophobe_renal_tumors") == "chromophobe_renal_cell_carcino":
        return "not_applicable", "WHO/ISUP gradus se ne primenjuje na hromofobni karcinom (CAP, tabela gradiranja)"
    if _one(a, "collecting_duct_tumors") == "collecting_duct_carcinoma" or \
            _one(a, "molecularly_defined_renal_carcinomas") == "smarcb1_deficient_renal_medull":
        return "not_applicable", "Karcinom sabirnih kanalića / SMARCB1-deficijentni medularni karcinom: inherentno visok " \
                                 "nuklearni gradus, nuklearno gradiranje se ne koristi (CAP)"
    if _one(a, "rhabdoid_features") == "present" or _one(a, "sarcomatoid_features") == "present":
        return "g4_extreme_nuclear_pleomorphis", "Rabdoidna ili sarkomatoidna morfologija = WHO/ISUP gradus 4 po definiciji (CAP)"
    return None


_CNS_GRADE = {   # CNS WHO grade fixed by type – WHO Classification of CNS Tumours, 5th ed. (Blue Books Online,
    # definition / grading of each type). Types with a grade range or no assigned grade are left to the pathologist:
    # astrocytoma IDH-mutant, oligodendroglioma, PXA, ependymomas (except myxopapillary, subependymoma), meningioma,
    # PPTID, PTPR, SFT, MPNST; no grade assigned: MAPK-altered diffuse LGG, infant-type hemispheric glioma, HGAP,
    # astroblastoma MN1, DGONC, DLGNT, cribriform neuroepithelial tumour, CNS tumour with BCOR ITD,
    # CNS embryonal tumour NEC/NOS, desmoplastic myxoid tumour, pituicytoma / granular cell tumour / SCO.
    ("adult_type_diffuse_gliomas", "glioblastoma_idh_wildtype"): 4,
    # CAP CNS 1.0.0.1 Table 1 fixed grades missing before the CAP check of 14 Dec 2026
    ("vascular_tumors", "hemangioblastoma"): 1,
    ("tumors_of_uncertain_differentiation", "cic_rearranged_sarcoma"): 4,
    ("tumors_of_uncertain_differentiation", "ewing_sarcoma"): 4,
    ("integrated_diagnosis", "cranial_and_paraspinal_nerve_t_5"): 1,
    ("pediatric_type_diffuse_low_grade_gliomas", "diffuse_astrocytoma_myb_or_myb"): 1,
    ("pediatric_type_diffuse_low_grade_gliomas", "angiocentric_glioma"): 1,
    ("pediatric_type_diffuse_low_grade_gliomas", "polymorphous_low_grade_neuroep"): 1,
    ("pediatric_type_diffuse_high_grade_glioma", "diffuse_midline_glioma_h3_k27"): 4,
    ("pediatric_type_diffuse_high_grade_glioma", "diffuse_hemispheric_glioma_h3"): 4,
    ("pediatric_type_diffuse_high_grade_glioma", "diffuse_pediatric_type_high_gr"): 4,
    ("circumscribed_astrocytic_gliomas", "pilocytic_astrocytoma"): 1,
    ("circumscribed_astrocytic_gliomas", "subependymal_giant_cell_astroc"): 1,
    ("circumscribed_astrocytic_gliomas", "chordoid_glioma"): 2,
    ("glioneuronal_and_neuronal_tumors", "ganglioglioma"): 1,
    ("glioneuronal_and_neuronal_tumors", "gangliocytoma"): 1,
    ("glioneuronal_and_neuronal_tumors", "desmoplastic_infantile_ganglio"): 1,
    ("glioneuronal_and_neuronal_tumors", "desmoplastic_infantile_astrocy"): 1,
    ("glioneuronal_and_neuronal_tumors", "dysembryoplastic_neuroepitheli"): 1,
    ("glioneuronal_and_neuronal_tumors", "papillary_glioneuronal_tumor"): 1,
    ("glioneuronal_and_neuronal_tumors", "rosette_forming_glioneuronal_t"): 1,
    ("glioneuronal_and_neuronal_tumors", "myxoid_glioneuronal_tumor"): 1,
    ("glioneuronal_and_neuronal_tumors", "multinodular_and_vacuolating_n"): 1,
    ("glioneuronal_and_neuronal_tumors", "dysplastic_cerebellar_ganglioc"): 1,
    ("glioneuronal_and_neuronal_tumors", "central_neurocytoma"): 2,
    ("glioneuronal_and_neuronal_tumors", "extraventricular_neurocytoma"): 2,
    ("glioneuronal_and_neuronal_tumors", "cerebellar_liponeurocytoma"): 2,
    ("ependymal_tumors", "myxopapillary_ependymoma"): 2,
    ("ependymal_tumors", "subependymoma"): 1,
    ("integrated_diagnosis", "choroid_plexus_tumors_choroid"): 1,
    ("integrated_diagnosis", "choroid_plexus_tumors_atypical"): 2,
    ("integrated_diagnosis", "choroid_plexus_tumors_choroid_2"): 3,
    ("integrated_diagnosis", "medulloblastoma"): 4,
    ("molecularly_defined_medulloblastomas", "medulloblastoma_wnt_activated"): 4,
    ("molecularly_defined_medulloblastomas", "medulloblastoma_shh_activated"): 4,
    ("molecularly_defined_medulloblastomas", "medulloblastoma_shh_activated_2"): 4,
    ("molecularly_defined_medulloblastomas", "medulloblastoma_non_wnt_non_sh"): 4,
    ("integrated_diagnosis", "other_cns_embryonal_tumors_aty"): 4,
    ("integrated_diagnosis", "other_cns_embryonal_tumors_emb"): 4,
    ("integrated_diagnosis", "other_cns_embryonal_tumors_cns"): 4,
    ("integrated_diagnosis", "pineal_tumors_pineocytoma"): 1,
    ("integrated_diagnosis", "pineal_tumors_pineoblastoma"): 4,
    ("integrated_diagnosis", "cranial_and_paraspinal_nerve_t"): 1,
    ("integrated_diagnosis", "cranial_and_paraspinal_nerve_t_2"): 1,
    ("integrated_diagnosis", "cranial_and_paraspinal_nerve_t_3"): 1,
    ("integrated_diagnosis", "cranial_and_paraspinal_nerve_t_4"): 1,
    ("integrated_diagnosis", "tumors_of_the_sellar_region_ad"): 1,
    ("integrated_diagnosis", "tumors_of_the_sellar_region_pa"): 1,
}
_CNS_NOT_GRADED = ("tumors_of_the_sellar_region_pi_2",)   # PitNET: "There is no formal grading system" (WHO CNS5)


def cns_grade(a, p):
    if _one(a, "integrated_diagnosis") in _CNS_NOT_GRADED:
        return "not_applicable", "PitNET / adenom hipofize: ne postoji formalni sistem gradiranja (SZO CNS 5. izdanje)"
    hits = [g for (iid, oid), g in _CNS_GRADE.items() if oid in _sel(a, iid)]
    if not hits:
        return None
    g = max(hits)
    return f"cns_who_grade_{g}", f"CNS WHO gradus {g} određen tipom tumora (SZO klasifikacija CNS tumora, 5. izdanje)"


# ------------------------------------------------------------------ soft tissue: FNCLCC by histologic type (CAP Table 4)
_ST_DIFF = {"adipocytic_tumors_atypical_lip": 1, "adipocytic_tumors_well_differe": 1,
            # leiomyosarcoma left out: CAP Table 4 scores it 1 / 2 / 3 by subtype, which the template does not record
            "adipocytic_tumors_myxoid_lipos": 2, "fibroblastic_myofibroblastic_f_8": 2,
            "adipocytic_tumors_pleomorphic": 3, "adipocytic_tumors_dedifferenti": 3, "skeletal_muscle_tumors_pleomor": 3,
            "tumors_of_uncertain_differenti_11": 3, "chondro_osseous_tumors_mesench": 3, "chondro_osseous_tumors_extrask": 3,
            "tumors_of_uncertain_differenti_17": 3, "extrarenal_rhabdoid_tumor": 3, "undifferentiated_sarcomas_undi": 3,
            "undifferentiated_sarcomas_undi_2": 3}
_ST_HIGH = ("skeletal_muscle_tumors_alveola", "tumors_of_uncertain_differenti_18", "tumors_of_uncertain_differenti_25")
_ST_UNGRADED = ("tumors_of_uncertain_differenti_14", "tumors_of_uncertain_differenti_15", "tumors_of_uncertain_differenti_12",
                "tumors_of_uncertain_differenti_13", "tumors_of_uncertain_differenti_16", "fibroblastic_myofibroblastic_f_9",
                "fibroblastic_myofibroblastic_f_10")
_ST_ANGIO = ("vascular_tumors_epithelioid_an", "vascular_tumors_radiation_asso", "vascular_tumors_lymphedema_ass",
             "vascular_tumors_angiosarcoma_n")


def st_differentiation(a, p):
    t = _one(a, "histologic_type")
    if t not in _ST_DIFF:
        return None
    score = _ST_DIFF[t]
    if t == "adipocytic_tumors_myxoid_lipos":
        pct = num(a, p, "percentage_of_hypercellular_areas")
        if pct is not None and pct >= 5:
            # cutoff >= 5 % is the WHO definition of high grade; CAP Table 4 names no cutoff (Bojan 14 Dec 2026: keep it)
            return "3", (f"Miksoidni liposarkom visokog gradusa (hipercelularna područja {_fmt(pct)}%, "
                         "granica ≥ 5% prema SZO) – skor 3 (CAP tabela 4)")
    return str(score), f"Skor diferencijacije prema histološkom tipu: {score} (CAP, tabela 4 FNCLCC)"


def st_grade_by_type(a, p):
    t = _one(a, "histologic_type")
    if t in _ST_HIGH:
        return "g3_total_differentiation_mitot", "Po definiciji visokog gradusa (CAP: DSRCT, alveolarni rabdomiosarkom, " \
                                                 "intimalni sarkom)"
    if t in _ST_UNGRADED:
        return "ungraded_sarcoma_not_applicabl", "FNCLCC gradus se ne dodeljuje ovom tipu (CAP, napomena o gradusu)"
    if t in _ST_ANGIO:
        return "ungraded_sarcoma_not_applicabl", "Angiosarkom se ne gradira; svi se klinički smatraju visokog gradusa (CAP)"
    if t == "fibroblastic_myofibroblastic_f":
        return "ungraded_sarcoma_not_applicabl", "Solitarni fibrozni tumor: procena rizika umesto gradusa (CAP, napomena F)"
    if t == "tumors_of_uncertain_differenti_9":
        return "ungraded_sarcoma_not_applicabl", "Osificirajući fibromiksoidni tumor: procena rizika umesto gradusa (CAP)"
    return None


# ------------------------------------------------------------------ non-grade note rules
THYMUS_V9 = [("pericardium", "pT2"), ("lung_involved", "pT2"), ("phrenic_nerve", "pT2"),
             ("brachiocephalic_vein", "pT3"), ("superior_vena_cava", "pT3"), ("chest_wall", "pT3"),
             ("extrapericardial_pulmonary", "pT3"), ("ascending_aorta", "pT4"), ("aortic_arch", "pT4"),
             ("descending_aorta", "pT4"), ("arch_vessels", "pT4"), ("intrapericardial_pulmonary", "pT4"),
             ("myocardium", "pT4"), ("trachea", "pT4"), ("esophagus", "pT4")]


def thymus_pt_v9(a, p):
    """AJCC Version 9 (used by CAP Thymus 5.0): T1a ≤ 50 mm / T1b > 50 mm irrespective of mediastinal pleura;
    pericardium, lung or phrenic nerve = T2."""
    r = pt_ranked("site_involved_by_direct_tumor_invasion", THYMUS_V9)(a, p)
    if r:
        return r[0], "Direktna invazija (AJCC verzija 9)"
    sites = _sel(a, "site_involved_by_direct_tumor_invasion")
    if not sites or not sites <= {"tumor_limited_to_the_thymus", "mediastinal_fat", "mediastinal_pleura"}:
        return None
    s = size_mm(a, p)
    if s is None:
        return "pT1", "Ograničen na timus / medijastinalnu mast ili pleuru (AJCC verzija 9)"
    return ("pT1a" if s <= 50 else "pT1b"), f"{_fmt(s)} mm, bez invazije perikarda, pluća, freničnog nerva " \
                                           "(AJCC verzija 9: veličina, bez obzira na medijastinalnu pleuru)"


def appendix_pn(a, p):
    n = node_count(a, p)
    if n == 0 and _one(a, "tumor_deposits") == "present":
        return "pN1c", "Tumorski depoziti bez zahvaćenih limfnih čvorova = N1c, bez obzira na T kategoriju (CAP)"
    return pn_by_count([(1, "pN1a"), (3, "pN1b"), (None, "pN2")])(a, p)


def lung_pt_vpi(a, p):
    r = lung_pt(a, p)
    if _one(a, "visceral_pleura_invasion") == "present" and (r is None or r[0].startswith("pT1")):
        return "pT2a", "Invazija visceralne pleure = najmanje pT2a"
    return r


for _pid, _fn in GRADE_BY_TYPE.items():
    RULES.setdefault(_pid, {})[_fn.grade_item] = _fn
for _pid in ("bladder", "bladder_bx_turbt", "ureterrenalpelvis_bx", "ureterrenalpelvis_res", "urethra", "urethra_bx"):
    for _gid in ("for_urothelial_carcinoma_other_variants", "for_urothelial_carcinoma_other_subtypes"):
        RULES.setdefault(_pid, {})[_gid] = urothelial_grade
RULES["ovary_ft_perit"]["2_tier_grading_system"] = immature_teratoma_two_tier
RULES.setdefault("pleurapericard", {})["histologic_grade"] = mesothelioma_grade
for _pid in ("kidney", "kidney_bx"):
    RULES.setdefault(_pid, {})["see_table_for_renal_carcinoma_subtype_gr"] = kidney_grade
RULES.setdefault("centralnervoussystem_bx_res", {})["integrated_histologic_molecular_grade"] = cns_grade
for _pid in ("soft_tissue", "soft_tissue_bx"):
    RULES[_pid]["fnclcc_differentiation"] = st_differentiation
    RULES[_pid]["histologic_grade"] = first(st_grade_by_type, RULES[_pid]["histologic_grade"])
RULES.setdefault("bone_bx", {})["histologic_grade"] = bone_grade
RULES["thymus"]["pt_category"] = thymus_pt_v9
RULES["appendix"]["pn_category"] = appendix_pn
RULES["lung"]["pt_category"] = lung_pt_vpi


# Salivary gland carcinoma: intrinsic grade (aggression) fixed by type – CAP HN.Salivary.Res 1.0.0.0, Table 1 "Risk
# Stratification of Salivary Gland Carcinomas". Types whose column depends on their own grade (mucoepidermoid, myoepithelial,
# sebaceous) and carcinoma ex pleomorphic adenoma / NOS get no suggestion. "Conventional" types are low unless high-grade
# transformation (HGT) is present.
_SAL_LOW = ("acinic_cell_carcinoma", "secretory_carcinoma", "polymorphous_adenocarcinoma_co",
            "polymorphous_adenocarcinoma_cr", "epithelial_myoepithelial_carci", "hyalinizing_clear_cell_carcino",
            "basal_cell_adenocarcinoma", "intraductal_carcinoma", "microsecretory_adenocarcinoma",
            "sclerosing_microcystic_adenoca", "adenoid_cystic_carcinoma_tubul", "mucinous_adenocarcinoma_intrad",
            "sialoblastoma")
_SAL_HIGH = ("adenoid_cystic_carcinoma_solid", "salivary_duct_carcinoma", "carcinosarcoma", "lymphoepithelial_carcinoma",
             "mucinous_adenocarcinoma_nos", "mucinous_adenocarcinoma_colloi")
RULES.setdefault("hn_salivary_res", {})["grade_intrinsic_biologic_potential"] = by_type(
    "grade_intrinsic_biologic_potential", [
        ("histologic_type", _SAL_HIGH, "high_high_grade_transformation",
         "Tip visoke agresivnosti (CAP, tabela 1: stratifikacija rizika karcinoma pljuvačnih žlezda)"),
        ("histologic_type", _SAL_LOW, "low",
         "Tip niske agresivnosti (CAP, tabela 1); ako postoji visokogradusna transformacija izabrati „visok”")])


def colorectal_res_pn(a, p):
    st = _one(a, "ln_status")
    if st == "na":
        return "na_none", "Regionalni limfni čvorovi nisu dostavljeni niti nađeni"
    if st == "negative":
        if _one(a, "tumor_deposits") == "present":
            return "pN1c", "Tumorski depoziti bez zahvaćenih limfnih čvorova = pN1c (AJCC/CAP)"
        return "pN0", "Svi pregledani limfni čvorovi bez tumora"
    n = num(a, p, "ln_positive", "exact")
    if n is None:
        return None
    for cut, code in ((1, "pN1a"), (3, "pN1b"), (6, "pN2a")):
        if n <= cut:
            return code, f"{_fmt(n)} limfni čvor(ova) sa metastazom"
    return "pN2b", f"{_fmt(n)} limfnih čvorova sa metastazom (7 ili više)"


RULES.setdefault("colorectal_res", {})["pn"] = colorectal_res_pn


# ------------------------------------------------------------------ extra input items
_GLEASON_OPTS = [{"id": "3", "label": "3"}, {"id": "4", "label": "4"}, {"id": "5", "label": "5"}]


def _gleason_items(before):
    return before, [
        {"id": "gleason_primary", "label": "Gleason – primarni (dominantni) obrazac", "type": "choice",
         "options": _GLEASON_OPTS, "hint": "Pomoćno polje BRPIS-a za izračunavanje ISUP gradusne grupe"},
        {"id": "gleason_secondary", "label": "Gleason – sekundarni (najviši drugi) obrazac", "type": "choice",
         "options": _GLEASON_OPTS},
    ]


EXTRA_ITEMS = {
    "prostate": [_gleason_items("grade")],
    "prostate_turp": [_gleason_items("grade")],
    "prostate_needle_specimen_bx": [_gleason_items("grade")],
    "prostate_needle_case_bx": [_gleason_items("highest_grade")],
    "soft_tissue": [("histologic_grade", [{
        "id": "fnclcc_differentiation", "label": "FNCLCC – skor diferencijacije tumora", "type": "choice",
        "hint": "Pomoćno polje BRPIS-a za FNCLCC gradus (mitoze i nekroza se uzimaju iz polja ispod)",
        "options": [{"id": "1", "label": "1 – sarkom koji veoma liči na normalno adultno mezenhimno tkivo"},
                    {"id": "2", "label": "2 – sarkom sa sigurnim histološkim tipom"},
                    {"id": "3", "label": "3 – embrionalni / nediferentovani sarkom, sarkom nesigurnog tipa"}]}])],
}
EXTRA_ITEMS["soft_tissue_bx"] = EXTRA_ITEMS["soft_tissue"]
for _pid, _extra in EXTRA_V12.items():
    EXTRA_ITEMS[_pid] = EXTRA_ITEMS.get(_pid, []) + _extra


def apply(protocol, Item, Option):
    """Insert extra items and attach calculators (called from Protocol.load)."""
    for before, specs in EXTRA_ITEMS.get(protocol.id, []):
        for sec in protocol.sections:
            idx = next((i for i, it in enumerate(sec.items) if it.id == before), None)
            if idx is None:
                continue
            new = []
            for spec in specs:
                if any(it.id == spec["id"] for it in protocol.items()):
                    continue
                opts = [Option(id=o["id"], label=o["label"]) for o in spec.get("options", [])]
                new.append(Item(id=spec["id"], label=spec["label"], type=spec["type"], options=opts,
                                hint=spec.get("hint"), unit=spec.get("unit"),
                                show_if=spec.get("show_if") or protocol_item_show_if(sec.items[idx])))
            sec.items[idx:idx] = new
            break
    for item_id, fn in RULES.get(protocol.id, {}).items():
        try:
            it = protocol.item(item_id)
        except KeyError:
            continue
        if not it.suggest:
            it.auto = fn
    for it in protocol.items():             # every pN item: node status first, then the rule / generic count
        if it.suggest or not any((o.code or "").startswith("pN") for o in it.options):
            continue
        it.auto = with_status(it.auto or generic_pn(it), it)


def protocol_item_show_if(target):
    return target.show_if
