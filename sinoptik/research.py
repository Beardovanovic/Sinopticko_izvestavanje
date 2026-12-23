"""Izvoz za istraživanje – anonymous structured data of signed cases to Excel (Bojan's list, 10 Dec 2026).

What is exported: the SIGNED cases of a protocol group (organ system) or of one protocol, signed in a period,
optionally only those with a result for one IHC marker (the markers of „Stope pozitivnosti”, positivity.py) and
only those with one value of one choice item of the protocol. One sheet per protocol, one row per case:

    Šifra studije · Godina potpisivanja · Verzija protokola · every answered item of the protocol (label as the
    header, the saved answer as the value, a multi-select joined with „; ”) · the items of signed biomarker addenda
    („<template>: <item>”) · pTNM · one column per IHC antibody of the exported cases

and a sheet „Opis”: the filters, the export date, the rows of each sheet and the protocol versions.

Anonymity: no patient name (never stored), no PH number, no hospital patient ID. Each row gets a random study code
made new for every export (rows sorted by it, so the order tells nothing). Dates are the year only. Free text (text
items, the text typed beside an option, the report text, ex tempore and send-out texts, addenda, IHC notes) is
LEFT OUT unless „Uključi slobodan tekst” is ticked – and even then the case's own PH number and patient ID are
blanked out of it.

Key file „šifra – PH broj”: only the Administrator, off by default, a separate file.

Who: the Administrator always; a pathologist only when the Administrator named him (settings key GRANT_KEY,
usernames one per line, as eqa_managers). A granted pathologist exports all signed cases of the department (the data
is anonymous). Every export is logged: a row in research_exports (who, when, filters, rows, free text, key) and a
„research-export” row in the history (audit) of every exported case.

No Qt in this module.
"""
from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from . import calculators, engine
from . import ihc as IHC
from . import xlsx_out

SCHEMA = """
CREATE TABLE IF NOT EXISTS research_exports (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         TEXT NOT NULL,
    by_user    TEXT,
    filters    TEXT NOT NULL,              -- JSON of Filters (as chosen)
    sheets     TEXT,                       -- JSON {protocol id: rows}
    rows       INTEGER NOT NULL,
    free_text  INTEGER NOT NULL DEFAULT 0,
    key_saved  INTEGER NOT NULL DEFAULT 0,
    file       TEXT                        -- the file name only
);
"""
GRANT_KEY = "research_export_users"       # settings: usernames (one per line) of pathologists who may export
PERMISSION = "research_export"            # auth.PERMISSIONS: admin, pathologist (the pathologist only when named)
AUDIT_ACTION = "research-export"
TITLE = "Izvoz za istraživanje"
CODE_HEAD = "Šifra studije"
YEAR_HEAD = "Godina potpisivanja"
VERSION_HEAD = "Verzija protokola"
TNM_HEAD = "pTNM"
IHC_PREFIX = "IHC: "
REMOVED = "[uklonjeno]"
FREE_TEXT_WARNING = ("Slobodan tekst (tekst izveštaja, komentari, makroskopski opis, napomene) može sadržati podatke "
                     "po kojima se pacijent može prepoznati (ime lekara, ustanovu, datume, opis slučaja). Broj "
                     "protokola i ID pacijenta se uklanjaju iz teksta, ali ostalo se ne proverava.\n\n"
                     "Uključiti slobodan tekst u izvoz?")
MAX_CELL = 32000                          # Excel keeps at most 32 767 characters in a cell
_CODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class ResearchError(Exception):
    pass


# PO1 (v0.156.0): the signed cases by signing time, with the protocol – the count of a period reads only this index
FINAL_INDEX = ("CREATE INDEX IF NOT EXISTS idx_cases_final_at ON cases(finalized_at, protocol_id)"
               " WHERE status = 'final'")


def create(conn) -> None:
    conn.executescript(SCHEMA)
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cases'").fetchone():
        conn.execute(FINAL_INDEX)
        conn.commit()


# ---------------------------------------------------------------- who
def _setting(conn, key: str) -> str | None:
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else None


def granted(conn) -> list[str]:
    """Usernames of the pathologists the Administrator allowed to export."""
    try:
        return [u.strip() for u in (_setting(conn, GRANT_KEY) or "").splitlines() if u.strip()]
    except Exception:                      # noqa: BLE001 - an old database without settings: nobody
        return []


def is_admin(user) -> bool:
    return user is None or getattr(user, "role", None) == "admin"


def may_export(conn, user) -> bool:
    """The Administrator always; a pathologist only when named (GRANT_KEY). No users (tests): allowed."""
    if is_admin(user):
        return True
    if not user.can(PERMISSION):
        return False
    return user.username.casefold() in {u.casefold() for u in granted(conn)}


def may_save_key(user) -> bool:
    return is_admin(user)


def set_granted(conn, user, usernames) -> None:
    """The Administrator names the pathologists who may export."""
    if not is_admin(user):
        raise ResearchError("Pravo izvoza za istraživanje daje samo administrator.")
    names = sorted({str(u).strip() for u in usernames if str(u).strip()}, key=str.casefold)
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (GRANT_KEY, "\n".join(names)))


# ---------------------------------------------------------------- what is chosen
@dataclass
class Filters:
    start: date
    end: date                               # inclusive, by the signing day
    group: str | None = None                # protocol category (organ system), or
    protocol: str | None = None             # one protocol id (wins over group)
    marker: str | None = None               # positivity marker key: only cases with a result for it
    item: str | None = None                 # one choice item of the protocol (only with protocol) …
    option: str | None = None               # … and its value
    free_text: bool = False
    save_key: bool = False

    def as_json(self) -> str:
        return json.dumps({"start": self.start.isoformat(), "end": self.end.isoformat(), "group": self.group,
                           "protocol": self.protocol, "marker": self.marker, "item": self.item,
                           "option": self.option, "free_text": self.free_text, "save_key": self.save_key},
                          ensure_ascii=False)


def groups(protocols: dict) -> list[str]:
    """The protocol categories in the picker's order (engine.CATEGORY_ORDER first)."""
    cats = {getattr(p, "category", None) or "Ostalo" for p in protocols.values()}
    order = [c for c in engine.CATEGORY_ORDER if c in cats]
    return order + sorted(cats - set(order))


def signed_protocols(conn) -> dict[str, int]:
    """{protocol id: signed cases} – what the window offers."""
    return {r[0]: r[1] for r in conn.execute(
        "SELECT protocol_id, COUNT(*) FROM cases WHERE status='final' GROUP BY protocol_id")}


def choice_items(protocol) -> list:
    """The items of a protocol a value can be chosen of (choice and multi-select)."""
    return [it for it in protocol.items() if it.type in (engine.CHOICE, engine.MULTI) and it.options]


def marker_choices() -> list[tuple[str, str]]:
    from . import positivity
    return [(m.key, f"{m.label} ({m.group})") for m in positivity.SHOWN]


def _answers(raw) -> dict:
    try:
        a = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return a if isinstance(a, dict) else {}


def _wanted_protocols(protocols: dict, f: Filters) -> set[str] | None:
    if f.protocol:
        return {f.protocol}
    if f.group:
        return {pid for pid, p in protocols.items() if (getattr(p, "category", None) or "Ostalo") == f.group}
    return None


def _period(f: Filters) -> tuple[str, str]:
    """[from, to) of finalized_at for the signing days of the filters (the same cases as substr(…, 1, 10) BETWEEN
    start AND end, but along idx_cases_final_at)."""
    if f.end < f.start:
        f.start, f.end = f.end, f.start
    return f.start.isoformat(), (f.end + timedelta(days=1)).isoformat()


_IN_PERIOD = " FROM cases WHERE status='final' AND finalized_at >= ? AND finalized_at < ?"


def _with_marker(conn, f: Filters, ids) -> set[int]:
    from . import positivity
    return set(positivity.results(conn, case_ids=ids).get(f.marker, {}))


def select(conn, protocols: dict, f: Filters) -> list[dict]:
    """The signed cases the filters choose (dicts with id, case_number, patient_id, protocol_id, protocol_version,
    answers (dict), report_text, finalized_at), in signing order."""
    wanted = _wanted_protocols(protocols, f)
    rows = conn.execute(
        "SELECT id, case_number, patient_id, protocol_id, protocol_version, answers, report_text, finalized_at"
        + _IN_PERIOD + " ORDER BY finalized_at, id", _period(f)).fetchall()
    rows = [r for r in rows if r[3] in protocols and (wanted is None or r[3] in wanted)]
    with_marker = _with_marker(conn, f, [r[0] for r in rows]) if f.marker else None
    out = []
    for r in rows:
        if with_marker is not None and r[0] not in with_marker:
            continue
        a = _answers(r[5])
        if f.protocol and f.item and f.option:
            v = a.get(f.item)
            if not (v == f.option or (isinstance(v, list) and f.option in v)):
                continue
        out.append({"id": r[0], "case_number": r[1] or "", "patient_id": r[2] or "", "protocol_id": r[3],
                    "protocol_version": r[4] or "", "answers": a, "report_text": r[6] or "", "finalized_at": r[7]})
    return out


def count(conn, protocols: dict, f: Filters) -> int:
    """len(select(…)) without reading answers and report texts: PO1 – a count along the index of signed cases by
    time; the answers are read only for an item filter, the positivity results only of the cases of the period."""
    wanted = _wanted_protocols(protocols, f)

    def chosen(pid) -> bool:
        return pid in protocols and (wanted is None or pid in wanted)
    if not f.marker and not (f.protocol and f.item and f.option):
        return sum(n for pid, n in conn.execute("SELECT protocol_id, COUNT(*)" + _IN_PERIOD + " GROUP BY protocol_id",
                                                _period(f)) if chosen(pid))
    item = bool(f.protocol and f.item and f.option)
    rows = [r for r in conn.execute("SELECT id, protocol_id" + (", answers" if item else "") + _IN_PERIOD, _period(f))
            if chosen(r[1])]
    if f.marker:
        with_marker = _with_marker(conn, f, [r[0] for r in rows])
        rows = [r for r in rows if r[0] in with_marker]
    if item:
        def has(raw) -> bool:
            v = _answers(raw).get(f.item)
            return v == f.option or (isinstance(v, list) and f.option in v)
        rows = [r for r in rows if has(r[2])]
    return len(rows)


# ---------------------------------------------------------------- values
def _scrubber(case: dict, extra=()):
    """A function that blanks the case's own PH number(s) and patient ID out of a text."""
    words = set()
    for w in (case.get("case_number"), case.get("patient_id"), *extra):
        w = str(w or "").strip()
        if len(w) >= 2:
            words.add(w)
            if "/" in w:
                words.add(w.replace("/", "-"))
    if not words:
        return lambda t: t
    rx = re.compile("|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)), re.I)
    return lambda t: rx.sub(REMOVED, t)


def _number(v):
    try:
        f = float(str(v).replace(",", ".").strip())
    except (TypeError, ValueError):
        return None
    return int(f) if f.is_integer() and abs(f) < 1e15 else f


def _option_text(it, opt, answers: dict, free_text: bool) -> str:
    extra = answers.get(f"{it.id}:{opt.id}")
    if opt.input and extra not in (None, ""):
        if opt.input in ("number", "integer"):
            val = engine.fmt_number(extra)
        elif free_text:
            val = str(extra).strip()
        else:
            return opt.label                       # „Drugo (navesti)” without what was typed
        if opt.unit:
            val = f"{val} {opt.unit}"
        return val if opt.render == "value" else f"{opt.label}: {val}"
    return opt.label


def item_value(it, answers: dict, free_text: bool = False):
    """The saved answer of one item as it goes into a cell; None when unanswered (or free text left out)."""
    val = answers.get(it.id)
    if it.type == engine.CHOICE:
        opt = it.option(val) if isinstance(val, str) and val else None
        return _option_text(it, opt, answers, free_text) if opt else None
    if it.type == engine.MULTI:
        if not isinstance(val, list) or not val:
            return None
        parts = [_option_text(it, o, answers, free_text) for o in it.options if o.id in val]
        return "; ".join(parts) if parts else None
    if it.type == engine.NUMBER:
        if val in (None, ""):
            return None
        n = _number(val)
        return n if n is not None else str(val)
    if it.type == engine.TEXT:
        if not free_text or val in (None, "") or not str(val).strip():
            return None
        return str(val).strip()
    return None


def _visible(protocol, answers: dict) -> set[str]:
    out = set()
    try:
        for _sec, it in protocol.visible_items(answers):
            out.add(it.id)
    except Exception:                          # noqa: BLE001 - an answer an old template cannot read: all items
        out = {it.id for it in protocol.items()}
    return out


def _header(it) -> str:
    label = (it.label or it.id).strip()
    if it.type == engine.NUMBER and it.unit and f"({it.unit})" not in label:
        label = f"{label} ({it.unit})"
    return label


def _columns(protocol, free_text: bool, prefix: str = "") -> list[tuple[str, object]]:
    """[(header, item)] of a protocol in its order; a label used twice gets its section's title."""
    cols = []
    for sec in protocol.sections:
        for it in sec.items:
            if it.type == engine.HEADER or (it.type == engine.TEXT and not free_text):
                continue
            cols.append((sec.title, it))
    seen: dict[str, int] = {}
    for _t, it in cols:
        seen[_header(it)] = seen.get(_header(it), 0) + 1
    return [(prefix + (f"{t} – {_header(it)}" if seen[_header(it)] > 1 else _header(it)), it) for t, it in cols]


def _ihc_text(row: dict, free_text: bool, scrub) -> str:
    g = IHC.group_of(row.get("result"))
    pct = f"{row['percent']}%" if row.get("percent") else ""
    inten = IHC.intensity_word(row.get("intensity"))
    details = [pct, inten] if g == "partial" else [inten, pct]
    details += [IHC.her2_score_word(row.get("her2_score"))]
    if free_text and row.get("note"):
        details.append(scrub(row["note"]))
    details = [d for d in details if d]
    word = IHC.result_word(row["result"]) if row.get("result") else ""
    return (word + (f" ({', '.join(details)})" if details else "")).strip()


def _ihc_of(answers_list, free_text: bool, scrub) -> dict[str, tuple[str, str]]:
    """{antibody casefold: (name, value)} of the result rows of the report and its addenda."""
    by: dict[str, list[dict]] = {}
    names: dict[str, str] = {}
    for a in answers_list:
        for r in IHC.rows_of((a or {}).get("_ihc")):
            if not r.get("result") and not r.get("her2_score"):
                continue
            k = r["antibody"].strip().casefold()
            by.setdefault(k, []).append(r)
            names.setdefault(k, r["antibody"].strip())
    out = {}
    for k, rows in by.items():
        texts = [_ihc_text(r, free_text, scrub) for r in rows]
        if len(rows) > 1:
            texts = [f"[{r['block']}] {t}" if r.get("block") else t for r, t in zip(rows, texts)]
        uniq = list(dict.fromkeys(t for t in texts if t))
        out[k] = (names[k], "; ".join(uniq))
    return out


def _addenda(conn, case_ids: list[int]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for i in range(0, len(case_ids), 500):
        part = case_ids[i:i + 500]
        for r in conn.execute("SELECT case_id, protocol_id, answers, text, kind FROM addenda WHERE case_id IN ("
                              + ",".join("?" * len(part)) + ") ORDER BY case_id, n", part):
            out.setdefault(r[0], []).append({"protocol_id": r[1], "answers": _answers(r[2]), "text": r[3] or "",
                                             "kind": r[4]})
    return out


def _clip(v):
    if isinstance(v, str) and len(v) > MAX_CELL:
        return v[:MAX_CELL] + " …"
    return v


def _codes(n: int) -> list[str]:
    out: set[str] = set()
    while len(out) < n:
        out.add("S-" + "".join(secrets.choice(_CODE_CHARS) for _ in range(6)))
    return list(out)


# ---------------------------------------------------------------- the export
@dataclass
class Sheet:
    protocol_id: str
    title: str
    name: str
    header: list[str]
    rows: list[list]
    versions: dict[str, int] = field(default_factory=dict)


@dataclass
class Export:
    filters: Filters
    sheets: list[Sheet]
    key: list[tuple[str, str]]                       # (study code, PH number) – kept only for the key file
    case_ids: list[int]
    made: datetime = field(default_factory=datetime.now)

    @property
    def rows(self) -> int:
        return sum(len(s.rows) for s in self.sheets)


_BAD_SHEET = re.compile(r"[\[\]:*?/\\]")


def _sheet_name(title: str, used: set[str]) -> str:
    base = _BAD_SHEET.sub(" ", title.split("–")[0].strip() if len(title) > 31 else title).strip()[:31] or "Protokol"
    name, n = base, 2
    while name.casefold() in used:
        tail = f" ({n})"
        name = base[:31 - len(tail)] + tail
        n += 1
    used.add(name.casefold())
    return name


def build(conn, protocols: dict, f: Filters) -> Export:
    cases = select(conn, protocols, f)
    if not cases:
        raise ResearchError("Nema potpisanih slučajeva za izabrane uslove.")
    addenda = _addenda(conn, [c["id"] for c in cases])
    codes = _codes(len(cases))
    by_protocol: dict[str, list[dict]] = {}
    for c, code in zip(cases, codes):
        c["code"] = code
        by_protocol.setdefault(c["protocol_id"], []).append(c)
    sheets, used, key = [], {"opis"}, []
    order = sorted(by_protocol, key=lambda pid: (protocols[pid].title or pid).casefold())
    for pid in order:
        p = protocols[pid]
        group = sorted(by_protocol[pid], key=lambda c: c["code"])
        own = _columns(p, f.free_text)
        bmk_ids = sorted({a["protocol_id"] for c in group for a in addenda.get(c["id"], [])
                          if a["protocol_id"] and a["protocol_id"] in protocols and a["answers"]},
                         key=lambda x: protocols[x].title.casefold())
        bmk_cols = {b: _columns(protocols[b], f.free_text, prefix=f"{protocols[b].title}: ") for b in bmk_ids}
        records = []
        for c in group:
            scrub = _scrubber(c)
            a = c["answers"]
            vis = _visible(p, a)
            rec: dict = {}
            for head, it in own:
                if it.id in vis:
                    v = item_value(it, a, f.free_text)
                    if v is not None:
                        rec[head] = scrub(v) if isinstance(v, str) and f.free_text else v
            mine = addenda.get(c["id"], [])
            for b in bmk_ids:
                last = [x for x in mine if x["protocol_id"] == b and x["answers"]]
                if not last:
                    continue
                ba = last[-1]["answers"]
                bvis = _visible(protocols[b], ba)
                for head, it in bmk_cols[b]:
                    if it.id in bvis:
                        v = item_value(it, ba, f.free_text)
                        if v is not None:
                            rec[head] = scrub(v) if isinstance(v, str) and f.free_text else v
            try:
                tnm = calculators.tnm_core(p, a)
            except Exception:                   # noqa: BLE001 - an answer an old template cannot read
                tnm = None
            if tnm:
                rec[TNM_HEAD] = tnm
            ihc = _ihc_of([a] + [x["answers"] for x in mine], f.free_text, scrub)
            for _k, (name, val) in ihc.items():
                if val:
                    rec[IHC_PREFIX + name] = val
            if f.free_text:
                from . import case_sections
                texts = {"Ex tempore nalaz": case_sections.frozen_text(a) if case_sections.frozen_active(a) else "",
                         "Rezultati spoljnih laboratorija": case_sections.sendout_text(a),
                         "Tekst izveštaja": c["report_text"],
                         "Dodaci izveštaju": "\n\n".join(x["text"] for x in mine if x["text"])}
                for head, t in texts.items():
                    if t and t.strip():
                        rec["Slobodan tekst: " + head] = scrub(t.strip())
            records.append(rec)
        # the columns: fixed, the protocol's items, biomarker addenda, pTNM, IHC (by name), free text – only
        # those with a value in at least one row
        filled = set().union(*(r.keys() for r in records))
        header = [h for h, _it in own if h in filled]
        for b in bmk_ids:
            header += [h for h, _it in bmk_cols[b] if h in filled and h not in header]
        if TNM_HEAD in filled:
            header.append(TNM_HEAD)
        header += sorted((h for h in filled if h.startswith(IHC_PREFIX)), key=str.casefold)
        header += [h for h in filled if h.startswith("Slobodan tekst: ") and h not in header]
        versions: dict[str, int] = {}
        rows = []
        for c, rec in zip(group, records):
            versions[c["protocol_version"]] = versions.get(c["protocol_version"], 0) + 1
            year = int(c["finalized_at"][:4]) if (c["finalized_at"] or "")[:4].isdigit() else None
            rows.append([c["code"], year, c["protocol_version"]] + [_clip(rec.get(h)) for h in header])
            key.append((c["code"], c["case_number"]))
        sheets.append(Sheet(pid, p.title, _sheet_name(p.title, used), [CODE_HEAD, YEAR_HEAD, VERSION_HEAD] + header,
                            rows, versions))
    return Export(f, sheets, sorted(key), [c["id"] for c in cases])


# ---------------------------------------------------------------- files
def _append(ws, values) -> int:
    """One row through the shared cell writer: never a formula, no control character (C40, C64), and no
    `ws.max_row` per row, which made a big export slow down with the square of its rows (C41)."""
    return xlsx_out.append(ws, values)


def filters_lines(protocols: dict, f: Filters) -> list[tuple[str, str]]:
    from . import positivity
    if f.protocol:
        what = protocols[f.protocol].title if f.protocol in protocols else f.protocol
    else:
        what = f"Grupa: {f.group}" if f.group else "Svi protokoli"
    out = [("Protokol / grupa", what),
           ("Period (dan potpisivanja)", f"{f.start:%d.%m.%Y.} – {f.end:%d.%m.%Y.}"),
           ("Rezultat za marker", positivity.BY_KEY[f.marker].label if f.marker in positivity.BY_KEY
            else (f.marker or "—"))]
    if f.protocol and f.item and f.option and f.protocol in protocols:
        try:
            it = protocols[f.protocol].item(f.item)
            opt = it.option(f.option)
            out.append(("Vrednost stavke", f"{it.label} = {opt.label if opt else f.option}"))
        except KeyError:
            out.append(("Vrednost stavke", f"{f.item} = {f.option}"))
    else:
        out.append(("Vrednost stavke", "—"))
    out += [("Slobodan tekst", "uključen" if f.free_text else "isključen"),
            ("Ključ (šifra – PH broj)", "sačuvan u posebnoj datoteci" if f.save_key else "nije sačuvan")]
    return out


def write_xlsx(path, exp: Export, protocols: dict) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    wb.remove(wb.active)
    for s in exp.sheets:
        ws = wb.create_sheet(s.name)
        _append(ws, s.header)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in s.rows:
            _append(ws, r)
        ws.freeze_panes = "B2"
        for i, h in enumerate(s.header, 1):
            width = max([len(str(h))] + [len(str(r[i - 1] or "")) for r in s.rows[:200]]) + 2
            ws.column_dimensions[get_column_letter(i)].width = min(max(width, 8), 50)
    ws = wb.create_sheet("Opis")
    _append(ws, [f"{TITLE} – BRPIS"])
    ws["A1"].font = Font(bold=True, size=13)
    _append(ws, ["Datum izvoza", f"{exp.made:%d.%m.%Y.}"])
    for k, v in filters_lines(protocols, exp.filters):
        _append(ws, [k, v])
    _append(ws, ["Ukupno redova (slučajeva)", exp.rows])
    _append(ws, [])
    _append(ws, ["Samo potpisani slučajevi, jedan red po slučaju. Bez imena, broja protokola i ID pacijenta; datumi "
                 "samo kao godina. Šifre studije su nasumične i nove pri svakom izvozu."])
    _append(ws, ["Kolone „IHC: …”: rezultati imunohistohemije izveštaja i potpisanih dodataka; kolone "
                 "„<šablon>: …”: potpisani dodaci sa biomarkerima. Prazna ćelija: nije odgovoreno."])
    _append(ws, [])
    head = _append(ws, ["List", "Protokol", "Redova", "Verzije protokola (broj slučajeva)"])
    for c in ws[head]:
        c.font = Font(bold=True)
    for s in exp.sheets:
        _append(ws, [s.name, s.title, len(s.rows),
                     ", ".join(f"{v or '?'} ({n})" for v, n in sorted(s.versions.items()))])
    for col, w in (("A", 34), ("B", 60), ("C", 10), ("D", 40)):
        ws.column_dimensions[col].width = w
    xlsx_out.save(wb, path)


def write_key(path, exp: Export) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "Ključ"
    _append(ws, [CODE_HEAD, "PH broj"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for code, number in exp.key:
        _append(ws, [code, number])
    _append(ws, [])
    _append(ws, [f"Ključ izvoza za istraživanje od {exp.made:%d.%m.%Y.} – čuvati odvojeno od podataka; "
                 "koristiti samo uz odobrenje etičkog odbora."])
    ws.column_dimensions["A"].width = 16
    ws.column_dimensions["B"].width = 22
    xlsx_out.save(wb, path)


def record(conn, user, exp: Export, file_name: str = "") -> int:
    """The export in the log and in the history of every exported case."""
    now = datetime.now().isoformat(timespec="seconds")
    who = getattr(user, "username", None)
    with conn:
        cur = conn.execute(
            "INSERT INTO research_exports (at, by_user, filters, sheets, rows, free_text, key_saved, file)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (now, who, exp.filters.as_json(), json.dumps({s.protocol_id: len(s.rows) for s in exp.sheets}),
             exp.rows, int(exp.filters.free_text), int(exp.filters.save_key), Path(file_name).name or None))
        eid = cur.lastrowid
        reason = (f"{TITLE} #{eid}" + (", slobodan tekst" if exp.filters.free_text else "")
                  + (", ključ sačuvan" if exp.filters.save_key else ""))
        conn.executemany("INSERT INTO audit (case_id, at, action, user, reason) VALUES (?,?,?,?,?)",
                         [(cid, now, AUDIT_ACTION, who, reason) for cid in exp.case_ids])
    return eid


def run(conn, protocols: dict, user, f: Filters, path, key_path=None) -> Export:
    """Checks who, builds, writes the file (and the key file), logs. Raises ResearchError."""
    if not may_export(conn, user):
        raise ResearchError("Izvoz za istraživanje radi administrator i patolozi kojima je on dao to pravo.")
    if f.save_key and not may_save_key(user):
        raise ResearchError("Ključ (šifra – PH broj) čuva samo administrator.")
    if f.save_key and not key_path:
        raise ResearchError("Izaberite datoteku za ključ.")
    if f.save_key and Path(key_path).resolve() == Path(path).resolve():
        raise ResearchError("Ključ mora biti u posebnoj datoteci.")
    if not (f.protocol and f.item and f.option):
        f.item = f.option = None
    exp = build(conn, protocols, f)
    write_xlsx(path, exp, protocols)
    if f.save_key:
        write_key(key_path, exp)
    record(conn, user, exp, str(path))
    return exp


def history(conn, limit: int = 50) -> list[dict]:
    rows = conn.execute("SELECT id, at, by_user, filters, rows, free_text, key_saved, file FROM research_exports"
                        " ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [{"id": r[0], "at": r[1], "by_user": r[2], "filters": _answers(r[3]), "rows": r[4],
             "free_text": bool(r[5]), "key_saved": bool(r[6]), "file": r[7]} for r in rows]
