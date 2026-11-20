"""Structured exports: JSON and HL7 v2.5.1 ORU^R01."""
from __future__ import annotations

import json
from datetime import datetime

APP_NAME = "SINOPTIK"


def to_json(protocol, answers: dict, meta: dict) -> str:
    doc = {
        "format": "sinoptik-report/1",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "case": {k: meta.get(k, "") for k in ("case_number", "patient", "patient_id", "pathologist", "status")},
        "protocol": {"id": protocol.id, "title": protocol.title, "source": protocol.source,
                     "version": protocol.version, "staging": protocol.staging},
        "elements": protocol.render_items(answers, include_excluded=True),  # all data, flagged in_report
        "answers": answers,
        "report_text": protocol.render_text(answers, meta),
    }
    return json.dumps(doc, ensure_ascii=False, indent=2)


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
        f"PID|1||{_esc(meta.get('patient_id', ''))}||{_esc(meta.get('patient', ''))}",
        f"OBR|1||{case_no}|{_esc(protocol.id)}^{_esc(protocol.title)}^L|||{ts}|||||||||"
        f"{_esc(meta.get('pathologist', ''))}||||||{ts}||SP|{status}",
    ]
    n = 1
    for row in protocol.render_items(answers):
        vt = "NM" if row["type"] == "number" else "ST"
        obs_id = f"{_esc(row['item_id'])}^{_esc(row['label'])}^L"
        value = row["value"]
        if vt == "NM":
            value = str(row["raw"]).replace(",", ".")
        segs.append(f"OBX|{n}|{vt}|{obs_id}|{_esc(row['section'])}|{_esc(value)}||||||{status}")
        n += 1
    segs.append(f"OBX|{n}|TX|REPORT^Sinoptički izveštaj^L||{_esc(protocol.render_text(answers, meta))}||||||{status}")
    return "\r".join(segs) + "\r"
