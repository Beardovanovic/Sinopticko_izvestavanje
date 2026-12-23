"""„Dnevnik specijalizanta” – the resident's logbook (Bojan's list, 10 Dec 2026; coordinator's design).

For one resident and a period:

- Counts of the cases the resident prepared (cases.prepared_by, the existing data: every save of a resident marks the
  case as prepared by them), by organ system (the protocol's category, as in the protocol picker) and by type, as far
  as the saved data tells it: histology by the protocol's kind (Resekcija, Biopsija, Biomarkeri, Obdukcija),
  Citologija, Ex tempore (cases.et_stage or the ex tempore box of the answers), and „Makroskopski opis”: cases where a
  save of the resident changed the Makroskopski opis (this column overlaps the others, it is not added to the total).
  A case counts in the period by the day it was signed; a case not signed yet by the day it was entered.
- „Izmene specijaliste”: for every case the resident prepared and a specialist signed, the resident's last saved
  version before the hand-over is compared with the signed version: the synoptic items changed out of the items
  answered, and whether the diagnosis / conclusion text changed, with a rough share of changed text.

Nothing new is stored. Every save already keeps the full answers in the audit log with the user who saved
(audit.snapshot, read only through audit_store, which reads both the plain rows and the compressed ones of v0.122.7),
so old cases count as well. The comparison rule: the last signing of the case (action 'finalize'); the resident's last
'save' before it; the first signing after that save (the specialist's sign-out of the resident's work, also when the
report was later reopened and signed again). The Makroskopski opis (written at the grossing bench) is not counted
among the items; it has its own column.

Who sees it: a resident only their own logbook; pathologists and the Administrator pick any resident (auth
„logbook”, „logbook_all”). No ranking or comparison between residents, nothing of this for specialists: the signer of
a case is shown nowhere. No patient names or admission numbers: cases are shown by their PH number only.
Print (the page for the specialisation booklet) only for levels that print; the resident may export their own Excel.

The audit log has no index of its own. The first time a logbook is read, idx_audit_case is made (on demand, never at
start-up; no schema bump). If the database is busy at that moment the logbook is read without it, only slower.
"""
from __future__ import annotations

import difflib
import json
import re
import statistics
from datetime import datetime
from html import escape

from . import audit_store, storage
from . import xlsx_out

TITLE = "Dnevnik specijalizanta"
ACTION = "Dnevnik specijalizanta…"
PRINT_TITLE = "Dnevnik specijalizanta – broj slučajeva po organu i vrsti"

GROSS_SECTION = "gross"                    # = gross.SECTION_ID
OTHER = "Ostalo"
# type columns, in display order; „gross” overlaps the others (it is not part of the total)
TYPES = (("resekcija", "Resekcija"), ("biopsija", "Biopsija"), ("biomarkeri", "Biomarkeri"),
         ("obdukcija", "Obdukcija"), ("citologija", "Citologija"), ("ex_tempore", "Ex tempore"))
GROSS_TYPE = ("gross", "Makroskopski opis")
TYPE_LABEL = dict(TYPES + (GROSS_TYPE,))
_KIND_TYPE = {"Resekcija": "resekcija", "Biopsija": "biopsija", "Biomarkeri": "biomarkeri",
              "Obdukcija": "obdukcija", "Citologija": "citologija"}
ANSWER_ACTIONS = ("save", "finalize", "gross_shared")     # audit rows whose snapshot is the answers JSON
CHUNK = 400                                               # case ids per audit query

# comparison states
CMP_DONE, CMP_UNSIGNED, CMP_NO_RECORD = "done", "unsigned", "no_record"
CMP_LABEL = {CMP_DONE: "", CMP_UNSIGNED: "nije potpisan", CMP_NO_RECORD: "nema sačuvane verzije specijalizanta"}

INDEX_SQL = "CREATE INDEX IF NOT EXISTS idx_audit_case ON audit(case_id, id)"


class LogbookError(Exception):
    """A logbook the user may not see."""


# ---------------------------------------------------------------- who
def may_view(user) -> bool:
    return user is None or user.can("logbook")


def may_pick(user) -> bool:
    """Pathologists and the Administrator: any resident's logbook."""
    return user is None or user.can("logbook_all")


def may_print(user) -> bool:
    return user is None or user.can("print")


def may_open(user, username: str) -> bool:
    if not may_view(user):
        return False
    return may_pick(user) or (user is not None and user.username.casefold() == (username or "").casefold())


def residents(conn, user=None) -> list[tuple[str, str]]:
    """[(username, display)] the user may pick: a resident only themselves; a pathologist and the Administrator
    every user with the level „Lekar na specijalizaciji” and everyone who prepared a case (a former resident keeps
    their logbook after becoming a specialist)."""
    if not may_view(user):
        return []
    if not may_pick(user):
        return [(user.username, user.display)]
    names = {r[0]: None for r in conn.execute(
        "SELECT DISTINCT prepared_by FROM cases WHERE prepared_by IS NOT NULL AND prepared_by <> ''")}
    shown = {}
    for r in conn.execute("SELECT username, full_name, title, role FROM users"):
        if r["role"] == "resident" or r["username"] in names:
            shown[r["username"]] = f"{r['title'] or ''} {r['full_name'] or ''}".strip() or r["username"]
    for n in names:
        shown.setdefault(n, n)
    return sorted(shown.items(), key=lambda kv: kv[1].casefold())


def display_name(conn, username: str) -> str:
    r = conn.execute("SELECT full_name, title FROM users WHERE username=?", (username,)).fetchone()
    if r is None:
        return username
    return f"{r['title'] or ''} {r['full_name'] or ''}".strip() or username


# ---------------------------------------------------------------- reading
def ensure_index(conn) -> bool:
    """idx_audit_case, made the first time a logbook is read. False when the database was busy (read without it)."""
    try:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_audit_case'").fetchone():
            return True
        with conn:
            conn.execute(INDEX_SQL)
        return True
    except storage.Errors:
        return False


def _cases(conn, username: str, date_from: str, date_to: str) -> list[dict]:
    rows = conn.execute(
        "SELECT id, case_number, protocol_id, status, finalized_at, created_at, et_stage,"
        " CASE WHEN instr(answers, '\"_ex_tempore\"') > 0 THEN answers END AS et_answers,"
        " CASE WHEN status='final' THEN substr(finalized_at, 1, 10) ELSE substr(created_at, 1, 10) END AS day"
        " FROM cases WHERE prepared_by=?"
        " AND (CASE WHEN status='final' THEN substr(finalized_at, 1, 10) ELSE substr(created_at, 1, 10) END)"
        " BETWEEN ? AND ? ORDER BY day, id", (username, date_from, date_to))
    out = []
    for r in rows:
        d = dict(r)
        d["ex_tempore"] = bool(d.pop("et_stage")) or _frozen(d.pop("et_answers"))
        out.append(d)
    return out


def _frozen(raw) -> bool:
    if not raw:
        return False
    from . import case_sections
    try:
        return case_sections.frozen_active(json.loads(raw))
    except (TypeError, ValueError):
        return False


def _audit(conn, case_ids: list[int]) -> dict[int, list[dict]]:
    """{case_id: [{id, at, action, user, answers (dict or None)}]} – only the rows that hold the answers, read through
    audit_store (plain old rows and compressed new ones alike)."""
    out: dict[int, list[dict]] = {}
    for cid, rows in audit_store.rows_of_cases(conn, case_ids, ANSWER_ACTIONS, CHUNK).items():
        for r in rows:
            answers = None
            if r["readable"] and r["snapshot"]:
                try:
                    a = json.loads(r["snapshot"])
                    answers = a if isinstance(a, dict) else None
                except (TypeError, ValueError):
                    answers = None
            out.setdefault(cid, []).append({"id": r["id"], "at": r["at"], "action": r["action"], "user": r["user"],
                                            "answers": answers})
    return out


# ---------------------------------------------------------------- the type and the Makroskopski opis
def case_type(protocol, ex_tempore: bool) -> str:
    if ex_tempore:
        return "ex_tempore"
    return _KIND_TYPE.get(getattr(protocol, "kind", None), "resekcija")


def category(protocol) -> str:
    return getattr(protocol, "category", None) or OTHER


def _gross_ids(protocol) -> set[str]:
    if protocol is None:
        return set()
    sec = next((s for s in protocol.sections if s.id == GROSS_SECTION), None)
    return {it.id for it in sec.items} if sec is not None else set()


def _gross_part(answers: dict | None, ids: set[str]) -> dict:
    from . import gross
    if not answers or not ids:
        return {}
    out = {}
    for k, v in answers.items():
        if (k in ids or k.split(":", 1)[0] in ids or k == gross.PARTS_KEY) and v not in (None, "", [], {}):
            out[k] = v
    return out


def wrote_gross(rows: list[dict], username: str, protocol) -> bool:
    """Whether a save of the resident changed the Makroskopski opis (against the version saved before it)."""
    ids = _gross_ids(protocol)
    before: dict = {}
    for r in rows:
        if r["answers"] is None:
            continue
        now = _gross_part(r["answers"], ids)
        if r["action"] == "save" and r["user"] == username and now and now != before:
            return True
        before = now
    return False


# ---------------------------------------------------------------- the comparison
def pair(rows: list[dict], username: str) -> tuple[dict | None, dict | None]:
    """(the resident's last saved version before the hand-over, the specialist's signed version) or (None, None)."""
    last_final = max((i for i, r in enumerate(rows) if r["action"] == "finalize"), default=None)
    if last_final is None:
        return None, None
    res = max((i for i, r in enumerate(rows[:last_final])
               if r["action"] == "save" and r["user"] == username and r["answers"] is not None), default=None)
    if res is None:
        return None, None
    signed = next((r for r in rows[res + 1:] if r["action"] == "finalize" and r["answers"] is not None), None)
    return (rows[res], signed) if signed is not None else (None, None)


def _norm(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _items(protocol, answers: dict) -> dict[tuple, dict]:
    if protocol is None:
        return {}
    try:
        rows = protocol.render_items(answers, include_excluded=True)
    except Exception:                        # noqa: BLE001 - an old version a changed template cannot render
        return {}
    out = {}
    for r in rows:
        if r["section_id"] == GROSS_SECTION:
            continue
        out[(r["section_id"], r["item_id"], r.get("number"))] = {"section": r["section"], "label": r["label"],
                                                                "value": _norm(r["value"])}
    return out


def text_share(before: str, after: str) -> int:
    """Rough share of changed text, 0-100 %."""
    if before == after:
        return 0
    if not before or not after:
        return 100
    return round(100 * (1 - difflib.SequenceMatcher(None, before, after, autojunk=False).ratio()))


def compare(protocol, resident: dict, signed: dict) -> dict:
    """Items answered (in either version), items changed, the item rows side by side and the diagnosis."""
    from . import amendments
    a, b = _items(protocol, resident), _items(protocol, signed)
    first = list(a) + [k for k in b if k not in a]
    order = {k: i for i, k in enumerate(b)}            # the signed version's order; the resident's extra items after
    keys = sorted(first, key=lambda k: (order.get(k, len(order)), first.index(k)))
    items = []
    for k in keys:
        x, y = a.get(k), b.get(k)
        before, after = (x or {}).get("value", ""), (y or {}).get("value", "")
        items.append({"section": (y or x)["section"], "label": (y or x)["label"], "before": before, "after": after,
                      "changed": before != after})
    dx_a = "\n".join(_norm(s) for s in amendments.diagnosis_lines(protocol, resident))
    dx_b = "\n".join(_norm(s) for s in amendments.diagnosis_lines(protocol, signed))
    return {"answered": len(items), "changed": sum(1 for i in items if i["changed"]), "items": items,
            "dx_before": dx_a, "dx_after": dx_b, "dx_changed": dx_a != dx_b, "dx_share": text_share(dx_a, dx_b)}


# ---------------------------------------------------------------- the logbook
def build(conn, protocols: dict, username: str, date_from: str, date_to: str, user=None) -> dict:
    """The logbook of one resident for a period ('YYYY-MM-DD', inclusive):
    {"username", "name", "from", "to", "cases": [...], "counts", "summary"}. Each case: id, case_number, day,
    status, organ (category), type, gross (bool), cmp (CMP_*), and for a compared case "diff" (compare())."""
    if user is not None and not may_open(user, username):
        raise LogbookError("Dnevnik drugog specijalizanta vide samo patolog i administrator.")
    ensure_index(conn)
    cases = _cases(conn, username, date_from, date_to)
    audit = _audit(conn, [c["id"] for c in cases])
    out = []
    for c in cases:
        p = protocols.get(c["protocol_id"])
        rows = audit.get(c["id"], [])
        rec = {"id": c["id"], "case_number": c["case_number"] or "", "day": c["day"] or "", "status": c["status"],
               "organ": category(p), "type": case_type(p, c["ex_tempore"]), "gross": wrote_gross(rows, username, p),
               "protocol": getattr(p, "title", c["protocol_id"]) or c["protocol_id"], "cmp": CMP_UNSIGNED}
        if c["status"] == "final":
            res, signed = pair(rows, username)
            if res is None:
                rec["cmp"] = CMP_NO_RECORD
            else:
                rec["cmp"] = CMP_DONE
                rec["diff"] = compare(p, res["answers"], signed["answers"])
                rec["handed_at"] = res["at"]
        out.append(rec)
    return {"username": username, "name": display_name(conn, username), "from": date_from, "to": date_to,
            "cases": out, "counts": counts(out), "summary": summary(out)}


def categories_in_order(names) -> list[str]:
    from .engine import CATEGORY_ORDER
    names = set(names)
    return [c for c in CATEGORY_ORDER if c in names] + sorted(n for n in names if n not in CATEGORY_ORDER)


def counts(cases: list[dict]) -> dict:
    """{"rows": [(organ, {type: n, "gross": n, "total": n})], "total": {...}} – only organs with a case."""
    def empty():
        return {**{k: 0 for k, _ in TYPES}, GROSS_TYPE[0]: 0, "total": 0}
    per: dict[str, dict] = {}
    total = empty()
    for c in cases:
        row = per.setdefault(c["organ"], empty())
        for d in (row, total):
            d[c["type"]] = d.get(c["type"], 0) + 1
            d["total"] += 1
            if c["gross"]:
                d[GROSS_TYPE[0]] += 1
    return {"rows": [(o, per[o]) for o in categories_in_order(per)], "total": total}


def cases_of(cases: list[dict], organ: str | None = None, kind: str | None = None) -> list[dict]:
    """The cases under one count (organ None: every organ; kind None or "total": every type; "gross")."""
    out = []
    for c in cases:
        if organ is not None and c["organ"] != organ:
            continue
        if kind == GROSS_TYPE[0]:
            if not c["gross"]:
                continue
        elif kind not in (None, "total") and c["type"] != kind:
            continue
        out.append(c)
    return out


def summary(cases: list[dict]) -> dict:
    """Cases, compared cases, median items changed per compared case, share of compared cases signed without
    changes (no item and no diagnosis text changed), cases not signed yet and signed ones without a resident's
    version in the log."""
    done = [c for c in cases if c["cmp"] == CMP_DONE]
    changed = [c["diff"]["changed"] for c in done]
    same = sum(1 for c in done if not c["diff"]["changed"] and not c["diff"]["dx_changed"])
    return {"cases": len(cases), "compared": len(done),
            "median_changed": statistics.median(changed) if changed else None,
            "unchanged": same, "unchanged_pct": round(100 * same / len(done)) if done else None,
            "dx_changed": sum(1 for c in done if c["diff"]["dx_changed"]),
            "unsigned": sum(1 for c in cases if c["cmp"] == CMP_UNSIGNED),
            "no_record": sum(1 for c in cases if c["cmp"] == CMP_NO_RECORD)}


# ---------------------------------------------------------------- text for the windows, Excel and print
def fmt_date(iso: str | None) -> str:
    s = str(iso or "")[:10]
    try:
        return datetime.strptime(s, "%Y-%m-%d").strftime("%d.%m.%Y.")
    except ValueError:
        return s


def fmt_median(v) -> str:
    if v is None:
        return "—"
    return (f"{v:.1f}".rstrip("0").rstrip(".")).replace(".", ",")


def summary_lines(s: dict) -> list[str]:
    out = [f"Slučajeva: {s['cases']}"]
    if s["compared"]:
        out.append(f"Upoređeno sa potpisanim izveštajem: {s['compared']} · izmenjenih stavki po slučaju (medijana): "
                   f"{fmt_median(s['median_changed'])} · potpisano bez izmena: {s['unchanged']} "
                   f"({s['unchanged_pct']} %) · izmenjena dijagnoza: {s['dx_changed']}")
    else:
        out.append("Nema potpisanih slučajeva za poređenje.")
    rest = []
    if s["unsigned"]:
        rest.append(f"nije potpisano: {s['unsigned']}")
    if s["no_record"]:
        rest.append(f"bez sačuvane verzije specijalizanta: {s['no_record']}")
    if rest:
        out.append("Bez poređenja – " + ", ".join(rest))
    return out


def change_text(c: dict) -> str:
    """One line for the case list: „3 / 24 stavke · dijagnoza izmenjena (~40 %)”, or why there is none."""
    if c["cmp"] != CMP_DONE:
        return CMP_LABEL[c["cmp"]]
    d = c["diff"]
    t = f"{d['changed']} / {d['answered']}"
    if d["dx_changed"]:
        t += f" · dijagnoza izmenjena (~{d['dx_share']} %)"
    elif not d["changed"]:
        t += " · bez izmena"
    return t


COUNT_HEADER = ["Organski sistem"] + [label for _k, label in TYPES] + ["Ukupno", GROSS_TYPE[1]]
CASE_HEADER = ["Datum", "Broj slučaja", "Organski sistem", "Vrsta", "Šablon", "Makroskopski opis",
               "Izmenjeno stavki", "Odgovoreno stavki", "Dijagnoza izmenjena", "Udeo izmene dijagnoze (%)",
               "Napomena"]
ITEM_HEADER = ["Broj slučaja", "Deo", "Stavka", "Verzija specijalizanta", "Potpisana verzija"]


def count_rows(cnt: dict) -> list[list]:
    keys = [k for k, _ in TYPES] + ["total", GROSS_TYPE[0]]
    out = [[organ] + [row.get(k, 0) for k in keys] for organ, row in cnt["rows"]]
    out.append(["Ukupno"] + [cnt["total"].get(k, 0) for k in keys])
    return out


def case_rows(cases: list[dict]) -> list[list]:
    out = []
    for c in cases:
        d = c.get("diff")
        out.append([fmt_date(c["day"]), c["case_number"], c["organ"], TYPE_LABEL.get(c["type"], c["type"]),
                    c["protocol"], "da" if c["gross"] else "",
                    d["changed"] if d else "", d["answered"] if d else "",
                    ("da" if d["dx_changed"] else "ne") if d else "", d["dx_share"] if d else "",
                    CMP_LABEL[c["cmp"]]])
    return out


def item_rows(cases: list[dict], only_changed: bool = True) -> list[list]:
    out = []
    for c in cases:
        d = c.get("diff")
        if not d:
            continue
        for i in d["items"]:
            if i["changed"] or not only_changed:
                out.append([c["case_number"], i["section"], i["label"], i["before"], i["after"]])
        if d["dx_changed"]:
            out.append([c["case_number"], "Dijagnoza", "Dijagnoza / zaključak", d["dx_before"], d["dx_after"]])
    return out


def to_xlsx(path, book: dict) -> None:
    """Sheets: Sažetak, Po organu i vrsti, Slučajevi, Izmene (only the changed items)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    wb = Workbook()

    def sheet(ws, header, rows):
        xlsx_out.append(ws, header)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows:
            xlsx_out.append(ws, r)
        ws.freeze_panes = "A2"
        for i, h in enumerate(header, 1):
            width = max([len(str(h))] + [len(str(r[i - 1])) for r in rows[:200]]) + 2
            ws.column_dimensions[get_column_letter(i)].width = min(width, 60)

    ws = wb.active
    ws.title = "Sažetak"
    s = book["summary"]
    for k, v in (("Specijalizant", book["name"]), ("Period", f"{fmt_date(book['from'])} – {fmt_date(book['to'])}"),
                 ("Slučajeva", s["cases"]), ("Upoređeno sa potpisanim izveštajem", s["compared"]),
                 ("Izmenjenih stavki po slučaju (medijana)",
                  s["median_changed"] if s["median_changed"] is not None else ""),
                 ("Potpisano bez izmena", s["unchanged"]),
                 ("Potpisano bez izmena (%)", s["unchanged_pct"] if s["unchanged_pct"] is not None else ""),
                 ("Izmenjena dijagnoza", s["dx_changed"]), ("Nije potpisano", s["unsigned"]),
                 ("Bez sačuvane verzije specijalizanta", s["no_record"]),
                 ("Izvezeno", datetime.now().strftime("%d.%m.%Y. %H:%M"))):
        xlsx_out.append(ws, [k, v])
    ws.column_dimensions["A"].width = 42
    ws.column_dimensions["B"].width = 30
    sheet(wb.create_sheet("Po organu i vrsti"), COUNT_HEADER, count_rows(book["counts"]))
    sheet(wb.create_sheet("Slučajevi"), CASE_HEADER, case_rows(book["cases"]))
    sheet(wb.create_sheet("Izmene"), ITEM_HEADER, item_rows(book["cases"]))
    xlsx_out.save(wb, path)


def print_html(book: dict, printed_by: str = "") -> str:
    """The page for the specialisation booklet: resident, period, counts by organ and type, the mentor's line.
    No colours, no patient data, no names of the specialists who signed."""
    h = (f"<h2>{escape(PRINT_TITLE)}</h2>"
         f"<p>Specijalizant: <b>{escape(book['name'])}</b><br>"
         f"Period: <b>{escape(fmt_date(book['from']))} – {escape(fmt_date(book['to']))}</b><br>"
         f"Ukupno slučajeva: <b>{book['counts']['total']['total']}</b></p>")
    head = COUNT_HEADER
    rows = count_rows(book["counts"])
    t = ["<table border='1' cellspacing='0' cellpadding='3' style='font-size:9pt'><thead><tr>"
         + "".join(f"<th nowrap>{escape(c)}</th>" for c in head) + "</tr></thead><tbody>"]
    for i, r in enumerate(rows):
        last = i == len(rows) - 1                       # the total row in bold
        cell = (lambda v: f"<b>{escape(str(v))}</b>") if last else (lambda v: escape(str(v)))
        t.append("<tr>" + "".join(f"<td nowrap>{cell(v)}</td>" if j == 0 else f"<td align='center'>{cell(v)}</td>"
                                  for j, v in enumerate(r)) + "</tr>")
    t.append("</tbody></table>")
    note = (f"<p><small>Kolona „{escape(GROSS_TYPE[1])}” broji slučajeve u kojima je specijalizant pisao makroskopski "
            "opis; ti slučajevi su već u ukupnom broju. Slučaj se računa po datumu potpisivanja (nepotpisan po "
            "datumu unosa).</small></p>")
    sign = ("<br><br><table width='100%' cellspacing='0' cellpadding='4'><tr>"
            "<td width='50%'>Mentor: ________________________</td>"
            "<td width='50%'>Potpis mentora: ____________________</td></tr>"
            "<tr><td>Datum: ________________</td><td></td></tr></table>")
    foot = (f"<p><small>Odštampano: {escape(datetime.now().strftime('%d.%m.%Y. %H:%M'))}"
            + (f" · {escape(printed_by)}" if printed_by else "") + " · BRPIS</small></p>")
    if not book["cases"]:
        t = ["<p>U ovom periodu nema slučajeva koje je specijalizant pripremio.</p>"]
    return "<html><body>" + h + "".join(t) + note + sign + foot + "</body></html>"


def export_name(book: dict, ext: str) -> str:
    safe = re.sub(r"[^\w-]+", "_", book.get("name") or book.get("username") or "specijalizant",
                  flags=re.UNICODE).strip("_")
    return f"Dnevnik_specijalizanta_{safe}_{book['from']}_{book['to']}.{ext}"
