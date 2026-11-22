"""CAP biomarker templates used as structured addenda (v0.21) and which ones fit which tumour."""
from __future__ import annotations

GENERAL = ("dna_mmr_bmk", "ihc_bmk")
# protocol id prefix / category -> biomarker templates, most specific first
_BY_PROTOCOL = (
    (("breast_",), ("breast_bmk",)),
    (("colorectal_", "appendix", "small_int", "anus"), ("colorectal_bmk", "dna_mmr_bmk")),
    (("stomach", "esophagus"), ("cp_gastric_her2biomarker17_1001", "dna_mmr_bmk")),
    (("gist",), ("gist_bmk",)),
    (("uterus", "ovary", "cervix", "vulva", "vagina", "trophoblast"), ("gynecologic_bmk", "dna_mmr_bmk")),
    (("hn_",), ("hn_bmk",)),
    (("lung", "pleura"), ("lung_bmk",)),
    (("thyroid",), ("cp_biomarker_thyroid_2016_v1001",)),
    (("skin_inv_melanoma", "hn_mucosalmelanoma", "uvea_mel"), ("cp_skin_melanoma_15biomarker_1002",)),
)


def is_biomarker(protocol_id: str) -> bool:
    return protocol_id.endswith("_bmk") or "biomarker" in protocol_id


def biomarker_protocols(protocols: dict) -> list:
    return sorted((p for p in protocols.values() if is_biomarker(p.id)), key=lambda p: p.title)


def suggested(protocol_id: str, protocols: dict) -> list[str]:
    """Templates that fit the case's protocol first, then the general ones (MMR, quantitative IHC)."""
    out: list[str] = []
    for prefixes, ids in _BY_PROTOCOL:
        if protocol_id.startswith(prefixes):
            out += [i for i in ids if i not in out]
    out += [i for i in GENERAL if i not in out]
    return [i for i in out if i in protocols]


def addendum_text(protocol, answers: dict) -> str:
    """Report text of a biomarker template, without the case header (it sits under the case's report)."""
    text = protocol.render_text(answers, {})
    first, _, rest = text.partition("\n")
    return first.replace("SINOPTIČKI IZVEŠTAJ: ", "") + "\n" + rest.strip() + "\n"
