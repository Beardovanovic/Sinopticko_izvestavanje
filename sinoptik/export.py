"""Structured exports: JSON and HL7 v2.5.1 ORU^R01."""
from __future__ import annotations

import json
from datetime import datetime

from . import case_sections, gross, nt_codes

APP_NAME = "BRPIS"


def to_json(protocol, answers: dict, meta: dict) -> str:
    doc = {
        "format": "sinoptik-report/1",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "case": {k: meta.get(k, "") for k in ("case_number", "patient_id", "pathologist", "status")},
        "protocol": {"id": protocol.id, "title": protocol.title, "source": protocol.source,
                     "version": protocol.version, "staging": protocol.staging},
        "elements": protocol.render_items(answers, include_excluded=True,           # all data, flagged in_report;
                                          numbers=_numbers(protocol, meta)),  # a range: every number's box
        "answers": _shown(answers),
        **case_sections.export(answers),             # v0.38: results of the laboratory, by name
        "report_text": _full_text(protocol, answers, meta),
        "version": meta.get("version", 1),
        "addenda": [{k: _shown(a.get(k)) if k == "answers" else a.get(k)
                     for k in ("n", "kind", "protocol_id", "answers", "text", "created_at", "signed_by", "signature")}
                    for a in meta.get("addenda") or []],
    }
    return json.dumps(doc, ensure_ascii=False, indent=2)


def _numbers(protocol, meta: dict) -> list[str]:
    """A range case (11123-11128/26): its numbers, for the Makroskopski opis of every number (v0.82)."""
    return gross.range_numbers(protocol, meta.get("case_number"))


def _shown(answers):
    """Answers without the keys of removed features that older versions saved (v0.73.2: SNOMED CT)."""
    if not isinstance(answers, dict):
        return answers
    return {k: v for k, v in answers.items() if k not in nt_codes.STORED_ONLY}


def _full_text(protocol, answers: dict, meta: dict) -> str:
    """The report with its addenda. meta['signed_text']: the text a signed report was signed with (code review C38,
    decision 1 of fix group 2): exported as it is, never rendered again."""
    from .db import compose_report
    body = meta.get("signed_text") or protocol.render_text(answers, meta)
    return compose_report(body, meta.get("addenda") or [])


def _esc(s: str) -> str:
    """HL7 escaping for field content."""
    s = str(s)
    return (s.replace("\\", "\\E\\").replace("|", "\\F\\").replace("^", "\\S\\")
             .replace("&", "\\T\\").replace("~", "\\R\\").replace("\r", " ").replace("\n", "\\.br\\"))


def to_hl7(protocol, answers: dict, meta: dict, facility: str = "IOV-PATOLOGIJA") -> str:
    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    status = "F" if meta.get("status") == "final" else "P"
    case_no = _esc(meta.get("case_number", ""))
    segs = [
        f"MSH|^~\\&|{APP_NAME}|{facility}|||{ts}||ORU^R01^ORU_R01|{case_no}-{ts}|P|2.5.1|||||UNICODE UTF-8",
        f"PID|1||{_esc(meta.get('patient_id', ''))}||",   # no patient name (anonymous)
        f"OBR|1||{case_no}|{_esc(protocol.id)}^{_esc(protocol.title)}^L|||{ts}|||||||||"
        f"{_esc(meta.get('pathologist', ''))}||||||{ts}||SP|{status}",
    ]
    n = 1
    for row in protocol.render_items(answers, numbers=_numbers(protocol, meta)):
        vt = "NM" if row["type"] == "number" else "ST"
        obs_id = f"{_esc(row['item_id'])}^{_esc(row['label'])}^L"
        value = row["value"]
        if vt == "NM":
            value = str(row["raw"]).replace(",", ".")
        sub = row["section"] + (f" {row['number']}" if row.get("number") else "")   # a range: which number
        segs.append(f"OBX|{n}|{vt}|{obs_id}|{_esc(sub)}|{_esc(value)}||||||{status}")
        n += 1
    # v0.49: immunohistochemistry – one observation per antibody with a result, the sub-ID is its place in the list
    from . import ihc
    value = case_sections.ihc_value_of(answers)
    rows = ihc.rows_of(value) if ihc.is_v2(value) else []
    for k, r in enumerate((r for r in rows if r["result"] and ihc.complete(r)), 1):
        segs.append(f"OBX|{n}|ST|IHC^Imunohistohemija^L|{k}|{_esc(ihc.phrase(r, rows))}||||||{status}")
        n += 1
    segs.append(f"OBX|{n}|TX|REPORT^Sinoptički izveštaj^L||{_esc(_full_text(protocol, answers, meta))}||||||{status}")
    for a in meta.get("addenda") or []:          # each signed addendum also as its own observation
        n += 1
        segs.append(f"OBX|{n}|TX|ADDENDUM^Dodatak^L|{a['n']}|{_esc(a['text'] + chr(10) + a['signature'])}||||||F")
    return "\r".join(segs) + "\r"
