"""ICCR datasets mapped onto the CAP protocols (v0.24).

Data: sinoptik/data/iccr.json, built by tools/iccr/build_iccr.py from the newest edition of every ICCR dataset
(element table of the Word file, or the note headings of the PDF). For each protocol: its ICCR dataset and, for
each ICCR core / non-core element, the protocol questions that record it. The mapping is shown, not enforced:
CAP stays the reporting standard; the ICCR tab shows how complete the report is against ICCR.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .engine import is_answered

_DATA = Path(__file__).parent / "data" / "iccr.json"
ANCILLARY = re.compile(r"(?i)ancillary|immuno|molecular|biomarker|mismatch|her2|receptor|alteration|amplification|"
                       r"codeletion|rearrangement|deletion|expression|profiling|ki-?67|p16|hpv|ebv|ttf1|polyomavirus")
LEVEL_LABEL = {"core": "osnovni", "core+noncore": "osnovni / dodatni", "noncore": "dodatni"}


@lru_cache(maxsize=1)
def data() -> dict:
    return json.loads(_DATA.read_text(encoding="utf-8"))


def dataset_for(protocol_id: str) -> dict | None:
    d = data()
    p = d["protocols"].get(protocol_id)
    if not p:
        return None
    ds = d["datasets"][p["dataset"]]
    return {"slug": p["dataset"], "title": ds["title"], "edition": ds["edition"], "url": ds["url"],
            "elements": p["elements"]}


@dataclass
class ElementStatus:
    name: str
    level: str            # core | core+noncore | noncore
    state: str            # done | open | addendum | absent
    items: list[str]
    first_open: str | None = None

    @property
    def core(self) -> bool:
        return self.level != "noncore"


def status(protocol, answers: dict, addenda: list[dict] | None = None) -> list[ElementStatus]:
    """State of every ICCR element for the current answers. 'addendum': ancillary element recorded in a signed
    biomarker addendum; 'absent': the CAP protocol has no question for it (record it in a comment if needed)."""
    ds = dataset_for(protocol.id)
    if not ds:
        return []
    out = []
    bmk = any(a.get("kind") == "biomarker" for a in addenda or [])
    from .iccr_sr import SKIP
    for e in ds["elements"]:
        if SKIP.match(e["name"].upper()):
            continue
        items = [i for i in e["items"] if _exists(protocol, i)]
        if not items:
            state = "addendum" if bmk and ANCILLARY.search(e["name"]) else "absent"
            out.append(ElementStatus(e["name"], e["level"], state, []))
            continue
        visible = [it for i in items for it in _expand(protocol, i) if protocol.is_visible(it, answers)]
        done = any(is_answered(it, answers) for it in visible)
        if not done and bmk and ANCILLARY.search(e["name"]):
            out.append(ElementStatus(e["name"], e["level"], "addendum", items))
            continue
        first = next((it.id for it in visible if not is_answered(it, answers)), items[0])
        out.append(ElementStatus(e["name"], e["level"], "done" if done else "open", items, None if done else first))
    return out


def _expand(protocol, item_id: str) -> list:
    """A header stands for the questions that follow it in its section (up to the next header)."""
    it = protocol.item(item_id)
    if it.type != "header":
        return [it]
    for sec in protocol.sections:
        ids = [x.id for x in sec.items]
        if item_id in ids:
            out = []
            for x in sec.items[ids.index(item_id) + 1:]:
                if x.type == "header":
                    break
                out.append(x)
            return out
    return []


def _exists(protocol, item_id: str) -> bool:
    try:
        protocol.item(item_id)
        return True
    except KeyError:
        return False


def summary(states: list[ElementStatus]) -> tuple[int, int]:
    """(core elements recorded, core elements the protocol can record)."""
    core = [s for s in states if s.core and s.state != "absent"]
    return sum(1 for s in core if s.state in ("done", "addendum")), len(core)


def pretty(name: str) -> str:
    """Serbian name of an ICCR element (falls back to the ICCR wording in sentence case)."""
    from .iccr_sr import serbian
    sr = serbian(name)
    if sr:
        return sr
    s = name.strip()
    return s[:1].upper() + s[1:].lower()
