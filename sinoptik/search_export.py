"""Search result table and its export to CSV / Excel (no Qt here).

Research exports replace the patient ID with a code (P0001, P0002 … in order of appearance, the same
patient keeps the same code within one export); the mapping is not saved anywhere.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

from . import xlsx_out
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
    """C40: a text starting with = + - @ gets an apostrophe, so Excel never runs it as a formula."""
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:      # BOM: Excel reads the diacritics
        w = csv.writer(fh, delimiter=";")
        w.writerow([xlsx_out.csv_value(h) for h in header])
        w.writerows([xlsx_out.csv_value(v) for v in r] for r in rows)


def to_xlsx(path: str | Path, header: list[str], rows: list[list[str]], title: str = "Pretraga",
            numeric=()) -> None:
    """Through the shared cell writer (xlsx_out): every text stays text – a patient ID or a protocol number keeps
    its leading zeros (C39), „=…” is never a formula (C40), control characters cannot break the file (C64).
    `numeric`: indexes (from 0) of the columns whose plain numbers become Excel numbers (xlsx_out.number)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    numeric = set(numeric)
    wb = Workbook()
    ws = wb.active
    ws.title = _sheet_title(title)
    xlsx_out.append(ws, header)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        xlsx_out.append(ws, [xlsx_out.number(v) if i in numeric else v for i, v in enumerate(r)])
    ws.freeze_panes = "A2"
    for i, h in enumerate(header, 1):
        width = max([len(str(h))] + [len(str(r[i - 1])) for r in rows[:200] if i - 1 < len(r)]) + 2
        ws.column_dimensions[get_column_letter(i)].width = min(width, 60)
    xlsx_out.save(wb, path)


def numeric_columns(db, variables: list[str]) -> list[int]:
    """Indexes of the table's columns (build_table) that hold a number variable."""
    return [len(BASE_COLUMNS) + i for i, v in enumerate(variables)
            if getattr(db.variables.get(v), "vtype", None) == "number"]


def _sheet_title(title: str) -> str:
    """A sheet name Excel accepts: at most 31 characters, none of : \\ / ? * [ ]."""
    t = re.sub(r"[:\\/?*\[\]]", "-", xlsx_out.text(title or "")).strip("'") or "List"
    return t[:31]
