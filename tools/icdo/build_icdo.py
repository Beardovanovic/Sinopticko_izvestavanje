"""Builds sinoptik/data/icdo.json – ICD-O-3 codes suggested from the protocol answers (v0.22).

Sources (download into a working folder, they are not kept in the repository):
  ICD-O-3.2 morphology, IACR/WHO table, final update 2020 (CSV export, e.g. from the IDC repository
    ImagingDataCommons/idc-wsi-conversion: ICD-O-3.2_final_update09102020.csv)
  ICD-O-3 topography, NCI EVS: ICD-O-3.1-NCIt_Topography_Mapping.txt (topography unchanged since ICD-O-3)
Plus codes added after ICD-O-3.2 that NAACCR / SEER published (EXTRA; NAACCR Histology3 v27, 2026).

    python tools/icdo/build_icdo.py <folder with idc.csv and topo.txt>

Matching: the English CAP label of each histologic type / tumour site option is normalised and compared with
ICD-O terms (preferred, synonyms, related); then the hand-curated table (curated_morphology.py) and the topography
rules (topography_rules.py). Nothing is guessed: unmatched options get no code and the pathologist enters it.
"""
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))
from sinoptik.engine import load_all  # noqa: E402
import topography_rules as T  # noqa: E402

EXTRA = {"8480/2": "High grade appendiceal mucinous neoplasm", "8483/3": "Adenocarcinoma, HPV-associated",
         "8484/3": "Adenocarcinoma, HPV-independent, NOS", "9111/3": "Mesonephric-like adenocarcinoma",
         # v0.27, NAACCR Histology3 v27 (2026): WHO 5th edition entities coded after ICD-O-3.2
         "8455/3": "Intraductal oncocytic papillary neoplasm with associated invasive carcinoma",
         "8859/3": "Myxoid pleomorphic liposarcoma",
         "8976/3": "Gastroblastoma (SZO 5. izdanje: 8976/1)",
         "9366/3": "Round cell sarcoma with EWSR1-non-ETS fusions",
         "9367/3": "CIC-rearranged sarcoma",
         "9368/3": "Sarcoma with BCOR genetic alterations"}
TYPE_ITEMS = {"histologic_type", "histologic_type_and_grade", "histologic_type_of_metastatic_tumor"}
SITE_ITEMS = {"tumor_site", "tumor_location"}
NOT_TYPE = re.compile(r"pattern|percentage|combined|comment|grade|ancillary|subtype_of_tumor|viability")


TUMOURISH = re.compile(r"(?i)carcinoma|oma\b|tumou?r|neoplasm|sarcoma|blastoma|adenoma|nos\b|cancer")


def _is_type_question(x) -> bool:
    labels = [o.label_en or o.id for o in x.options]
    return sum(bool(TUMOURISH.search(l)) for l in labels) >= max(1, len(labels) // 2)


def type_items(p) -> list[str]:
    """Histologic-type questions: histologic_type… items, or the consecutive choice questions with tumour-type
    options grouped under a "Histologic Type" heading (bladder, kidney, prostate, larynx, thymus …)."""
    out = []
    for sec in p.sections:
        for i, it in enumerate(sec.items):
            if it.id in TYPE_ITEMS and it.options:
                out.append(it.id)
            if it.id == "histologic_type" and it.type == "header":
                for x in sec.items[i + 1:]:
                    if x.type == "header":
                        break
                    if NOT_TYPE.search(x.id) or not x.options:
                        continue
                    if x.type in ("choice", "multi") and (_is_type_question(x) or x.id == "other"):
                        out.append(x.id)
                    else:
                        break
    # "Histologic Type" as a choice of groups, each opening its own list of subtypes (v0.27; e.g. HPV-independent
    # oropharynx / hypopharynx: Oropharynx → squamous cell carcinoma subtypes, Neuroendocrine → NET / NEC types)
    parents = {i for i in out if not _is_type_question(p.item(i))}      # options are groups, not tumour types
    for sec in p.sections:
        for x in sec.items:
            si = x.show_if or {}
            if si.get("item") in parents and x.type in ("choice", "multi") and x.options and x.id not in out \
                    and not NOT_TYPE.search(x.id) and _is_type_question(x):
                out.append(x.id)
    return out


def group_options(p, tids) -> set[str]:
    """Options of a type question that only open another type question (a group, not a tumour type)."""
    out = set()
    for sec in p.sections:
        for x in sec.items:
            si = x.show_if or {}
            if si.get("item") in tids and x.id in tids and not _is_type_question(p.item(si["item"])):
                out |= {f"{si['item']}:{o}" for o in si.get("in", [])}
    return out


def norm(s):
    s = s.lower().replace("tumour", "tumor").replace("oesophag", "esophag").replace("haem", "hem") \
        .replace("–", "-").replace("’", "'").replace("signet-ring", "signet ring")
    s = re.sub(r"\(.*?\)", " ", s)
    s = re.sub(r"\bnot otherwise specified\b|\bnos\b|\bconventional\b|\bclassic\b", " ", s)
    s = s.replace("-type", " type").replace("-", " ")
    s = re.sub(r"[^a-z0-9/ ]+", " ", s)
    s = re.sub(r"\b(type|tumor of|of the|with|and|the|a|an)\b", " ", s)
    return " ".join(sorted(s.split()))


def variants(en):
    v = [en] + ([en.split(" – ", 1)[1]] if " – " in en else [])
    out = []
    for x in v:
        y = re.sub(r"^(invasive|infiltrating)\s+", "", x, flags=re.I)
        y = re.sub(r",?\s*features of pure type|,?\s*pure\b.*$|,?\s*usual type.*$", "", y, flags=re.I)
        y = re.sub(r",?\s*(HPV-associated|HPV-independent)", "", y, flags=re.I)
        out += [x, y, y + ", NOS", re.sub(r"\bcarcinoma\b", "adenocarcinoma", y)]
    return out


def main(src: Path):
    import curated_morphology as C
    morph_terms, pref = {}, {}
    for r in list(csv.reader(open(src / "idc.csv", encoding="utf-8", errors="replace")))[2:]:
        code, level, text = (r + ["", "", ""])[:3]
        code = code.strip()
        if re.match(r"^\d{4}/\d$", code):
            morph_terms.setdefault(norm(text), set()).add(code)
            if level.strip() == "Preferred" and code not in pref:
                pref[code] = text.strip()
    pref.update(EXTRA)
    topo = {}
    for r in csv.reader(open(src / "topo.txt", encoding="latin-1"), delimiter="\t"):
        if len(r) > 4 and re.match(r"^C\d\d\.\d$", r[0]) and r[2] == "PT":
            topo.setdefault(r[0], r[4])
    P = load_all(ROOT / "protocols")
    morph, site, missing, types = {}, {}, [], {}
    for p in P.values():
        tids = type_items(p)
        if tids:
            types[p.id] = tids
        groups = group_options(p, tids)
        for it in p.items():
            if it.id in tids:
                for o in it.options:
                    if f"{it.id}:{o.id}" in groups:
                        continue                       # a group heading, not a tumour type
                    en = o.label_en or o.id.replace("_", " ")
                    code = next((c for (pre, lab), c in C.BY_SITE.items() if p.id.startswith(pre) and lab == en), None) \
                        or C.BY_OPTION.get((p.id, o.id)) or C.LABEL.get(en)
                    if not code:
                        for v in variants(en):
                            c = morph_terms.get(norm(v))
                            if c and len(c) == 1:
                                code = next(iter(c))
                                break
                    m = re.match(r"G([123]), well-differentiated neuroendocrine tumor", en)
                    if m:
                        code = "8240/3" if m[1] == "1" else "8249/3"
                    low = en.lower()
                    if code in ("8070/3", "8071/3", "8072/3") and "squamous" in low:
                        code = "8085/3" if "hpv-associated" in low else "8086/3" if "hpv-independent" in low else code
                    if code == "8140/3":
                        code = "8483/3" if "hpv-associated" in low else "8484/3" if "hpv-independent" in low else code
                    if code and code in pref:
                        morph[f"{p.id}:{it.id}:{o.id}"] = code
                    elif not re.search(r"other|not listed|specify|cannot be|not applicable|not identified|^gx|no viable"
                                       r"|no residual|^cnd$", low):
                        missing.append(f"{p.id}: {en}")
            if it.id in SITE_ITEMS and it.options:
                for o in it.options:
                    en = (o.label_en or o.id.replace("_", " ")).lower()
                    for prefixes, rx, code in T.RULES:
                        if p.id.startswith(prefixes) and re.search(rx, en):
                            assert code in topo, (code, p.id, en)
                            site[f"{p.id}:{it.id}:{o.id}"] = code
                            break
    for pid, code in T.DEFAULT.items():
        assert code is None or code in topo, (pid, code)
    out = {"source": "ICD-O-3.2 (IACR/WHO 2019, final update 2020) + NAACCR/SEER additions; topography ICD-O-3",
           "morphology_terms": dict(sorted(pref.items())), "topography_terms": dict(sorted(topo.items())),
           "topography_default": {k: v for k, v in T.DEFAULT.items() if v}, "topography_site": site,
           "morphology": morph, "type_items": types}
    (ROOT / "sinoptik" / "data").mkdir(exist_ok=True)
    (ROOT / "sinoptik" / "data" / "icdo.json").write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")
    (ROOT / "tools" / "icdo" / "nekodirano.txt").write_text(
        "# Histološki tipovi bez automatske ICD-O šifre (patolog upisuje šifru)\n" + "\n".join(sorted(set(missing))) + "\n",
        encoding="utf-8")
    print(f"morphology {len(morph)}, site {len(site)}, defaults {len(out['topography_default'])}, "
          f"uncoded types {len(set(missing))}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
