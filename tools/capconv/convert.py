"""Convert CAP cancer protocol .docx case summaries into Sinoptik protocol JSON (English source).

Usage: python3 -I convert.py SRC_DIR OUT_DIR
Structure rules (CAP Word templates):
  - "___ text"            -> answer option of the current question
  - "+Label"              -> optional (non-core) data element
  - "(select all that apply)" -> multi-select
  - "(Note X)"            -> explanatory note link
  - "...: ______ unit"    -> attached input (text / number with unit)
  - indentation (w:ind firstLine/left, 240 twips per level) -> nesting; a question nested
    under an option is shown only when that option is selected
  - ALL-CAPS short line   -> section heading
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import docx

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
BLANK = re.compile(r"_{3,}")
NOTE_RE = re.compile(r"\(Notes?\s+([A-Z])(?:[^)]*)\)")
SKIP_PREFIXES = ("Select all that apply", "Please complete", "Note:", "Presence of multiple", "#", "*", "Standard(s)", "Protocol Posting Date",
                 "Select a single response", "CASE SUMMARY",
                 "This case summary may be useful")
UNIT_RE = re.compile(r"_{3,}\s*(mm|cm|%|g|mL|ml|hours?|days?|mm2|cm3|mitoses.*|cells.*)?\s*$", re.I)


def indent_level(p) -> int:
    pPr = p._p.pPr
    tw = 0
    if pPr is not None:
        ind = pPr.find(W + "ind")
        if ind is not None:
            for k in ("left", "start", "firstLine"):
                v = ind.get(W + k)
                if v and v.lstrip("-").isdigit():
                    tw += int(v)
    lead = len(p.text) - len(p.text.lstrip("  \t"))
    return round(tw / 240)


def clean(t: str) -> str:
    t = t.replace(" ", " ").replace("‘", "'").replace("’", "'")
    return re.sub(r"\s+", " ", t).strip()


def slug(t: str, used: set, maxlen=40) -> str:
    s = re.sub(r"\(.*?\)", "", t.lower())
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")[:maxlen].strip("_") or "item"
    base, i = s, 2
    while s in used:
        s = f"{base}_{i}"
        i += 1
    used.add(s)
    return s


def case_summary_lines(path: Path):
    d = docx.Document(str(path))
    paras = list(d.paragraphs)
    # also pull paragraphs inside tables (some templates put the summary in tables)
    start = next((i for i, p in enumerate(paras) if p.text.strip().upper().startswith("CASE SUMMARY")), None)
    legacy = False
    if start is None:
        # older biomarker templates (2016–2019): "… Biomarker(s) Reporting Template" heading, every line "+ …"
        res = next((i for i, p in enumerate(paras) if p.text.strip() == "+ RESULTS"
                    and any("Reporting Template" in q.text for q in paras[max(0, i - 40):i])), None)
        if res is None:
            return None, None, []
        start = max(i for i in range(res) if "Reporting Template" in paras[i].text)
        legacy = True
    title = clean(paras[start].text) if not legacy else clean(next(q.text for q in paras if q.text.strip()))
    end = len(paras)
    for j in range(start + 1, len(paras)):
        tx = paras[j].text.strip().upper()
        if tx.startswith("EXPLANATORY NOTES") or tx == "REFERENCES" or tx.startswith("EXPLANATORY NOTE"):
            end = j
            break
    lines = []
    for p in paras[start + 1:end]:
        raw = p.text
        if not raw.strip():
            continue
        if legacy:
            st = raw.strip()
            if st.startswith(("Gene names should", "All reported gene", "Note:", "Template web posting",
                              "Template posting", "Completion of the template")):
                continue
            st = re.sub(r"^\+\s*(?=___)", "", st)              # "+ ___ option" -> "___ option"
            if re.fullmatch(r"\+\s*[A-Z][A-Z /&()-]+", st):     # "+ RESULTS" -> section
                st = st.lstrip("+ ").strip()
            elif st.startswith("+ "):
                st = "+" + st[2:]
            raw = st
        cont = raw.startswith("   ") and not raw.strip().startswith(("___", "+"))
        lines.append((indent_level(p), clean(raw), cont))
    std = next((clean(p.text) for p in paras[start:start + 4] if "Standard" in p.text), "")
    return title, std, lines


def case_summary_lines_pdftext(path: Path):
    """Same output as case_summary_lines, read from `pdftotext -layout` output (*.pdf.txt).
    Indentation level = leading spaces // 3 (rounded), page headers / footers dropped,
    lines wrapped at the right margin joined to the previous line."""
    raw = path.read_text(encoding="utf-8").splitlines()
    start = next((i for i, t in enumerate(raw) if t.strip().upper().startswith("CASE SUMMARY")), None)
    if start is None:
        return None, None, []
    title = clean(raw[start])
    end = next((j for j in range(start + 1, len(raw)) if raw[j].strip().upper().startswith("EXPLANATORY NOTE")),
               len(raw))
    lines, prev_len = [], 0
    for t in raw[start + 1:end]:
        st = t.strip()
        if (not st or re.fullmatch(r"\d+", st) or st.startswith(("CAP Approved", "©"))
                or re.search(r"REL_CAPCP\s*$", st)):
            continue
        spaces = len(t) - len(t.lstrip(" "))
        wrapped = (prev_len >= 90 and lines and (st[:1].islower() or st[:1] == "(")
                   and not re.search(r"_{3,}\s*\S{0,6}$", lines[-1][1]))
        prev_len = len(t)
        if wrapped:
            lvl, txt, cont = lines[-1]
            lines[-1] = (lvl, txt + " " + clean(st), cont)
            continue
        lines.append(((spaces + 2) // 3, clean(st), False))
    return title, "", lines


def merge_continuations(lines):
    out = []
    for lvl, t, cont in lines:
        if t.startswith("+___"):
            t = t[1:]
        code_like = re.match(r"(y?p[A-Z0-9]|ki-?67|c[A-Z]|r?y?c?p?[TNM]\d|n=|e\.g\.)", t, re.I) is not None and not t[:1] in "(["
        prev_open = bool(out) and (re.search(r"[,/(–-]$|\b(of|and|or|the|with|without|to|in|a|an|for|by|from|on|than|as)$", out[-1][1]) is not None)
        prev_is_opt = bool(out) and out[-1][1].startswith("___")
        prev_paren = bool(out) and out[-1][1].count("(") > out[-1][1].count(")")
        starts_lower = ((t[:1].islower() and not code_like and (prev_open or prev_is_opt or prev_paren))
                        or (t[:1] in ")]" ) or (t[:1] == "(" and (prev_is_opt or re.match(r"\((select|specify|see|if|including|e\.g)", t, re.I))))
        only_blank = re.fullmatch(r"_{3,}\s*(%|mm|cm|cm2|mm2|g|cells?|mitoses|hours?|days?)?\s*", t) is not None
        if (cont or starts_lower or only_blank) and out and not (t.startswith("___") and not only_blank):
            out[-1] = (out[-1][0], out[-1][1] + " " + t)
        else:
            out.append((lvl, t))
    return out


def is_section(t: str) -> bool:
    t = NOTE_RE.sub("", t).strip()
    t = re.sub(r"\((AJCC|required|select)[^)]*\)", "", t).strip()
    letters = re.sub(r"[^A-Za-z]", "", t)
    return len(letters) >= 4 and t.upper() == t and not t.startswith(("___", "+", "#")) and len(t) < 70


TNM_GROUP = re.compile(r"^(y?p?[TNM][0-9]?[a-z]?\d?|[IV]{1,3}[A-C]?\d?)\s*:")


def parse_option(t: str):
    body = t[3:].strip()
    inp, unit = None, None
    m = BLANK.search(body)
    if m:
        after = body[m.end():].strip()
        label = body[:m.start()].rstrip(" :")
        u = re.match(r"(mm2|mm|cm|%|g|mL|ml)\b", after, re.I)
        if u:
            unit, inp = u.group(1), "number"
        elif re.search(r"(number|count|exact|Percentage|percent|At least)", label, re.I):
            inp = "number"
        else:
            inp = "text"
    else:
        label = body
    label = clean(label).rstrip("#").strip()
    o = {"label": label, "children": []}
    if inp:
        o["input"] = inp
    if unit:
        o["unit"] = unit
    return o


def parse_question_header(t: str):
    optional = t.startswith("+")
    t = t.lstrip("+").strip()
    multi = bool(re.search(r"select all that apply", t, re.I))
    m = NOTE_RE.search(t)
    note = m.group(1) if m else None
    req_if = re.search(r"\((required only[^)]*|required if[^)]*|required for[^)]*)\)", t, re.I)
    label = re.sub(r"\((select all that apply|Notes? [^)]*|required only[^)]*|required if[^)]*|required for[^)]*)\)", "", t, flags=re.I)
    label = clean(label).rstrip(" :#").strip()
    return label, optional, multi, note, (req_if.group(1) if req_if else None)


def convert(path: Path) -> dict | None:
    title, std, raw = (case_summary_lines_pdftext(path) if path.name.endswith(".pdf.txt")
                       else case_summary_lines(path))
    if not raw:
        return None
    lines = merge_continuations(raw)
    sections, cur_sec = [], None
    qstack = []       # open questions: dicts with "_lvl"
    stats = {"display_lines": 0}

    def new_section(name):
        nonlocal cur_sec
        name = clean(NOTE_RE.sub("", name))
        cur_sec = {"title_en": name, "items": [], "_note": None}
        sections.append(cur_sec)

    pending_def = None    # "# Unremarkable includes …" -> definition of the next "Unremarkable#" option (autopsy)
    for li, (lvl, t) in enumerate(lines):
        mdef = re.match(r"#\s*(\w[\w /()-]*?) includes (.+)$", t)
        if mdef:
            pending_def = clean(mdef.group(2)).rstrip(".")
        if t.startswith(SKIP_PREFIXES):
            stats["display_lines"] += 1
            continue
        if lvl == 0 and is_section(t):
            new_section(t)
            m = NOTE_RE.search(t)
            if m:
                cur_sec["_note"] = m.group(1)
            qstack.clear()
            continue
        if cur_sec is None:
            new_section("SPECIMEN")
        if t.startswith("___"):
            while qstack and qstack[-1]["_lvl"] > lvl:
                qstack.pop()
            if not qstack:
                stats["display_lines"] += 1
                continue
            q = qstack[-1]
            o = parse_option(t)
            o["_lvl"] = lvl
            if pending_def and t.rstrip().endswith("#"):
                o["define_en"] = pending_def
                pending_def = None
            if q["type"] in ("text", "number"):
                inp, unit = q["type"], q.pop("unit", None)
                q["type"] = "choice"
                q["_opts"] = [{"label": "Specify", "input": inp, **({"unit": unit} if unit else {}),
                               "render": "value", "children": [], "_lvl": lvl}]
            # nesting: deeper than the question -> child of last option one level up
            parent = None
            if lvl > q["_lvl"]:
                cands = [x for x in _walk(q["_opts"]) if x["_lvl"] < lvl]
                parent = cands[-1] if cands else None
            (parent["children"] if parent else q["_opts"]).append(o)
            q["_last_opt"] = o
            continue
        # group label inside pTNM option lists (e.g. "pT1: Tumor invades ...")
        if qstack and TNM_GROUP.match(t) and not t.startswith("+"):
            continue
        sentence = t.endswith(".") and not BLANK.search(t) and not NOTE_RE.search(t) and not t.startswith("+")
        nxt = lines[li + 1][1] if li + 1 < len(lines) else ""
        is_q_like = (t.startswith("+") or NOTE_RE.search(t) or BLANK.search(t) or len(t) < 120) \
            and not (sentence and not nxt.startswith("___"))
        if not is_q_like:
            stats["display_lines"] += 1
            continue
        label, optional, multi, note, req_if = parse_question_header(t)
        item = {"label_en": label, "type": "multi" if multi else "choice", "required": not optional,
                "_opts": [], "_lvl": lvl}
        if note:
            item["note"] = note
        if req_if:
            item["hint_en"] = req_if
        blank = BLANK.search(t)
        if blank:
            after = t[blank.end():].strip()
            u = re.match(r"(mm2|mm|cm|%|g|mL)\b", after, re.I)
            item["type"] = "number" if u else "text"
            if u:
                item["unit"] = u.group(1)
            item["label_en"] = clean(re.sub(r":?\s*_{3,}.*$", "", label)).rstrip(" :")
        # parent: innermost open question with lower level whose last option is at a lower level
        while qstack and qstack[-1]["_lvl"] >= lvl:
            qstack.pop()
        if qstack and lvl > 0 and not re.search(r"comment", label, re.I):
            pq = qstack[-1]
            cands = [x for x in _walk(pq["_opts"]) if x["_lvl"] < lvl]
            if cands:
                item["_dep"] = (pq, cands[-1])
        cur_sec["items"].append(item)
        qstack.append(item)
    return finalize(path, title, std, sections, stats)


def _walk(opts):
    for o in opts:
        yield o
        yield from _walk(o["children"])


def _leaves(o):
    if not o["children"]:
        return [o]
    return [x for c in o["children"] for x in _leaves(c)]


def finalize(path, title, std, sections, stats):
    used_sec = set()
    out_secs = []
    for s in sections:
        used = set()
        sec = {"id": slug(s["title_en"], used_sec), "title_en": s["title_en"], "items": []}
        if s["_note"]:
            sec["note"] = s["_note"]
        for it in s["items"]:
            it["id"] = slug(it["label_en"], ALL_IDS)
        for it in s["items"]:
            opts = it.pop("_opts", [])
            it.pop("_lvl", None)
            it.pop("_last_opt", None)
            flat = []
            for o in opts:
                _flatten(o, None, flat, it["type"] == "multi")
            oid = set()
            for o in flat:
                o["id"] = slug(o["label_en"], oid, 30)
            if it["type"] in ("choice", "multi"):
                if flat:
                    it["options"] = [{k: v for k, v in o.items() if not k.startswith("_") and k != "obj"} for o in flat]
                    it["_flat"] = flat
                else:
                    it["type"] = "header"
            sec["items"].append(it)
        out_secs.append(sec)
    # resolve dependencies to option ids (an option with children -> all its leaves)
    for sec in out_secs:
        for it in sec["items"]:
            dep = it.pop("_dep", None)
            if dep:
                pq, popt = dep
                targets = {id(x) for x in _leaves(popt)} | {id(popt)}
                ids = [o["id"] for o in pq.get("_flat", []) if id(o["obj"]) in targets]
                if ids:
                    it["show_if"] = {"item": pq["id"], "in": ids}
    for sec in out_secs:
        for it in sec["items"]:
            it.pop("_flat", None)
            if re.match(r"(p?[TNM] (Category|Suffix)|pT|pN|pM)", it["label_en"]):
                for o in it.get("options", []):
                    if o["label_en"].startswith("pT not assigned"):
                        o["code"] = "pTX"
                    elif o["label_en"].startswith("pN not assigned"):
                        o["code"] = "pNX"
                    else:
                        m = re.match(r"(y?p[TNM][0-9A-Za-z]*(?:\s?\((?:i\+|mol\+|sn|DCIS|Paget|i-|mi)\))?)", o["label_en"])
                        if m and m.group(1) not in ("pT", "pN", "pM"):
                            o["code"] = m.group(1).replace(" ", "")
    ALL_IDS.clear()
    stem = path.stem.split(".REL")[0].rstrip("_.")
    ver = re.search(r"_(\d+\.\d+\.\d+\.\d+)", path.name)
    return {"id": slug(re.sub(r"_\d+\.\d+\.\d+\.\d+.*$", "", stem), set(), 60), "file": path.name,
            "title_en": re.sub(r"^CASE SUMMARY:\s*", "", title).strip(" ()"),
            "cap_name": re.sub(r"_\d.*$", "", stem), "version_cap": ver.group(1) if ver else "",
            "staging": std.replace("Standard(s):", "").strip(), "sections": [s for s in out_secs if s["items"]],
            "_stats": stats}


ALL_IDS: set = set()


def _flatten(o, parent_label, flat, multi):
    label = o["label"]
    full = label
    if parent_label and not re.match(r"y?p[TNM]", label):
        full = f"{parent_label} – {label[:1].lower() + label[1:] if not label[:2].isupper() else label}"
    rec = {"label_en": full, "obj": o}
    for k in ("input", "unit", "render", "define_en"):
        if k in o:
            rec[k] = o[k]
    if not o["children"] or multi:
        flat.append(rec)
    for c in o["children"]:
        _flatten(c, full, flat, multi)


if __name__ == "__main__":
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    total_items = total_opts = 0
    for f in sorted(list(src.glob("*.docx")) + list(src.glob("*.pdf.txt"))):
        try:
            p = convert(f)
        except Exception as e:  # noqa: BLE001
            print("ERROR", f.name, e)
            continue
        if not p:
            print("NO CASE SUMMARY", f.name)
            continue
        n_i = sum(len(s["items"]) for s in p["sections"])
        n_o = sum(len(i.get("options", [])) for s in p["sections"] for i in s["items"])
        total_items += n_i
        total_opts += n_o
        (out / (p["id"] + ".json")).write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{f.name:55} sections={len(p['sections']):2} items={n_i:4} options={n_o:5}")
    print("TOTAL items", total_items, "options", total_opts)
