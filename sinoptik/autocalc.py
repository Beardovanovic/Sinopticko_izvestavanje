"""Protocol-specific calculators for the CAP-converted protocols (v0.8).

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
    for o in item.options:
        lab = (o.label_en or o.label or "")
        if lab.split(":")[0].strip() == value:
            return o.id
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


def pt_by_size(size_item, cuts, prefer=None, unit="cm", why="Na osnovu najveće dimenzije tumora", guard=None):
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
        return "IIIC", "Makroskopske peritonealne metastaze van karlice veće od 2 cm"
    if t == "pT3b":
        return "IIIB", "Makroskopske peritonealne metastaze van karlice do 2 cm"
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


# AFIP / Miettinen & Lasota: (site group) -> [(size_max, low_mit_risk, high_mit_risk)]
_GIST = {
    "stomach": [(2, "none", "none*"), (5, "very_low_risk", "moderate_risk"),
                (10, "low_risk", "high_risk"), (None, "moderate_risk", "high_risk")],
    "small": [(2, "none", "high_risk"), (5, "low_risk", "high_risk"),
              (10, "moderate_risk", "high_risk"), (None, "high_risk", "high_risk")],
    "duodenum": [(2, "none", None), (5, "low_risk", "high_risk"), (10, None, "high_risk"),
                 (None, "high_risk", "high_risk")],
    "rectum": [(2, "none", "high_risk"), (5, "low_risk", "high_risk"), (10, None, "high_risk"),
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
    else:
        return None
    s, m = num(a, p, "tumor_size", "greatest"), _gist_mitoses(a)
    if s is None or m is None:
        return None
    for mx, low, high in _GIST[grp]:
        if mx is None or s <= mx:
            r = low if m <= 5 else high
            if r in (None, "none*"):
                return None    # insufficient data in the AFIP table
            return r, f"AFIP/Miettinen: {grp}, {_fmt(s)} cm, {_fmt(m)} mitoza / 5 mm²"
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
    th = num(a, p, "maximum_tumor_thickness_in_millimeters")
    ulc = _one(a, "ulceration")
    if th is None or ulc not in ("present", "not_identified"):
        return None
    th = round(th, 1)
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
    if ext & {"invades_fascia", "invades_skeletal_muscle", "invades_cartilage", "invades_bone"}:
        return "pT4", "Invazija fascije, mišića, hrskavice ili kosti"
    s = num(a, p, "maximum_tumor_dimension_in_centimeters")
    if s is None:
        return None
    return ("pT1" if s <= 2 else "pT2" if s <= 5 else "pT3"), f"Najveća dimenzija {_fmt(s)} cm"


def thyroid_pt(a, p):
    ete = _one(a, "extrathyroidal_extension")
    if ete == "present_clinical_macroscopic_a":
        return "pT3b", "Makroskopsko ekstratiroidno širenje samo u pretiroidne mišiće"
    if ete == "present_clinical_macroscopic_a_2":
        return "pT4a", "Makroskopsko širenje u potkožje, larinks, traheju, jednjak ili n. laryngeus recurrens"
    s = num(a, p, "tumor_size", "greatest")
    if s is None:
        return None
    code = "pT1a" if s <= 1 else "pT1b" if s <= 2 else "pT2" if s <= 4 else "pT3a"
    return code, f"Najveća dimenzija {_fmt(s)} cm, ograničen na štitastu žlezdu"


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
    for k in ("tumor_size", "greatest_dimension_in_centimeters", "greatest_dimension_in_centimet"):
        s = s or num(a, p, k)
    if s is None:
        for it in p.items():
            if it.id.startswith("greatest_dimension") and "other" not in it.id:
                s = num(a, p, it.id)
                if s is not None:
                    break
    if s is None:
        return None
    code = "pT1a" if s <= 4 else "pT1b" if s <= 7 else "pT2a" if s <= 10 else "pT2b"
    return code, f"Ograničen na bubreg, {_fmt(s)} cm"


def lung_pt(a, p):
    s = num(a, p, "invasive_tumor_size", "greatest")
    if s is None:
        return None
    code = ("pT1a" if s <= 1 else "pT1b" if s <= 2 else "pT1c" if s <= 3 else "pT2a" if s <= 4
            else "pT2b" if s <= 5 else "pT3" if s <= 7 else "pT4")
    return code, (f"Veličina invazivne komponente {_fmt(s)} cm – samo prema veličini; "
                  "proveriti visceralnu pleuru, bronh, satelitske čvorove i invaziju struktura")


def hcc_pt(a, p):
    ext = _sel(a, "tumor_extent")
    if any(e.startswith(("involves_a_major_branch", "involves_hepatic_vein", "perforates_visceral",
                         "directly_invades_diaphragm", "directly_invades_other")) for e in ext):
        return "pT4", "Velika grana vene porte / hepatična vena, perforacija peritoneuma ili invazija susednih organa"
    foc = _one(a, "tumor_focality")
    s = num(a, p, "tumor_size", "greatest") or num(a, p, "greatest_dimension_of_tumor_on_gross_exa")
    if s is None or foc not in ("solitary", "multiple"):
        return None
    vi = _one(a, "vascular_invasion")
    if foc == "multiple":
        return ("pT2", "Multipli tumori, nijedan veći od 5 cm") if s <= 5 else ("pT3", "Multipli tumori, bar jedan veći od 5 cm")
    if s <= 2:
        return "pT1a", "Solitarni tumor 2 cm ili manji"
    if vi == "not_identified":
        return "pT1b", "Solitarni tumor veći od 2 cm bez vaskularne invazije"
    if vi in ("small_vessel_if_applicable", "present_if_applicable", "large_vessel_if_applicable"):
        return "pT2", "Solitarni tumor veći od 2 cm sa vaskularnom invazijom"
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
    code = "pT1b1" if s <= 2 else "pT1b2" if s <= 4 else "pT1b3"
    return code, f"Dubina veća od 5 mm, najveća dimenzija {_fmt(s)} cm (ako je ograničen na grlić)"


def vulva_pt(a, p):
    s = num(a, p, "tumor_size", "greatest")
    d = num(a, p, "depth_of_invasion_in_millimeters", "specify")
    if s is None or d is None:
        return None
    if s <= 2 and d <= 1:
        return "pT1a", f"{_fmt(s)} cm, dubina invazije {_fmt(d)} mm (ograničen na vulvu / perineum)"
    return "pT1b", f"{_fmt(s)} cm, dubina invazije {_fmt(d)} mm (ograničen na vulvu / perineum)"


def oral_pt(a, p):
    s = num(a, p, "tumor_size", "greatest")
    sel = _one(a, "tumor_depth_of_invasion")
    d = num(a, p, "tumor_depth_of_invasion") if sel in ("specify_depth_in_millimeters", "at_least_in_millimeters") \
        else (0.5 if sel == "less_than_1_mm" else None)
    if s is None or d is None:
        return None
    if s <= 2:
        code = "pT1" if d <= 5 else "pT2" if d <= 10 else "pT3"
    elif s <= 4:
        code = "pT2" if d <= 10 else "pT3"
    else:
        code = "pT3" if d <= 10 else "pT4a"
    return code, f"{_fmt(s)} cm, DOI {_fmt(d)} mm (bez invazije susednih struktura)"


def salivary_pt(a, p):
    ext = _sel(a, "macroscopic_tumor_extent")
    s = num(a, p, "tumor_size", "greatest")
    if s is None:
        return None
    if ext and not ext <= {"no_gross_extraparenchymal_exte"}:
        return None
    code = "pT1" if s <= 2 else "pT2" if s <= 4 else "pT3"
    return code, f"{_fmt(s)} cm, bez makroskopskog ekstraparenhimskog širenja"


def sarcoma_uterus_pt(a, p):
    s = num(a, p, "tumor_size", "greatest")
    if s is None:
        return None
    return ("pT1a" if s <= 5 else "pT1b"), f"{_fmt(s)} cm (ako je tumor ograničen na matericu)"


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
            return ("pT1" if s <= 2 else "pT2" if s <= 4 else "pT3"), f"Najveća dimenzija {_fmt(s)} cm"
        if _starts(ext, "invades_visceral", "penetrates_visceral", "invades_other", "directly_invades"):
            return "pT4", "Invazija visceralnog peritoneuma ili drugih organa"
        if _starts(ext, "invades_through_muscularis"):
            return "pT3", "Invazija kroz muscularis propriju"
        if _starts(ext, "invades_muscularis_propria"):
            return "pT2", "Invazija muscularis proprije"
        if _starts(ext, "invades_lamina_propria", "invades_submucosa") and s is not None:
            if colorectal:
                return ("pT1a", "Lamina propria / submukoza, manji od 1 cm") if s < 1 else \
                    ("pT1b", "Lamina propria / submukoza, 1–2 cm") if s <= 2 else \
                    ("pT2", "Veći od 2 cm")
            return ("pT1", "Lamina propria / submukoza, 1 cm ili manji") if s <= 1 else \
                ("pT2", "Veći od 1 cm")
        return None
    return fn


def panc_net_pt(a, p):
    s = num(a, p, "tumor_size", "greatest")
    if s is None:
        return None
    code = "pT1" if s < 2 else "pT2" if s <= 4 else "pT3"
    return code, f"{_fmt(s)} cm – samo prema veličini (proveriti invaziju duodenuma, holedohusa i susednih organa)"


def jejunum_net_pn(a, p):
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
    s = num(a, p, "tumor_size", "unifocal_invasive_carcinoma_gr") or num(a, p, "tumor_size", "multifocal_invasive_carcinoma")
    if s is None:
        return None
    code = "pT1a" if s <= 0.5 else "pT1b" if s <= 1 else "pT1c" if s <= 2 else "pT2" if s <= 4 else "pT3"
    return code, f"Najveća dimenzija invazivnog karcinoma {_fmt(s)} cm (bez zahvatanja celijačnog stabla / AMS / AHC)"


def soft_tissue_pt(region_cuts):
    def fn(a, p):
        s = num(a, p, "tumor_size", "greatest")
        if s is None:
            return None
        for mx, code in region_cuts:
            if mx is None or s <= mx:
                return code, f"Najveća dimenzija {_fmt(s)} cm"
        return None
    return fn


def gist_pt(a, p):
    s = num(a, p, "tumor_size", "greatest")
    if s is None:
        return None
    return ("pT1" if s <= 2 else "pT2" if s <= 5 else "pT3" if s <= 10 else "pT4"), f"Najveća dimenzija {_fmt(s)} cm"


def paraganglioma_pt(a, p):
    ext = _sel(a, "tumor_extent")
    if any(e.startswith("adjacent_organ") for e in ext):
        return "pT3", "Invazija okolnih organa / tkiva"
    s = num(a, p, "tumor_size", "greatest")
    if s is None:
        return None
    return ("pT1", "Feohromocitom manji od 5 cm bez ekstraadrenalne invazije") if s < 5 else \
        ("pT2", "Feohromocitom 5 cm ili veći (simpatički paragangliom bilo koje veličine je pT2)")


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
                    "pt_category_2": soft_tissue_pt([(2, "pT1"), (4, "pT2"), (None, "pT3")]),
                    "pt_category_3": soft_tissue_pt([(5, "pT1"), (10, "pT2"), (15, "pT3"), (None, "pT4")]),
                    "pt_category_5": soft_tissue_pt([(5, "pT1"), (10, "pT2"), (15, "pT3"), (None, "pT4")]),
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


# ------------------------------------------------------------------ extra input items
_GLEASON_OPTS = [{"id": "3", "label": "3"}, {"id": "4", "label": "4"}, {"id": "5", "label": "5"}]


def _gleason_items(before):
    return before, [
        {"id": "gleason_primary", "label": "Gleason – primarni (dominantni) obrazac", "type": "choice",
         "options": _GLEASON_OPTS, "hint": "Pomoćno polje Sinoptika za izračunavanje ISUP gradusne grupe"},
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
        "hint": "Pomoćno polje Sinoptika za FNCLCC gradus (mitoze i nekroza se uzimaju iz polja ispod)",
        "options": [{"id": "1", "label": "1 – sarkom koji veoma liči na normalno adultno mezenhimno tkivo"},
                    {"id": "2", "label": "2 – sarkom sa sigurnim histološkim tipom"},
                    {"id": "3", "label": "3 – embrionalni / nediferentovani sarkom, sarkom nesigurnog tipa"}]}])],
}
EXTRA_ITEMS["soft_tissue_bx"] = EXTRA_ITEMS["soft_tissue"]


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
                                hint=spec.get("hint"), show_if=protocol_item_show_if(sec.items[idx])))
            sec.items[idx:idx] = new
            break
    for item_id, fn in RULES.get(protocol.id, {}).items():
        try:
            it = protocol.item(item_id)
        except KeyError:
            continue
        if not it.suggest:
            it.auto = fn


def protocol_item_show_if(target):
    return target.show_if
