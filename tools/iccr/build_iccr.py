"""Builds sinoptik/data/iccr.json – which ICCR dataset (newest edition) belongs to each protocol and which
protocol questions cover its core / non-core elements (v0.24).

    python tools/iccr/build_iccr.py <folder with datasets.json produced by extract.py>

datasets.json comes from tools/iccr/extract.py: element tables of the ICCR Word files, or for PDF-only datasets
the explanatory-note headings ("Note 6 – Tumour site (Core)").
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))
from sinoptik.engine import load_all  # noqa: E402
import rules as R  # noqa: E402


def item_text(it):
    return f"{it.id} {it.label_en or ''}"


def main(src: Path):
    D = {d["slug"]: d for d in json.load(open(src / "datasets.json", encoding="utf-8"))}
    P = load_all(ROOT / "protocols")
    out = {"source": "ICCR published datasets (iccr-cancer.org), newest edition of each", "datasets": {}, "protocols": {}}
    for slug, d in D.items():
        out["datasets"][slug] = {"title": d["title"].replace(" - ICCR", "").strip(), "edition": d.get("edition"),
                                 "url": d["url"], "elements": [{"name": e["name"], "level": e["level"]}
                                                               for e in d["elements"]
                                                               if not re.match(r"(?i)(non-?)?core elements are", e["name"])]}
    stats = []
    for pid, slug in R.PROTOCOL_DATASET.items():
        if pid not in P or slug not in D:
            print("skip", pid, slug)
            continue
        p = P[pid]
        items = list(p.items())                      # headers too: their questions follow them
        rows = []
        for e in D[slug]["elements"]:
            if re.match(r"(?i)(non-?)?core elements are", e["name"]):
                continue
            hits = []
            for name_rx, item_rx in R.ELEMENT_RULES:
                if re.search(name_rx, e["name"]):
                    hits = [it.id for it in items if re.search(item_rx, item_text(it))
                            and ("margin" not in it.id or "MARGIN" in e["name"].upper())
                            and ("comment" not in it.id or "COMMENT" in e["name"].upper())
                            and not it.id.startswith("icd")]
                    if hits:
                        break
            rows.append({"name": e["name"], "level": e["level"], "items": hits[:12]})
        out["protocols"][pid] = {"dataset": slug, "elements": rows}
        core = [r for r in rows if r["level"] != "noncore"]
        stats.append((pid, len(core), sum(1 for r in core if r["items"])))
    (ROOT / "sinoptik" / "data" / "iccr.json").write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")
    tc, tm = sum(s[1] for s in stats), sum(s[2] for s in stats)
    print(f"protocols {len(stats)}; ICCR core elements {tc}, matched {tm} ({100*tm/tc:.0f}%)")
    return out


if __name__ == "__main__":
    main(Path(sys.argv[1]))
