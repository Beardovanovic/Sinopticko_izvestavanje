"""Search result table and its export to CSV / Excel (no Qt here).

Research exports replace the patient ID with a code (P0001, P0002 … in order of appearance, the same
patient keeps the same code within one export); the mapping is not saved anywhere.
"""
from __future__ import annotations

import csv
from pathlib import Path

from .frozen import both_numbers

BASE_COLUMNS = [("case_number", "Broj slučaja"), ("patient_id", "ID pacijenta"), ("protocol", "Protokol"),
                ("status", "Status"), ("date", "Datum"), ("signed_by", "Potpisao")]
STATUS = {"draft": "nacrt", "final": "finalizovan"}


def build_table(db, case_ids: list[int], variables: list[str], protocols: dict,
                pseudonymize: bool = False, kept: list | None = None) -> tuple[list[str], list[list[str]]]:
    """`kept` (SR2, v0.154.0): filled with the id of each row, in the order of the rows – a case deleted since the
    search has no row, so the ids given and the rows no longer pair up by position."""
    rows = db.case_rows(case_ids)
    if kept is not None:
        kept[:] = [r["id"] for r in rows]
    vals = db.values([r["id"] for r in rows], variables)
    labels = {}
    for v in variables:
        var = db.variables.get(v)
        labels[v] = (var.label + (f" ({var.unit})" if var.unit else "")) if var else v
    header = [h for _, h in BASE_COLUMNS] + [labels[v] for v in variables]
    names = {u.username: u.display for u in db.users.all()}
    codes: dict[str, str] = {}
    out = []
    for r in rows:
        pid = r["patient_id"] or ""
        if pseudonymize and pid:
            pid = codes.setdefault(pid, f"P{len(codes) + 1:04d}")
        p = protocols.get(r["protocol_id"])
        number = both_numbers(r["case_number"] or "", r.get("et_number") or "")    # v0.48: a linked case
        out.append([number, pid, p.title if p else r["protocol_id"], STATUS.get(r["status"], r["status"]),
                    _date(r["finalized_at"] or r["created_at"]), names.get(r["finalized_by"], r["finalized_by"] or "")]
                   + [vals.get(r["id"], {}).get(v, "") for v in variables])
    return header, out


def _date(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}." if iso and len(iso) >= 10 else ""


def to_csv(path: str | Path, header: list[str], rows: list[list[str]]) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:      # BOM: Excel reads the diacritics
        w = csv.writer(fh, delimiter=";")
        w.writerow(header)
        w.writerows(rows)


def to_xlsx(path: str | Path, header: list[str], rows: list[list[str]], title: str = "Pretraga") -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    ws.append(header)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append([_num(v) for v in r])
    ws.freeze_panes = "A2"
    for i, h in enumerate(header, 1):
        width = max([len(str(h))] + [len(str(r[i - 1])) for r in rows[:200]]) + 2
        ws.column_dimensions[get_column_letter(i)].width = min(width, 60)
    wb.save(path)


def _num(v: str):
    """Numbers stay numbers in Excel (decimal comma accepted); everything else as text."""
    try:
        if v and v.replace(",", ".").replace(".", "", 1).lstrip("-").isdigit():
            return float(v.replace(",", "."))
    except (AttributeError, ValueError):
        pass
    return v
