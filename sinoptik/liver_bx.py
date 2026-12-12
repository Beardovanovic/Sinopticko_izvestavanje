"""„Jetra – iglena biopsija” (protocols/nt_liver_bx.json, v0.145.0): what the template suggests from the answers.

- liver_bx_dx: the one-line conclusion – the kind of biopsy, the finding (the tumour type with its grade, the likely
  origin of a metastasis, the benign lesion) and, for the non-tumour liver, activity and fibrosis written with the
  name of the scoring system and the steatosis grade. This line goes back to the LI-RADS window as the short result
  on the observation (lirads_orders.result_line), so it carries no interpretation.
- liver_bx_adequacy: adequate / limited / inadequate from the total core length (RCPath G064, 2020, p.8: above
  20 mm, 10–20 mm, under 10 mm); none for a targeted biopsy that holds the lesion (G064 p.13) – a help only, the
  pathologist decides.
- liver_bx_nas: NAS = steatosis + lobular inflammation + ballooning (0–8), only with NASH CRN.
No MKB-10 code and no risk figure – the template has neither.
"""
from __future__ import annotations

PROTOCOL_ID = "nt_liver_bx"
GRADES = ("hcc_grade", "icc_grade", "nen_grade")
GRADE_ITEMS = {"metavir": "grade_metavir", "ishak": "grade_ishak", "batts": "grade_batts", "saf": "grade_saf",
               "nash_crn": "grade_desc", "nakanuma": "grade_desc", "descriptive": "grade_desc"}
STAGE_ITEMS = {"metavir": "stage_metavir", "ishak": "stage_ishak", "batts": "stage_batts", "nash_crn": "stage_nash",
               "saf": "stage_saf", "nakanuma": "stage_nakanuma", "descriptive": "stage_desc"}
SYSTEM_NAMES = {"metavir": "METAVIR", "ishak": "Ishak", "batts": "Batts-Ludwig", "nash_crn": "NASH CRN", "saf": "SAF",
                "nakanuma": "Nakanuma"}


def _num(answers: dict, key: str) -> float | None:
    try:
        v = answers.get(key)
        return None if v in (None, "") else float(str(v).replace(",", "."))
    except ValueError:
        return None


def _label(protocol, item_id: str, answers: dict) -> str:
    """The printed text of an answer (the „navesti” text for an option that takes one); '' when unanswered or
    hidden."""
    try:
        it = protocol.item(item_id)
    except KeyError:
        return ""
    if not protocol.is_visible(it, answers):
        return ""
    value = answers.get(item_id)
    if it.type in ("text", "number"):
        return " ".join(str(value if value is not None else "").split())
    if not isinstance(value, str):
        return ""
    o = it.option(value)
    if o is None:
        return ""
    extra = str(answers.get(f"{item_id}:{value}") or "").strip()          # the engine's key of the „navesti” text
    if o.input and extra:
        return extra
    return o.label


def _low(text: str) -> str:
    return text[:1].lower() + text[1:] if text and not text[:2].isupper() else text


def _lesion(answers: dict, protocol) -> str | None:
    """The focal lesion part, or None while nothing decisive is answered."""
    present = answers.get("lesion_present")
    finding = answers.get("finding")
    if present == "no":
        what = _label(protocol, "no_tumor_text", answers)
        return "lezija nije zahvaćena u uzorku" + (f" ({what})" if what else "")
    if present not in ("yes", "unsure"):
        return None
    if finding == "no_tumor":
        what = _label(protocol, "no_tumor_text", answers)
        return "bez tumora u uzorku" + (f" ({what})" if what else "")
    if finding == "cannot":
        return "nalaz lezije ne može da se proceni u uzorku"
    if finding == "benign":
        kind = _label(protocol, "ben_type", answers)
        sub = _label(protocol, "hca_subtype", answers)
        if sub and answers.get("hca_subtype") not in ("nd",):
            kind += f", {_low(sub)} podtip"
        return kind or "benigna ili premaligna lezija"
    if finding != "malignant":
        return None
    t = answers.get("mal_type")
    kind = _label(protocol, "mal_type", answers)
    if not kind:
        return "maligni tumor"
    if t == "met":
        origin = _label(protocol, "met_origin", answers)
        kind = "metastaza" + (f" (verovatno poreklo: {_low(origin)})" if origin and answers.get("met_origin") != "unknown"
                              else ", poreklo ne može da se odredi" if origin else "")
    elif t == "hcc":
        sub = answers.get("hcc_subtype")
        kind = "Hepatocelularni karcinom" + (f", {_low(_label(protocol, 'hcc_subtype', answers))} podtip"
                                             if sub and sub != "nos" else "")
    elif t == "icc":
        typ = answers.get("icc_type")
        kind = "Intrahepatični holangiokarcinom" + (f", {_low(_label(protocol, 'icc_type', answers))}"
                                                    if typ and typ != "cannot" else "")
    if t == "nen":
        grade = _label(protocol, "nen_grade", answers)
        kind = f"Neuroendokrina neoplazma, {grade}" if grade and answers.get("nen_grade") != "cannot" else \
            "Neuroendokrina neoplazma"
        grades = []
    else:
        grades = [g for g in (_label(protocol, k, answers) for k in ("hcc_grade", "icc_grade"))
                  if g and "Ne može" not in g]
    if grades:
        kind += ", " + " / ".join(_low(g) for g in grades)
    if answers.get("treated") == "viable":
        kind += "; vijabilan tumor posle lečenja"
    return kind


def _nontumour(answers: dict, protocol) -> str | None:
    """„hronični hepatitis C; aktivnost A2, fibroza F3 (METAVIR); steatoza 5–33 % (1)”, or None."""
    system = answers.get("score_system")
    parts = []
    etiology = [x for x in (answers.get("etiology") or []) if x not in ("unknown",)]
    if etiology:
        try:
            it = protocol.item("etiology")
            names = []
            for x in etiology:
                o = it.option(x)
                if o is None:
                    continue
                extra = str(answers.get(f"etiology:{x}") or "").strip()
                names.append(extra if o.input and extra else o.label)
            if names:
                parts.append(_low(", ".join(names)))
        except KeyError:
            pass
    score = []
    if isinstance(system, str) and system in GRADE_ITEMS:
        g = _label(protocol, GRADE_ITEMS[system], answers)
        s = _label(protocol, STAGE_ITEMS[system], answers)
        if g:
            score.append(f"aktivnost {g}" if system != "descriptive" and GRADE_ITEMS[system] != "grade_desc"
                         else f"aktivnost {_low(g)}")
        if s:
            score.append(f"fibroza {_low(s)}" if system == "descriptive" else f"fibroza {s}")
        if answers.get("nas") not in (None, "") and system == "nash_crn":
            score.append(f"NAS {_label(protocol, 'nas', answers)}")
        if score and system in SYSTEM_NAMES:
            parts.append(", ".join(score) + f" ({SYSTEM_NAMES[system]})")
        elif score:
            parts.append(", ".join(score))
    st = answers.get("steatosis_grade")
    if st and st != "s0":
        parts.append(f"steatoza {_label(protocol, 'steatosis_grade', answers)}")
    if answers.get("iron_grade") not in (None, "", "g0"):
        g = _label(protocol, "iron_grade", answers)
        if g:
            parts.append(f"gvožđe {_low(g)}")
    if answers.get("architecture") == "cirrhosis" and not any("ciroza" in p for p in parts):
        parts.insert(0, "ciroza")
    return "; ".join(parts) if parts else None


def suggest_dx(answers: dict, protocol):
    """(line, reason) or None while nothing decisive is answered."""
    if protocol is None or protocol.id != PROTOCOL_ID:
        return None
    adequacy = answers.get("adequacy")
    if adequacy == "inadequate":
        return "Iglena biopsija jetre: neadekvatan uzorak za dijagnozu", "iz adekvatnosti uzorka"
    bx = answers.get("bx_type")
    pieces = []
    if bx in ("targeted", "both"):
        lesion = _lesion(answers, protocol)
        if lesion:
            pieces.append(lesion[0].upper() + lesion[1:])
    if bx in ("nontargeted", "both") or answers.get("background") == "full":
        nt = _nontumour(answers, protocol)
        if nt:
            pieces.append(("pozadinska jetra: " if bx != "nontargeted" else "") + nt)
    elif bx == "targeted" and answers.get("background") == "short":
        short = [_label(protocol, "background_short", answers)]
        try:
            it = protocol.item("background_short")
            short = [it.option(x).label for x in answers.get("background_short") or [] if it.option(x)]
        except KeyError:
            short = []
        if short:
            pieces.append("pozadinska jetra: " + _low(", ".join(short)))
    if not pieces:
        return None
    segs = answers.get("segment") or []
    where = "Jetra" + (f", segment {', '.join(segs)}" if len(segs) == 1 else f", segmenti {', '.join(segs)}"
                       if segs else "") + ", iglena biopsija"
    body = "; ".join(pieces)
    line = f"{where}: {body[0].lower() + body[1:] if not body[:2].isupper() else body}"
    if adequacy == "limited":
        line += "; ograničeno adekvatan uzorak"
    return line, "iz vrste biopsije, nalaza, tipa i gradusa, i sistema bodovanja"


def suggest_adequacy(answers: dict, protocol=None):
    """RCPath G064 (2020) p.8: the TOTAL core length above 20 mm good (adequate), 10–20 mm compromised (limited),
    under 10 mm inadequate. Without the total, only a longest core above 20 mm says enough (the total is at least
    that). A targeted biopsy that holds the lesion gets no size-based suggestion: G064 p.13 §9.1, there is no minimum
    size for a focal lesion biopsy (rules audit 11 Dec 2026)."""
    if answers.get("bx_type") == "targeted" and answers.get("lesion_present") == "yes" \
            and answers.get("finding") in ("malignant", "benign"):
        return None
    total = _num(answers, "length_total")
    longest = _num(answers, "length_max")
    if total is None and (longest is None or longest <= 20):
        return None
    tracts = _num(answers, "portal_tracts")
    note = ""
    if tracts is not None and tracts < 11 and answers.get("bx_type") in ("nontargeted", "both"):
        note = f"; {int(tracts)} portnih prostora – fibroza i aktivnost mogu biti potcenjene"
    if total is None:
        return "adequate", f"najduži cilindar {longest:g} mm, pa je ukupna dužina iznad 20 mm{note}"
    if total > 20:
        return "adequate", f"ukupna dužina cilindara {total:g} mm (> 20 mm){note}"
    if total >= 10:
        return "limited", f"ukupna dužina cilindara {total:g} mm (10–20 mm){note}"
    return "inadequate", f"ukupna dužina cilindara {total:g} mm (< 10 mm){note}"


def suggest_nas(answers: dict, protocol=None):
    """NAS = steatosis (0–3) + lobular inflammation (0–3) + ballooning (0–2)."""
    st = {"s0": 0, "s1": 1, "s2": 2, "s3": 3}.get(answers.get("steatosis_grade"))
    li, bal = answers.get("lobular_inflammation"), answers.get("ballooning")
    if st is None or li not in ("0", "1", "2", "3") or bal not in ("0", "1", "2"):
        return None
    total = st + int(li) + int(bal)
    return str(total), f"steatoza {st} + lobularna inflamacija {li} + baloniranje {bal}"


suggest_dx.wants_protocol = True

SUGGESTERS = {"liver_bx_dx": suggest_dx, "liver_bx_adequacy": suggest_adequacy, "liver_bx_nas": suggest_nas}
