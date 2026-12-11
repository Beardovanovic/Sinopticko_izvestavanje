"""Lengths in millimetres (v0.57, schema 16).

Bojan, 29 Nov 2026: "Change all measurement units from cm to mm, adjust protocols and suggestions accordingly."
Every length the user enters or the program prints is in mm. The protocol templates were converted once with
tools/cm_to_mm.py, which also wrote data/cm_to_mm.json: for every protocol the answer keys that held centimetres
before v0.57. CaseDB.upgrade (schema 16) uses that list to multiply the stored answers of the existing cases by 10
exactly once, so an old case opens and prints in mm with the same real size.

Kept in cm on purpose (coordinator, 29 Nov): whole-body measurements of the adult autopsy – body length, calf
circumference and the thickness of the abdominal panniculus (KEEP_CM), and the whole-body lengths and circumferences
of the perinatal and paediatric autopsy templates (foot length and the placenta stay in mm). Volumes (cm³) in the CAP notes are kept too.

No Qt in this module.
"""
from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

MANIFEST = Path(__file__).resolve().parent / "data" / "cm_to_mm.json"
MIGRATION_KEY = "cm_to_mm_v16"          # settings row written by the schema 16 migration (counts)

# (protocol id, item id) of whole-body measurements that stay in cm
KEEP_CM = {("autopsy_adult", "body_length_in_centimeters"),
           ("autopsy_adult", "mid_calf_circumference"),
           ("autopsy_adult", "greatest_abdominal_panniculus_thickness"),
           # own perinatal and paediatric autopsy templates: whole-body lengths and circumferences
           ("autopsy_perinatal", "crown_heel_length"), ("autopsy_perinatal", "crown_rump_length"),
           ("autopsy_perinatal", "head_circumference"), ("autopsy_perinatal", "chest_circumference"),
           ("autopsy_perinatal", "abdominal_circumference"),
           ("autopsy_pediatric", "body_length"), ("autopsy_pediatric", "head_circumference")}

_NUM = r"\d+(?:[.,]\d+)?"
_JOIN = r"(?:\s*[–—-]\s*|\s+do\s+|\s+to\s+|\s*[x×X*]\s*|\s*/\s*)(?:[<>≤≥]\s*)?"   # 2–5, 2 do ≤ 5, 3 x 2, 3 / 5
# a number, or a range / dimensions of numbers, followed by cm (not cm² / cm³); a number glued to a letter or
# another number (pT1, 4.3.1) is not a measurement
_CM_GROUP = re.compile(rf"(?<![\w.,]){_NUM}(?:\s*cm)?(?:{_JOIN}{_NUM}(?:\s*cm)?)*\s*cm(?![²³\w^])")
_NUM_RE = re.compile(_NUM)


def scale(value, factor: int = 10) -> str:
    """'3,5' -> '35', '0.25' -> '2.5', '2' -> '20' – exact decimal arithmetic, the decimal mark kept."""
    s = str(value).strip()
    comma = "," in s
    try:
        d = Decimal(s.replace(",", ".")) * factor
    except InvalidOperation:
        return s
    out = format(d.normalize(), "f")
    if "." in out:
        out = out.rstrip("0").rstrip(".")
    return out.replace(".", ",") if comma else out


def _group(m: re.Match) -> str:
    g = _NUM_RE.sub(lambda n: scale(n.group(0)), m.group(0))
    g = re.sub(r"(\s*)cm(?=\s*(?:[–—-]|do\b|to\b|[x×X*/]))", r"\1mm", g)     # "2 cm – 5 cm" inner units
    return re.sub(r"cm$", "mm", g)


_WORDS = [  # (pattern, replacement) after the numbers – Serbian and English unit words
    (r"\bcentimetrima\b", "milimetrima"), (r"\bcentimetara\b", "milimetara"), (r"\bcentimetri\b", "milimetri"),
    (r"\bcentimetra\b", "milimetra"), (r"\bcentimetar\b", "milimetar"), (r"\bcentimetru\b", "milimetru"),
    (r"\bCentimetrima\b", "Milimetrima"), (r"\bCentimeters\b", "Millimeters"), (r"\bcentimeters\b", "millimeters"),
    (r"\bCentimeter\b", "Millimeter"), (r"\bcentimeter\b", "millimeter"), (r"\bCentimetres\b", "Millimetres"),
    (r"\bcentimetres\b", "millimetres"),
    (r"\b(po|na) cm\b", "na 10 mm"), (r"\bper cm\b", "per 10 mm"),
    (r"(?<![\w²³])cm(?![²³\w^])", "mm"),
]


def text_to_mm(s: str) -> str:
    """A template / note text with every centimetre length written in millimetres:
    'tumor veći od 2 cm' -> 'tumor veći od 20 mm', '1,0–2,0 cm' -> '10–20 mm', '3 x 2,5 cm' -> '30 x 25 mm',
    'u centimetrima (cm)' -> 'u milimetrima (mm)'. cm² and cm³ are left as they are."""
    if not s or "cm" not in s.lower() and "centimet" not in s.lower():
        return s
    s = _CM_GROUP.sub(_group, s)
    for rx, rep in _WORDS:
        s = re.sub(rx, rep, s)
    return s


# ------------------------------------------------------------------ stored answers
_DIMS_ONLY = re.compile(rf"^\s*{_NUM}(?:\s*[x×X*]\s*{_NUM})*\s*(?:cm)?\s*\.?\s*$", re.I)


def number_to_mm(value):
    """A stored number answer (str / int / float) in cm -> the same in mm; anything that is not a number stays."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return float(scale(str(value))) if isinstance(value, float) else int(scale(str(value)))
    s = str(value)
    if not re.fullmatch(rf"\s*-?{_NUM}\s*", s):
        return value
    return scale(s.strip())


def dims_to_mm(value):
    """A free-text dimension answer whose label said cm ('3 x 2', '3,5 × 2 cm') -> mm ('30 x 20', '35 × 20 mm').
    A text that is not only numbers is left as written; without any unit it gets ' cm' so it still reads right."""
    if not isinstance(value, str) or not value.strip():
        return value
    if _DIMS_ONLY.match(value):
        out = _NUM_RE.sub(lambda n: scale(n.group(0)), value)
        return re.sub(r"cm", "mm", out, flags=re.I)
    if re.search(r"\d", value) and not re.search(r"(?<!\w)(?:cm|mm|centimet|milimet)", value, re.I):
        return value.rstrip() + " cm"
    return value


def load_manifest(path: Path = MANIFEST) -> dict:
    """{protocol id: {"number": [answer keys], "dims": [answer keys]}} of the fields that were cm before v0.57."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# Fields of the "Makroskopski opis" section (gross.py) that were cm in every resection / biopsy protocol
GROSS_NUMBER = ("gross_length",)
GROSS_DIMS = ("gross_dimensions",)


def convert_answers(answers: dict, protocol_id: str, manifest: dict) -> tuple[dict, int]:
    """(answers in mm, number of values changed). Only the keys listed in the manifest (and the gross fields)."""
    if not isinstance(answers, dict):
        return answers, 0
    m = manifest.get(protocol_id) or {}
    out, n = dict(answers), 0
    for key in (*m.get("number", ()), *GROSS_NUMBER):
        if key in out:
            new = number_to_mm(out[key])
            if new != out[key]:
                out[key], n = new, n + 1
    for key in (*m.get("dims", ()), *GROSS_DIMS):
        if key in out:
            new = dims_to_mm(out[key])
            if new != out[key]:
                out[key], n = new, n + 1
    return out, n


# ------------------------------------------------------------------ schema 16
_SLOT_CM = re.compile(r"⟦(DIM|DUZ|MERA):cm⟧", re.I)          # the skeletons are lower case


def slots_to_mm(masked: str | None) -> str | None:
    """Wording data (wording.py) holds no numbers, only typed slots: ⟦DIM:cm⟧ -> ⟦DIM:mm⟧ and so on."""
    return _SLOT_CM.sub(lambda m: f"⟦{m.group(1)}:mm⟧", masked) if masked else masked


def migrate(conn, manifest: dict | None = None) -> dict:
    """Schema 16 (v0.57): the stored answers of every case, replaced report version and addendum from cm to mm,
    and the slots of the learned wording. Runs once: the counts go to settings[MIGRATION_KEY], and a database that
    has that row is not touched again (CaseDB.upgrade calls it only below schema 16 as well). The signed report
    texts (cases.report_text, report_versions.report_text, addenda.text) and the audit snapshots stay as written.
    The caller commits."""
    if conn.execute("SELECT 1 FROM settings WHERE key=?", (MIGRATION_KEY,)).fetchone():
        return {}
    manifest = load_manifest() if manifest is None else manifest
    done = {"cases": 0, "versions": 0, "addenda": 0, "values": 0, "wording": 0}
    for table, key in (("cases", "cases"), ("report_versions", "versions"), ("addenda", "addenda")):
        for rid, pid, blob in conn.execute(f"SELECT id, protocol_id, answers FROM {table}"
                                           " WHERE answers IS NOT NULL").fetchall():
            try:
                answers = json.loads(blob)
            except (TypeError, ValueError):
                continue
            new, n = convert_answers(answers, pid or "", manifest)
            if n:
                conn.execute(f"UPDATE {table} SET answers=? WHERE id=?", (json.dumps(new, ensure_ascii=False), rid))
                done[key] += 1
                done["values"] += n
    for table, cols in (("wording_docs", ("masked",)), ("wording_sents", ("skeleton", "text")),
                        ("wording_log", ("draft", "final"))):
        for col in cols:
            for rid, val in conn.execute(f"SELECT rowid, {col} FROM {table} WHERE {col} LIKE '%:cm⟧%'").fetchall():
                conn.execute(f"UPDATE {table} SET {col}=? WHERE rowid=?", (slots_to_mm(val), rid))
                done["wording"] += 1
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)",
                 (MIGRATION_KEY, ";".join(f"{k}={v}" for k, v in done.items())))
    return done
