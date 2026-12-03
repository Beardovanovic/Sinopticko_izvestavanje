"""v0.73.2: SNOMED CT is removed from the program (Bojan, 3 Dec 2026).

No template, form, report, export or UI text carries a SNOMED CT code or the word. Answers saved by older versions
may still hold a "snomed" value: it stays in the database, but is never shown, printed or exported, and such a case
opens and saves as before.
"""
import json
import re
from pathlib import Path

import pytest

from sinoptik import export, nt_codes
from sinoptik.db import CaseDB
from sinoptik.engine import Option, load_all

ROOT = Path(__file__).resolve().parents[1]
WORD = re.compile(r"snomed", re.I)
OLD = {"diagnosis": ["chronic"], "stones": "absent", "dysplasia": "none", "icd10": "K81.1", "snomed": "20824003"}


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def test_no_snomed_in_protocol_files():
    files = sorted((ROOT / "protocols").rglob("*.json"))
    assert files
    for f in files:
        assert not WORD.search(f.read_text(encoding="utf-8")), f.name


def test_no_snomed_in_ui_texts():
    for f in sorted((ROOT / "sinoptik" / "ui").glob("*.py")):
        assert not WORD.search(f.read_text(encoding="utf-8")), f.name
    # outside the UI only the two places that keep old saved values out of sight may name it
    named = {f.name for f in (ROOT / "sinoptik").glob("*.py") if WORD.search(f.read_text(encoding="utf-8"))}
    assert named <= {"nt_codes.py", "export.py"}, named


def test_no_snomed_in_loaded_templates(protocols):
    assert "snomed" not in Option.__dataclass_fields__
    assert "nt_snomed" not in nt_codes.SUGGESTERS and "nt_snomed" not in nt_codes.CHECKS
    for pid, p in protocols.items():
        texts = [p.title, p.report_title or ""] + [s.title for s in p.sections]
        for it in p.items():
            assert it.id != "snomed", pid
            texts += [it.label, it.hint or ""] + [o.label for o in it.options]
        assert not any(WORD.search(t) for t in texts), pid
        assert not any("snomed" in r for r in p.code_rules), pid
        if nt_codes.applies(p):
            sec = next(s for s in p.sections if s.id == nt_codes.SECTION_ID)
            assert [i.id for i in sec.items] == ["icd10"], pid
            assert sec.title == "Šifre (MKB-10)"


def test_old_saved_snomed_is_not_shown_printed_or_exported(protocols, tmp_path):
    p = protocols["nt_gallbladder"]
    assert "snomed" not in p.suggestions(OLD)
    assert p.suggestions(OLD)["icd10"][0] == "K81.1"
    meta = {"case_number": "77/26", "patient_id": "5", "pathologist": "Dr X", "status": "draft",
            "addenda": [{"n": 1, "kind": "text", "answers": {"snomed": "65275009", "x": "1"}, "text": "a",
                        "created_at": "2026-12-03T07:00:00", "signed_by": "x", "signature": "Dr X"}]}
    text = p.render_text(OLD, meta)
    assert "K81.1" in text and "20824003" not in text and not WORD.search(text)
    js = export.to_json(p, OLD, meta)
    assert "20824003" not in js and "65275009" not in js and not WORD.search(js)
    assert json.loads(js)["answers"]["icd10"] == "K81.1" and json.loads(js)["addenda"][0]["answers"] == {"x": "1"}
    hl7 = export.to_hl7(p, OLD, meta)
    assert "20824003" not in hl7 and not WORD.search(hl7)

    db = CaseDB(tmp_path / "s.db")
    cid = db.save(None, meta, p, OLD, text, "draft")       # a case saved with an old SNOMED answer
    case = db.get(cid)
    assert case["answers"]["snomed"] == "20824003"          # stored value stays untouched
    db.save(cid, meta, p, case["answers"], p.render_text(case["answers"], meta), "final")   # reopen + save works
    assert db.get(cid)["answers"]["snomed"] == "20824003"
    assert not WORD.search(db.get(cid)["report_text"] or "")
