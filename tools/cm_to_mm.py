"""v0.57: converts the protocol templates and the Serbian CAP notes from centimetres to millimetres.

    python tools/cm_to_mm.py            # converts protocols/*.json and protocols/napomene/*.json in place
                                        # and writes sinoptik/data/cm_to_mm.json (the fields that were cm)

Run once for v0.57; capconv/build.py runs convert_protocol() on every template it builds, so a regenerated
template is in mm as well. Running it again on converted files changes nothing (no cm left) and keeps the
manifest: the manifest lists the fields that held cm in the saved cases, so it is merged, never shrunk.
Item and option ids stay as they are (saved answers are keyed by them); only texts and units change.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sinoptik.units import KEEP_CM, MANIFEST, text_to_mm  # noqa: E402

SKIP_KEYS = {"id", "type", "input", "show_if", "item", "in", "suggest", "check", "cap_file", "source", "version",
             "render", "code", "required", "unit"}
_CM_LABEL = re.compile(r"centimet|\bcm\b", re.I)


def _texts(o):
    """Every text of a JSON node (not ids, conditions or units) converted to mm."""
    if isinstance(o, str):
        return text_to_mm(o)
    if isinstance(o, list):
        return [_texts(x) for x in o]
    if isinstance(o, dict):
        return {k: (v if k in SKIP_KEYS else _texts(v)) for k, v in o.items()}
    return o


def _item(pid: str, it: dict, number: list, dims: list) -> dict:
    if (pid, it.get("id")) in KEEP_CM:
        return it
    out = _texts(it)
    if it.get("unit") == "cm":
        out["unit"] = "mm"
        number.append(it["id"])
    elif it.get("type") == "text" and _CM_LABEL.search(f"{it.get('label', '')} {it.get('label_en', '')} {it.get('hint', '')}"):
        dims.append(it["id"])
    for o_old, o_new in zip(it.get("options") or [], out.get("options") or []):
        if o_old.get("unit") == "cm":
            o_new["unit"] = "mm"
            if o_old.get("input") in ("number", "integer"):
                number.append(f"{it['id']}:{o_old['id']}")
            else:
                dims.append(f"{it['id']}:{o_old['id']}")
    return out


def convert_protocol(d: dict) -> tuple[dict, dict]:
    """(protocol in mm, {"number": [...], "dims": [...]} answer keys that were cm)."""
    pid = d.get("id", "")
    number: list[str] = []
    dims: list[str] = []
    out = {k: (v if k in SKIP_KEYS or k == "sections" else _texts(v)) for k, v in d.items()}
    secs = []
    for sec in d.get("sections") or []:
        s = {k: (v if k == "items" or k in SKIP_KEYS else _texts(v)) for k, v in sec.items()}
        s["items"] = [_item(pid, it, number, dims) for it in sec.get("items") or []]
        secs.append(s)
    if "sections" in d:
        out["sections"] = secs
    return out, {"number": number, "dims": dims}


def _dump(d, raw: str) -> str:
    for ind in (1, 2):
        if json.dumps(json.loads(raw), ensure_ascii=False, indent=ind) == raw.rstrip("\n"):
            return json.dumps(d, ensure_ascii=False, indent=ind) + ("\n" if raw.endswith("\n") else "")
    # a hand-formatted template (dojka_*, kolon_*): converted as text, so its layout stays; it must give the same
    # data as the converted JSON
    out = text_to_mm(raw)
    if json.loads(out) != d:
        raise SystemExit("hand-formatted file differs after conversion as text – convert it by hand")
    return out


def main() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else {}
    for f in sorted((ROOT / "protocols").glob("*.json")):
        raw = f.read_text(encoding="utf-8")
        new, keys = convert_protocol(json.loads(raw))
        old = manifest.get(new["id"], {"number": [], "dims": []})
        merged = {k: sorted(set(old.get(k, [])) | set(keys[k])) for k in ("number", "dims")}
        if merged["number"] or merged["dims"]:
            manifest[new["id"]] = merged
        if json.loads(raw) != new:
            f.write_text(_dump(new, raw), encoding="utf-8")
            print("converted", f.name, len(keys["number"]), "number,", len(keys["dims"]), "text")
    for f in sorted((ROOT / "protocols" / "napomene").glob("*.json")):
        raw = f.read_text(encoding="utf-8")
        d = json.loads(raw)
        if d.get("protocol") and any(p == d["protocol"] and i == "*" for p, i in KEEP_CM):
            continue
        new = {k: (v if k in ("protocol", "cap_file", "status") else _texts(v)) for k, v in d.items()}
        if new != d:
            f.write_text(_dump(new, raw), encoding="utf-8")
            print("converted", f"napomene/{f.name}")
    MANIFEST.write_text(json.dumps(dict(sorted(manifest.items())), ensure_ascii=False, indent=1) + "\n",
                        encoding="utf-8")


if __name__ == "__main__":
    main()
