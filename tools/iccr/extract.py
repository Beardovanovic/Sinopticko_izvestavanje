import json, re, docx, pdfplumber
D = json.load(open('datasets.json'))

def clean(s): return " ".join((s or "").replace("\n", " ").split())

def level(s):
    s = clean(s).lower()
    if "core" in s and "non" in s and ("and" in s or "/" in s): return "core+noncore"
    if "non" in s: return "noncore"
    if "core" in s: return "core"
    return None

def from_rows(rows):
    out = []
    for r in rows:
        if len(r) < 2: continue
        lv = level(r[0]); name = clean(r[1])
        if not lv or not name or name.lower().startswith("element name"): continue
        name = re.sub(r"(?<=[A-Z\)])[a-z]{1,2}$", "", name)          # footnote letters (TUMOUR SITEa)
        out.append({"level": lv, "name": name, "values": clean(r[2])[:400] if len(r) > 2 else ""})
    return out

for d in D:
    f = d["local"]; els = []
    try:
        if f.endswith(".docx"):
            doc = docx.Document(f)
            for t in doc.tables:
                rows = [[c.text for c in r.cells] for r in t.rows]
                if rows and any("element" in clean(x).lower() for x in rows[0]):
                    els += from_rows(rows[1:])
        else:
            with pdfplumber.open(f) as pdf:
                for page in pdf.pages:
                    for t in page.extract_tables():
                        els += from_rows(t)
    except Exception as e:
        print("ERR", f, e)
    seen, uniq = set(), []
    for e in els:
        k = e["name"].upper()
        if k not in seen:
            seen.add(k); uniq.append(e)
    d["elements"] = uniq
json.dump(D, open('datasets.json', 'w'), indent=1, ensure_ascii=False)
for d in D:
    c = sum(e["level"] != "noncore" for e in d["elements"])
    print(f"{len(d['elements']):3d} el ({c:2d} core)  {d['title'][:70]}")

# ---- PDFs: element list from the explanatory-note headings "Note 6 – Tumour site (Core)"
import subprocess
NOTE = re.compile(r"^\s*Note\s+(\d+)\s*[–-]\s*(.+?)\s*\((Core and Non-core|Core and non-core|Non-core|Core)\)\s*$", re.M)
for d in D:
    if d["local"].endswith(".docx") and len(d["elements"]) >= 5:
        continue
    txt = subprocess.run(["pdftotext", "-layout", d["local"], "-"], capture_output=True, text=True).stdout \
        if d["local"].endswith(".pdf") else "\n".join(p.text for p in docx.Document(d["local"]).paragraphs)
    joined = re.sub(r"\n\s{6,}(?=[a-z(])", " ", txt)                  # re-join wrapped headings
    els, seen = [], set()
    for m in NOTE.finditer(joined):
        name = clean(m.group(2)); k = name.upper()
        if k in seen: continue
        seen.add(k)
        els.append({"level": level(m.group(3)), "name": name.upper(), "values": "", "note": int(m.group(1))})
    if len(els) > len(d["elements"]):
        d["elements"] = els
        d["parsed_from"] = "notes"
json.dump(D, open('datasets.json', 'w'), indent=1, ensure_ascii=False)
print("---- after note parsing")
for d in D:
    c = sum(e["level"] != "noncore" for e in d["elements"])
    if len(d["elements"]) < 8: print(f"{len(d['elements']):3d} el ({c:2d} core)  {d['title'][:70]}  {d['local']}")
