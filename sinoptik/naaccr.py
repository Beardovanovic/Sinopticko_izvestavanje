"""Cancer registry export: NAACCR Standards for Cancer Registries Volume V, Laboratory Electronic Pathology
Reporting Guidelines, version 5.1 (January 2024) – HL7 v2.5.1 ORU^R01 (v0.25).

Message per finalized case:
  MSH  … MSH-18 UNICODE UTF-8, MSH-21 VOL_V_51_ORU_R01^NAACCR_CP
  PID  PID-3 = hospital patient ID (MR). Sinoptik keeps no names: PID-5 is sent empty (name type U) – identity
       is added by the registry or from the hospital information system.
  ORC  RE, ordering facility
  [OBR 60567-5 Comprehensive pathology report panel]       – only when the case has addenda
  OBR  60568-3 Synoptic report, "CAP Synoptic Segmented" (Vol V 3.4.2):
       OBX 60573-3 template source · OBX 60572-5 template ID · OBX 60574-1 template version,
       then OBX "Header" rows for sections (OBX-4 = section number) and one OBX per question/answer
       (question in OBX-3.2, answer in OBX-5, OBX-4 = its section).
  OBR  35265-8 Pathology report addendum – each signed text addendum (narrative, OBX 35265-8)
  OBR  60569-1 Report addendum.synoptic – each biomarker addendum (CAP Synoptic Segmented)
Amended report (version > 1): OBR-25 / OBX-11 = C, otherwise F. Drafts are never exported (Vol V 1.5.1.4).
Batch: BHS … BTS around the messages (Vol V 2.8).
"""
from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from . import case_sections, gross
from . import ihc as IHC
from .engine import HEADER, excluded_items, format_value
from .export import _esc

PROFILE = "VOL_V_51_ORU_R01^NAACCR_CP"


@dataclass
class Settings:
    facility_name: str = "Institut za onkologiju Vojvodine – Patologija"
    facility_id: str = ""
    receiving_app: str = ""
    receiving_facility: str = "Registar za rak"
    processing: str = "T"          # T = test / training, P = production
    language: str = "sr"           # sr = Serbian report text, en = original CAP English wording

    KEYS = ("facility_name", "facility_id", "receiving_app", "receiving_facility", "processing", "language")

    @classmethod
    def load(cls, db) -> "Settings":
        s = cls()
        for k in cls.KEYS:
            v = db.setting(f"naaccr_{k}")
            if v is not None:
                setattr(s, k, v)
        return s

    def save(self, db) -> None:
        for k in self.KEYS:
            db.set_setting(f"naaccr_{k}", getattr(self, k))


class ExportError(Exception):
    pass


def _ts(iso: str | None, with_time: bool = True) -> str:
    if not iso:
        return ""
    d = re.sub(r"\D", "", iso)
    return d[:12] if with_time else d[:8]


def _template(protocol) -> tuple[str, str]:
    """(CAP template name, version) from the protocol source line, e.g. 'CAP ColoRectal 4.4.0.1 (…)'."""
    src = re.sub(r"\s*\(.*\)\s*$", "", protocol.source or "").strip()
    m = re.match(r"^(?:CAP\s+)?(.*?)\s+v?(\d+(?:\.\d+){1,3})$", src)
    if m:
        return m.group(1), m.group(2)
    return src or protocol.title, protocol.version or ""


def _rows(protocol, answers: dict, language: str, case_number: str = "") -> list[tuple[str, str, str]]:
    """(section, question, answer) of everything printed in the report, in the chosen language. A range case
    (v0.82): the Makroskopski opis of every number, its section named with the number."""
    numbers = gross.range_numbers(protocol, case_number)
    if language != "en":
        return [(r["section"] + (f" {r['number']}" if r.get("number") else ""), r["label"], r["value"])
                for r in protocol.render_items(answers, numbers=numbers)]
    out = []
    excluded = excluded_items(answers)
    own = gross.part_ids(protocol) if numbers else set()

    def en_row(sec, it, ans, suffix=""):
        en = replace(it, options=[replace(o, label=o.label_en or o.label) for o in it.options])
        value = format_value(en, ans)
        if value is not None:
            out.append((sec.title + suffix, it.label_en or it.label, value))

    def further():                                       # the boxes of numbers 2..N, after the first box
        gsec = next(x for x in protocol.sections if x.id == gross.SECTION_ID)
        for num, part in zip(numbers[1:], gross.parts(answers)):
            for pit in gsec.items:
                if pit.id in own and pit.id not in excluded and pit.type != HEADER and protocol.is_visible(pit, part):
                    en_row(gsec, pit, part, f" {num}")

    pending, in_gross = bool(own), False
    for sec, it in protocol.visible_items(answers):
        if pending and in_gross and (sec.id != gross.SECTION_ID or it.id in gross.ONCE_IDS[1:]):
            further()
            pending = False
        in_gross = sec.id == gross.SECTION_ID
        if it.type == HEADER or it.id in excluded:
            continue
        en_row(sec, it, answers, f" {numbers[0]}" if in_gross and it.id in own else "")
    if pending and in_gross:
        further()
    return out


OWN_TITLES = {"sr": (case_sections.IHC_TITLE, case_sections.SENDOUT_TITLE, case_sections.FROZEN_TITLE),
              "en": ("Immunohistochemistry", "Outside laboratory results", "Intraoperative consultation")}


def _own_rows(answers: dict, language: str) -> list[tuple[str, str, str]]:
    """C37 (v0.155.0): what the case keeps beside the template and the report prints – immunohistochemistry (one
    row per antibody with a finished result), the results of outside laboratories and the ex tempore finding – as
    (section, question, answer), like export.to_hl7 and to_json carry them. The results stay in the words of the
    report (Serbian) also when the template questions go in English."""
    ihc_t, send_t, frozen_t = OWN_TITLES.get(language, OWN_TITLES["sr"])
    out = []
    value = case_sections.ihc_value_of(answers)
    if IHC.is_v2(value):
        rows = IHC.rows_of(value)
        for r in rows:
            if r["result"] and IHC.complete(r):
                out.append((ihc_t, r["antibody"] + (f" ({r['block']})" if r.get("block") else ""),
                            IHC.phrase(r, rows)))
    else:
        for r in case_sections.v1_rows(answers):
            if r.get("result"):
                out.append((ihc_t, (r.get("antibody") or "") + (f" ({r['block']})" if r.get("block") else ""),
                            r["result"] + (f", {r['note']}" if r.get("note") else "")))
    text = case_sections.sendout_text(answers)
    if text:
        out.append((send_t, send_t, text))
    if case_sections.frozen_active(answers) and case_sections.frozen_text(answers):
        out.append((frozen_t, frozen_t, case_sections.frozen_text(answers)))
    return out


def _synoptic_obx(protocol, answers: dict, language: str, status: str, case_number: str = "",
                  own: bool = False) -> list[str]:
    """own=True for the case itself (not a biomarker addendum): also its immunohistochemistry, outside results and
    ex tempore finding (C37)."""
    name, version = _template(protocol)
    segs = [f"OBX|1|TX|60573-3^Report template source^LN||CAP Synoptic Segmented||||||{status}",
            f"OBX|2|TX|60572-5^Report template ID^LN||{_esc(name)}||||||{status}",
            f"OBX|3|TX|60574-1^Report template version ID^LN||{_esc(version)}||||||{status}"]
    n, sec_no, current = 3, 0, None
    rows = _rows(protocol, answers, language, case_number) + (_own_rows(answers, language) if own else [])
    for section, question, answer in rows:
        if section != current:
            current, sec_no = section, sec_no + 1
            n += 1
            segs.append(f"OBX|{n}|TX|^Header|{sec_no}|{_esc(section)}||||||{status}")
        n += 1
        segs.append(f"OBX|{n}|TX|^{_esc(question)}|{sec_no}|{_esc(answer)}||||||{status}")
    return segs


def build_message(db, case_id: int, protocols: dict, settings: Settings | None = None,
                  control_id: str | None = None) -> str:
    """One NAACCR Vol V message for a finalized case (signed report + signed addenda)."""
    s = settings or Settings.load(db)
    c = db.get(case_id)
    if c is None:
        raise ExportError("Slučaj ne postoji.")
    if c["status"] != "final":
        raise ExportError(f"Slučaj {c['case_number']} nije finalizovan – registru se šalju samo potpisani izveštaji.")
    p = protocols.get(c["protocol_id"])
    if p is None:
        raise ExportError(f"Protokol {c['protocol_id']} nije dostupan.")
    status = "C" if (c.get("version") or 1) > 1 else "F"
    now = datetime.now().strftime("%Y%m%d%H%M%S")
    ctrl = control_id or f"{re.sub(r'[^0-9A-Za-z]', '', c['case_number'] or str(case_id))}-{now}"
    fac = _esc(s.facility_name)
    fac_id = _esc(s.facility_id)
    case_no = _esc(c["case_number"] or str(case_id))
    filler = f"{case_no}^{fac}^{fac_id}^L" if fac_id else f"{case_no}^{fac}"
    signer = db.users.get(c.get("finalized_by") or "")
    interpreter = f"&{_esc(signer.display if signer else (c.get('pathologist') or ''))}"
    obs, done = _ts(c.get("created_at"), False), _ts(c.get("finalized_at"))
    lang = "en^English^ISO639" if s.language == "en" else "sr^Serbian^ISO639"
    msh = ["MSH", "^~\\&", "BRPIS^^L", f"{fac}^{fac_id}^L" if fac_id else fac, _esc(s.receiving_app),
           _esc(s.receiving_facility), now, "", "ORU^R01^ORU_R01", _esc(ctrl), s.processing or "T", "2.5.1",
           "", "", "", "", "SRB", "UNICODE UTF-8", lang, "", PROFILE]
    pid_auth = f"{fac}&{fac_id}&L" if fac_id else fac
    segs = ["|".join(msh),
            f"PID|1||{_esc(c.get('patient_id') or '')}^^^{pid_auth}^MR||^^^^^^U",
            "ORC|RE" + "|" * 20 + fac]

    def obr(n: int, code: str, name: str, parent: str = "") -> str:
        f = [""] * 33
        f[0], f[1], f[3], f[4], f[7], f[22], f[25], f[32] = "OBR", str(n), filler, f"{code}^{name}^LN", obs, done, \
            status, interpreter
        if parent:
            f[29] = parent                         # OBR-29 parent: links addenda to the case
        return "|".join(f).rstrip("|")

    addenda = db.addenda(case_id)
    k = 1
    if addenda:
        segs.append(obr(k, "60567-5", "Comprehensive pathology report panel"))
        k += 1
    segs.append(obr(k, "60568-3", "Synoptic report"))
    segs += _synoptic_obx(p, c["answers"], s.language, status, c["case_number"] or "", own=True)
    for a in addenda:
        k += 1
        if a.get("kind") == "biomarker" and a.get("answers") and a.get("protocol_id") in protocols:
            segs.append(obr(k, "60569-1", "Report addendum.synoptic"))
            segs += _synoptic_obx(protocols[a["protocol_id"]], a["answers"], s.language, "F")
        else:
            segs.append(obr(k, "35265-8", "Pathology report addendum"))
            text = f"{a['text']}\n{a['signature']}"
            segs.append(f"OBX|1|TX|35265-8^Path report.addendum^LN|{a['n']}|{_esc(text)}||||||F|||{_ts(a.get('created_at'))}")
    return "\r".join(segs) + "\r"


def build_batch(db, case_ids: list[int], protocols: dict, settings: Settings | None = None) -> tuple[str, list[int], list[str]]:
    """BHS … BTS batch of messages for the finalized cases; returns (batch, exported case ids, skipped messages)."""
    s = settings or Settings.load(db)
    now = datetime.now().strftime("%Y%m%d%H%M%S")
    msgs, done, skipped = [], [], []
    for i, cid in enumerate(case_ids, 1):
        try:
            msgs.append(build_message(db, cid, protocols, s, control_id=f"{now}-{i:04d}"))
            done.append(cid)
        except ExportError as e:
            skipped.append(str(e))
    fac = _esc(s.facility_name)
    bhs = "|".join(["BHS", "^~\\&", "BRPIS^^L", fac, _esc(s.receiving_app), _esc(s.receiving_facility), now,
                    "", "", "", f"B{now}"])
    batch = bhs + "\r" + "".join(msgs) + f"BTS|{len(msgs)}\r"
    return batch, done, skipped


def record_export(db, case_ids: list[int], user, target: str) -> None:
    """Every export goes into the case history (audit), so it is visible what was sent and when."""
    with db.conn:
        _mark(db, case_ids, user, target)


def _mark(db, case_ids: list[int], user, target: str) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    db.conn.executemany("INSERT INTO audit (case_id, at, action, user, reason) VALUES (?,?,?,?,?)",
                        [(cid, now, "registry-export", user.username if user else None, target)
                         for cid in case_ids])


def write_export(db, path, text: str, case_ids: list[int], user) -> None:
    """RG1 (v0.155.0): the file and the marks „sent” together, or neither. The batch is written to a temporary
    file next to `path`; the cases are marked in a transaction, and the file is put in place inside it – a file
    that cannot be written or put in place leaves no case marked (the next export sends them again), and marks
    that cannot be written leave no file behind that the registry could receive twice."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.stem[:40]}-", suffix=".tmp", dir=str(path.parent) or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        with db.conn:
            _mark(db, case_ids, user, path.name)
            os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def finalized_cases(db, date_from: str, date_to: str, only_new: bool = True) -> list[int]:
    """Finalized cases signed between the two dates (YYYY-MM-DD, inclusive); with only_new, those not yet sent –
    or amended since the last export (a corrected report must be sent again, OBR-25 = C)."""
    rows = db.conn.execute(
        "SELECT c.id, c.finalized_at, (SELECT MAX(at) FROM audit a WHERE a.case_id=c.id AND a.action='registry-export')"
        " FROM cases c WHERE c.status='final' AND substr(c.finalized_at,1,10) BETWEEN ? AND ? ORDER BY c.finalized_at",
        (date_from, date_to)).fetchall()
    out = []
    for cid, fin, sent in rows:
        if only_new and sent and sent >= (fin or ""):
            last_add = db.conn.execute("SELECT MAX(created_at) FROM addenda WHERE case_id=?", (cid,)).fetchone()[0]
            if not last_add or last_add <= sent:
                continue
        out.append(cid)
    return out


def last_export(db, case_id: int) -> str | None:
    r = db.conn.execute("SELECT MAX(at) FROM audit WHERE case_id=? AND action='registry-export'", (case_id,)).fetchone()
    return r[0] if r else None
