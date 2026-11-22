"""Writes docs/ICCR_mapiranje.md – overview of the ICCR mapping for review (v0.24)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from sinoptik.engine import load_all  # noqa: E402
from sinoptik.iccr_sr import SKIP, serbian  # noqa: E402

d = json.loads((ROOT / "sinoptik" / "data" / "iccr.json").read_text(encoding="utf-8"))
P = load_all(ROOT / "protocols")
lines = ["# Mapiranje CAP protokola na ICCR setove podataka", "",
         "Za svaki protokol: odgovarajući ICCR set podataka (najnovije izdanje), koliko osnovnih (core) ICCR elemenata "
         "protokol beleži i koji osnovni elementi nemaju odgovarajuće pitanje u CAP protokolu (mogu se navesti u "
         "komentaru). Napravljeno skriptom `tools/iccr/build_iccr.py` + `tools/iccr/report.py`; u programu kartica "
         "**ICCR**.", "",
         "| Protokol | ICCR set podataka | Izdanje | Osnovni elementi u protokolu |", "|---|---|---|---|"]
gaps = []
tot_c = tot_m = 0
for pid, v in sorted(d["protocols"].items(), key=lambda kv: P[kv[0]].title):
    ds = d["datasets"][v["dataset"]]
    core = [e for e in v["elements"] if e["level"] != "noncore" and not SKIP.match(e["name"].upper())]
    have = [e for e in core if e["items"]]
    tot_c += len(core); tot_m += len(have)
    lines.append(f"| {P[pid].title} | [{ds['title']}]({ds['url']}) | {ds['edition']}. | {len(have)} / {len(core)} |")
    miss = [serbian(e["name"]) or e["name"] for e in core if not e["items"]]
    if miss:
        gaps.append(f"- **{P[pid].title}**: " + "; ".join(miss))
lines += ["", f"Ukupno: {tot_m} od {tot_c} osnovnih ICCR elemenata ima odgovarajuće pitanje u CAP protokolu "
               f"({100 * tot_m / tot_c:.0f}%).", "",
          "## Osnovni ICCR elementi bez pitanja u CAP protokolu", ""] + gaps + [
          "", "## Protokoli bez ICCR seta podataka", "",
          ", ".join(sorted(p.title for p in P.values() if p.id not in d["protocols"] and p.kind in ("Resekcija", "Biopsija")))]
(ROOT / "docs" / "ICCR_mapiranje.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
print(tot_m, tot_c, len(gaps))
