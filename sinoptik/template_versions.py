"""Template version control (P14, coordinator's design of 4 Dec 2026).

A report template (protocols/*.json plus the sections the program adds when it loads one: Makroskopski opis,
ICD-O, MKB-10, calculators) can change with a new program version. This module gives every template a version
identity and remembers which version each case was started and signed with.

- Version identity: the edition the template declares (Protocol.version) plus a content hash the program computes:
  SHA-256 of the canonical JSON (sorted keys, no whitespace) of what the pathologist answers and what is printed –
  titles, sections, items, options with their ids, wording, types, units and codes (canonical). Hints, explanatory
  notes and visibility rules (show_if) are left out: they do not change an answer, and the cytology switches of the
  Administrator change show_if at run time. No hand-kept version numbers are needed in the JSON files.
- template_versions: the registry. Every version BRPIS has seen, with the time it was first seen, the program version
  and computer that saw it, and the canonical JSON (zlib), so a diff between any two versions is possible later.
  Filled at start-up (register) and whenever a case is saved with a version it does not know yet. The first version
  known of a template is marked baseline: it stands for everything before BRPIS kept versions.
- case_templates: per case the version it was started with and the one it was signed with. Nothing is written for
  an old case until it is saved again; until then its start version is inferred from created_at against the
  registry (version_at), its signing version from finalized_at.
- A signed report is never altered by a template change: once the template changed since signing, the window shows
  and copies the stored signed text (signed_text_needed), not a new rendering.
- An unsigned case opened with a changed template shows one quiet line with „Šta je promenjeno” (diff,
  orphan_answers). Nothing is dropped and nothing blocks.

Both tables are made at every start with CREATE TABLE IF NOT EXISTS (no schema number of their own) and need no
live trigger: every PC reads them when it opens a case or the window „Verzije šablona…”. No Qt here.
"""
from __future__ import annotations

import hashlib
import json
import zlib
from datetime import datetime
from . import xlsx_out

SCHEMA = """
CREATE TABLE IF NOT EXISTS template_versions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    protocol_id     TEXT NOT NULL,
    hash            TEXT NOT NULL,             -- SHA-256 of the canonical JSON (hex)
    edition         TEXT,                      -- the version the template declares
    title           TEXT,
    first_seen      TEXT NOT NULL,             -- local time, ISO
    program_version TEXT,
    host            TEXT,
    baseline        INTEGER NOT NULL DEFAULT 0,  -- 1 = first version known: stands for everything before it
    content         BLOB,                      -- zlib of the canonical JSON
    UNIQUE (protocol_id, hash)
);
CREATE INDEX IF NOT EXISTS idx_tv_protocol ON template_versions(protocol_id, first_seen);
CREATE TABLE IF NOT EXISTS case_templates (
    case_id      INTEGER PRIMARY KEY,
    protocol_id  TEXT NOT NULL,
    started_hash TEXT,
    started_at   TEXT,
    signed_hash  TEXT,
    signed_at    TEXT
);
"""

TITLE = "Verzije šablona"
LINE = "Šablon je izmenjen od početka rada"
BUTTON = "Šta je promenjeno"
SHORT = 12                                       # hex digits of the hash shown to people

_HEAD = ("id", "title", "report_title", "source", "staging", "summary", "kind")
_ITEM = ("id", "label", "type", "required", "unit", "report_label", "report_sep")
_OPTION = ("id", "label", "input", "unit", "render", "code", "define", "icd10")
HEAD_LABELS = {"title": "Naziv", "report_title": "Naslov izveštaja", "source": "Izvor", "staging": "Stadijum",
               "summary": "Sažetak", "kind": "Vrsta"}
TYPE_LABELS = {"choice": "jedan izbor", "multi": "više izbora", "number": "broj", "text": "tekst",
               "header": "naslov"}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def create(conn) -> None:
    """Both tables (CaseDB.upgrade, at every start)."""
    conn.executescript(SCHEMA)


# ---------------------------------------------------------------- version identity
def canonical(protocol) -> dict:
    """What the version of a template stands for (see the module text)."""
    out = {k: getattr(protocol, k, None) for k in _HEAD}
    out["sections"] = [
        {"id": s.id, "title": s.title,
         "items": [{**{k: getattr(it, k, None) for k in _ITEM},
                    "options": [_option(o) for o in it.options]}
                   for it in s.items]}
        for s in protocol.sections]
    return out


def _option(o) -> dict:
    """An option's fields; „retired” only where it is set, so templates without retired options keep the hash
    they had before the field existed (22 Dec 2026)."""
    out = {k: getattr(o, k, None) for k in _OPTION}
    if getattr(o, "retired", False):
        out["retired"] = True
    return out


def dumps(canon: dict) -> str:
    """Canonical JSON: key order and whitespace never change it."""
    return json.dumps(canon, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def content_hash(canon: dict) -> str:
    return hashlib.sha256(dumps(canon).encode("utf-8")).hexdigest()


def identity(protocol) -> tuple[str, str]:
    """(hash, canonical JSON) of a loaded template. About a millisecond each: computed when needed, not cached, so a
    template changed in memory never keeps an old hash."""
    text = dumps(canonical(protocol))
    return hashlib.sha256(text.encode("utf-8")).hexdigest(), text


def current_hash(protocol) -> str:
    return identity(protocol)[0]


def short(h: str | None) -> str:
    return (h or "")[:SHORT]


def label(edition: str | None, h: str | None) -> str:
    """„4.3.1.0-sr1-auto · 3f2a9c01b7d4”."""
    return " · ".join(x for x in (edition or "", short(h)) if x)


# ---------------------------------------------------------------- the registry
def _known_set(conn) -> set:
    """(protocol_id, hash) pairs already in the registry."""
    return {(r[0], r[1]) for r in conn.execute("SELECT protocol_id, hash FROM template_versions")}


def ensure(conn, protocol, program_version: str | None = None, host: str | None = None,
           at: str | None = None) -> str:
    """The template's current version is in the registry (inserted when new). Returns its hash."""
    h, text = identity(protocol)
    if conn.execute("SELECT 1 FROM template_versions WHERE protocol_id=? AND hash=?", (protocol.id, h)).fetchone():
        return h
    first = conn.execute("SELECT 1 FROM template_versions WHERE protocol_id=? LIMIT 1", (protocol.id,)).fetchone()
    if program_version is None:
        from . import __version__ as program_version
    if host is None:
        from .storage import hostname
        host = hostname()
    conn.execute(
        "INSERT OR IGNORE INTO template_versions (protocol_id, hash, edition, title, first_seen, program_version,"
        " host, baseline, content) VALUES (?,?,?,?,?,?,?,?,?)",
        (protocol.id, h, protocol.version, protocol.title, at or _now(), program_version, host,
         0 if first else 1, zlib.compress(text.encode("utf-8"), 6)))
    return h


def register(conn, protocols: dict, program_version: str | None = None, host: str | None = None) -> int:
    """At start-up: every loaded template whose version BRPIS has not seen goes into the registry.
    Returns how many were new. One read of the known hashes, writes only for new ones."""
    known = _known_set(conn)
    new = [p for p in protocols.values() if (p.id, current_hash(p)) not in known]
    if not new:
        return 0
    at = _now()
    with conn:
        for p in new:
            ensure(conn, p, program_version, host, at)
    return len(new)


def register_quietly(db, protocols: dict) -> int:
    """register at start-up (main.py, behind the sign-in window): a network hiccup only postpones it to the next
    start or the next save of a case."""
    from . import storage
    try:
        return register(db.conn, protocols)
    except (*storage.Errors, storage.StorageError):
        return 0


def versions(conn, protocol_id: str) -> list[dict]:
    """Every seen version of a template, oldest first (without the JSON)."""
    return [dict(r) for r in conn.execute(
        "SELECT id, protocol_id, hash, edition, title, first_seen, program_version, host, baseline"
        " FROM template_versions WHERE protocol_id=? ORDER BY first_seen, id", (protocol_id,))]


def content(conn, protocol_id: str, h: str | None) -> dict | None:
    """The canonical template of a seen version, or None."""
    if not h:
        return None
    r = conn.execute("SELECT content FROM template_versions WHERE protocol_id=? AND hash=?",
                     (protocol_id, h)).fetchone()
    if r is None or r[0] is None:
        return None
    return json.loads(zlib.decompress(r[0]).decode("utf-8"))


def version_info(conn, protocol_id: str, h: str | None) -> dict | None:
    if not h:
        return None
    r = conn.execute("SELECT id, hash, edition, title, first_seen, program_version, host, baseline"
                     " FROM template_versions WHERE protocol_id=? AND hash=?", (protocol_id, h)).fetchone()
    return dict(r) if r else None


def version_at(conn, protocol_id: str, at: str | None, rows: list[dict] | None = None) -> str | None:
    """The hash of the version that was current at the time `at`: the newest one first seen at or before it;
    before every one of them, the first (baseline) version. None when the registry knows none."""
    rows = versions(conn, protocol_id) if rows is None else rows
    if not rows:
        return None
    found = rows[0]["hash"]
    for r in rows[1:]:
        if at and r["first_seen"] <= at:
            found = r["hash"]
        else:
            break
    return found


# ---------------------------------------------------------------- per case
def record(conn, case_id: int, protocol, status: str, now: str | None = None) -> None:
    """CaseDB.save, inside its transaction: the version the case was started with (first save, or a changed
    protocol) and, when it is signed, the version it was signed with. An old case saved for the first time since
    BRPIS keeps versions gets the version that was current when it was created."""
    now = now or _now()
    h = ensure(conn, protocol, at=now)
    row = conn.execute("SELECT protocol_id, started_hash FROM case_templates WHERE case_id=?", (case_id,)).fetchone()
    if row is None or row[0] != protocol.id:
        started, started_at = h, now
        c = conn.execute("SELECT created_at FROM cases WHERE id=?", (case_id,)).fetchone() if row is None else None
        created_at = c[0] if c else None
        if created_at and created_at < now:      # an old case: the version that was current when it was created
            started, started_at = version_at(conn, protocol.id, created_at) or h, created_at
        conn.execute("INSERT OR REPLACE INTO case_templates (case_id, protocol_id, started_hash, started_at,"
                     " signed_hash, signed_at) VALUES (?,?,?,?,NULL,NULL)",
                     (case_id, protocol.id, started, started_at))
    if status == "final":
        conn.execute("UPDATE case_templates SET signed_hash=?, signed_at=? WHERE case_id=?", (h, now, case_id))


def case_versions(conn, case: dict, rows: list[dict] | None = None) -> dict:
    """{"started": hash, "signed": hash, "recorded": bool} of a case (cases row with id, protocol_id, created_at,
    finalized_at, status): recorded when saved since BRPIS keeps versions, otherwise inferred from the times."""
    r = conn.execute("SELECT protocol_id, started_hash, signed_hash FROM case_templates WHERE case_id=?",
                     (case["id"],)).fetchone()
    if r is not None and r[0] == case["protocol_id"]:
        return {"started": r[1], "signed": r[2] if case.get("status") == "final" else None, "recorded": True}
    pid = case["protocol_id"]
    rows = versions(conn, pid) if rows is None else rows
    signed = version_at(conn, pid, case.get("finalized_at"), rows) if case.get("status") == "final" else None
    return {"started": version_at(conn, pid, case.get("created_at"), rows), "signed": signed, "recorded": False}


def _case(conn, case_id: int) -> dict | None:
    r = conn.execute("SELECT id, protocol_id, status, created_at, finalized_at, report_text FROM cases WHERE id=?",
                     (case_id,)).fetchone()
    return dict(r) if r else None


def changed_since_start(conn, case_id: int | None, protocol) -> dict | None:
    """An unsigned case whose template changed since it was started: {"old": hash, "new": hash, "info": registry row
    of the current version}; otherwise None (also for a signed case or another protocol than the case's)."""
    if case_id is None or protocol is None:
        return None
    c = _case(conn, case_id)
    if c is None or c["status"] == "final" or c["protocol_id"] != protocol.id:
        return None
    h = current_hash(protocol)
    old = case_versions(conn, c)["started"]
    if not old or old == h:
        return None
    return {"old": old, "new": h, "info": version_info(conn, protocol.id, h),
            "old_info": version_info(conn, protocol.id, old)}


def signed_text_needed(conn, case_id: int | None, protocol) -> str | None:
    """The stored signed text of a signed case whose template changed since it was signed (the window shows and
    copies it instead of a new rendering), or None when nothing changed: then the rendering is the signed text."""
    if case_id is None or protocol is None:
        return None
    c = _case(conn, case_id)
    if c is None or c["status"] != "final" or not c.get("report_text"):
        return None
    if c["protocol_id"] != protocol.id:
        return c["report_text"]
    signed = case_versions(conn, c)["signed"]
    if not signed or signed == current_hash(protocol):
        return None
    return c["report_text"]


def stored_signed_text(conn, case_id: int | None) -> str | None:
    """The text as it was signed (cases.report_text) of a signed case, or None (not signed, or signed before the text
    was kept). Coordinator's decision 1 of fix group 2 (code review C38): a final report is always shown, copied and
    exported from this text, never computed again, so a later template, rule or setting never changes it."""
    if case_id is None:
        return None
    r = conn.execute("SELECT status, report_text FROM cases WHERE id=?", (case_id,)).fetchone()
    if r is None or r[0] != "final" or not r[1]:
        return None
    return r[1]


def unsigned_on_older(conn, protocols: dict) -> dict[str, int]:
    """Per template: how many unsigned cases still run on an older version than the current one."""
    out: dict[str, int] = {}
    cache: dict[str, list[dict]] = {}
    current = {pid: current_hash(p) for pid, p in protocols.items()}
    recorded = {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT case_id, protocol_id, started_hash FROM case_templates")}
    for r in conn.execute("SELECT id, protocol_id, status, created_at, finalized_at FROM cases"
                          " WHERE status != 'final'"):
        p = protocols.get(r["protocol_id"])
        if p is None:
            continue
        rec = recorded.get(r["id"])
        if rec is not None and rec[0] == r["protocol_id"]:
            started = rec[1]
        else:
            rows = cache.setdefault(r["protocol_id"], versions(conn, r["protocol_id"]))
            started = version_at(conn, r["protocol_id"], r["created_at"], rows)
        if started and started != current[r["protocol_id"]]:
            out[p.id] = out.get(p.id, 0) + 1
    return out


# ---------------------------------------------------------------- what changed
def _items(canon: dict) -> dict:
    """item id -> (section title, item) of a canonical template."""
    return {it["id"]: (s["title"], it) for s in canon.get("sections", []) for it in s["items"]}


def _opt_text(o: dict) -> str:
    return o.get("label") or o.get("id") or ""


def diff(old: dict | None, new: dict | None) -> list[dict]:
    """What changed between two canonical templates, as rows {"kind", "what", "where", "old", "new"}:
    kind = dodato | uklonjeno | izmenjeno; what = naslov | odeljak | stavka | opcija."""
    old, new = old or {}, new or {}
    out: list[dict] = []
    add = lambda kind, what, where, a="", b="": out.append(
        {"kind": kind, "what": what, "where": where, "old": a or "", "new": b or ""})
    for k, name in HEAD_LABELS.items():
        if (old.get(k) or "") != (new.get(k) or ""):
            add("izmenjeno", "naslov", name, str(old.get(k) or ""), str(new.get(k) or ""))
    os_ = {s["id"]: s for s in old.get("sections", [])}
    ns = {s["id"]: s for s in new.get("sections", [])}
    for sid, s in ns.items():
        if sid not in os_:
            add("dodato", "odeljak", s["title"], "", s["title"])
        elif os_[sid]["title"] != s["title"]:
            add("izmenjeno", "odeljak", s["title"], os_[sid]["title"], s["title"])
    for sid, s in os_.items():
        if sid not in ns:
            add("uklonjeno", "odeljak", s["title"], s["title"], "")
    oi, ni = _items(old), _items(new)
    for iid, (sec, it) in ni.items():
        if iid not in oi:
            add("dodato", "stavka", sec, "", it["label"])
            continue
        _, was = oi[iid]
        where = f"{sec} › {it['label']}"
        if was["label"] != it["label"]:
            add("izmenjeno", "stavka", sec, was["label"], it["label"])
        if (was.get("report_label") or "") != (it.get("report_label") or ""):
            add("izmenjeno", "stavka", where + " (u izveštaju)", was.get("report_label") or "",
                it.get("report_label") or "")
        if was["type"] != it["type"]:
            add("izmenjeno", "stavka", where + " (vrsta odgovora)", TYPE_LABELS.get(was["type"], was["type"]),
                TYPE_LABELS.get(it["type"], it["type"]))
        if bool(was.get("required")) != bool(it.get("required")):
            add("izmenjeno", "stavka", where + " (obavezno)", "da" if was.get("required") else "ne",
                "da" if it.get("required") else "ne")
        if (was.get("unit") or "") != (it.get("unit") or ""):
            add("izmenjeno", "stavka", where + " (jedinica)", was.get("unit") or "", it.get("unit") or "")
        oo = {o["id"]: o for o in was.get("options", [])}
        no = {o["id"]: o for o in it.get("options", [])}
        for oid, o in no.items():
            if oid not in oo:
                add("dodato", "opcija", where, "", _opt_text(o))
            else:
                a, b = oo[oid], o
                if a.get("label") != b.get("label") or (a.get("define") or "") != (b.get("define") or ""):
                    add("izmenjeno", "opcija", where, _opt_text(a) + (f" ({a['define']})" if a.get("define") else ""),
                        _opt_text(b) + (f" ({b['define']})" if b.get("define") else ""))
                for k, name in (("code", "šifra"), ("icd10", "MKB-10"), ("unit", "jedinica"), ("input", "unos")):
                    if (a.get(k) or "") != (b.get(k) or ""):
                        add("izmenjeno", "opcija", f"{where} › {_opt_text(b)} ({name})", a.get(k) or "",
                            b.get(k) or "")
        for oid, o in oo.items():
            if oid not in no:
                add("uklonjeno", "opcija", where, _opt_text(o), "")
    for iid, (sec, it) in oi.items():
        if iid not in ni:
            add("uklonjeno", "stavka", sec, it["label"], "")
    return out


def _value_text(it: dict, answers: dict, value) -> str:
    opts = {o["id"]: o for o in it.get("options", [])}
    if isinstance(value, list):
        return "; ".join(_opt_text(opts[v]) if v in opts else str(v) for v in value)
    if it.get("type") == "choice" and value in opts:
        o = opts[value]
        extra = answers.get(f"{it['id']}:{value}")
        return _opt_text(o) + (f": {extra}" if extra not in (None, "") else "")
    return str(value)


def orphan_answers(answers: dict, old: dict | None, new: dict | None) -> list[dict]:
    """The case's answers that the current template can no longer show: the item is gone, or the chosen option is
    gone. Rows {"where", "item", "answer"} in the wording of the version the case was started with, so the
    pathologist can enter them again. The answers themselves stay in the case."""
    old, new = old or {}, new or {}
    oi, ni = _items(old), _items(new)
    out = []
    for key, value in (answers or {}).items():
        if key.startswith("_") or ":" in key or value in (None, "", []):
            continue
        sec, it = oi.get(key, (None, None))
        cur = ni.get(key)
        if cur is None:
            if it is None:
                continue                     # not an item of either version (e.g. a section of the case)
            out.append({"where": sec, "item": it["label"], "answer": _value_text(it, answers, value),
                        "why": "stavka je uklonjena"})
            continue
        if cur[1]["type"] not in ("choice", "multi"):
            continue
        ids = {o["id"] for o in cur[1].get("options", [])}
        chosen = value if isinstance(value, list) else [value]
        gone = [v for v in chosen if v not in ids]
        if gone:
            src = it or cur[1]
            out.append({"where": cur[0], "item": cur[1]["label"],
                        "answer": _value_text(src, answers, gone if isinstance(value, list) else gone[0]),
                        "why": "opcija više ne postoji"})
    return out


def diff_text(rows: list[dict]) -> str:
    """The diff as plain lines, grouped: Dodato / Uklonjeno / Izmenjeno."""
    if not rows:
        return "Nema razlika u stavkama i opcijama (promenjeni su samo opisi, napomene ili pravila prikaza)."
    out = []
    for kind, head in (("dodato", "DODATO"), ("uklonjeno", "UKLONJENO"), ("izmenjeno", "IZMENJENO")):
        part = [r for r in rows if r["kind"] == kind]
        if not part:
            continue
        out.append(f"{head} ({len(part)})")
        for r in part:
            what = {"naslov": "", "odeljak": "Odeljak", "stavka": "Stavka", "opcija": "Opcija"}[r["what"]]
            if kind == "izmenjeno":
                out.append(f"  {what + ' – ' if what else ''}{r['where']}: „{r['old']}” → „{r['new']}”")
            else:
                val = r["new"] if kind == "dodato" else r["old"]
                where = "" if r["what"] == "odeljak" else f"{r['where']}: "
                out.append(f"  {what} – {where}„{val}”")
        out.append("")
    return "\n".join(out).rstrip()


def when(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}." if iso and len(iso) >= 10 else (iso or "")


def line_text(change: dict) -> str:
    """„Šablon je izmenjen od početka rada (nova verzija od 05.12.2026., BRPIS 0.95.0)”."""
    info = change.get("info") or {}
    parts = []
    if info.get("first_seen"):
        parts.append(f"nova verzija od {when(info['first_seen'])}")
    if info.get("program_version"):
        parts.append(f"BRPIS {info['program_version']}")
    return f"{LINE} ({', '.join(parts)})" if parts else LINE


# ---------------------------------------------------------------- the Administrator's list
HEADER = ["Šablon", "ID", "Izdanje", "Verzija (heš)", "Prvi put viđena", "Verzija programa", "Računar",
          "Viđenih verzija", "Nepotpisani na starijoj verziji"]


def overview(conn, protocols: dict) -> list[dict]:
    """One row per loaded template: its current version, when BRPIS first saw it, how many versions were seen and
    how many unsigned cases still run on an older one."""
    older = unsigned_on_older(conn, protocols)
    counts = {r[0]: r[1] for r in conn.execute(
        "SELECT protocol_id, COUNT(*) FROM template_versions GROUP BY protocol_id")}
    out = []
    for pid, p in sorted(protocols.items(), key=lambda kv: (kv[1].title or kv[0]).lower()):
        h = current_hash(p)                          # (unsigned_on_older hashed them once already: ~1 ms each)
        info = version_info(conn, pid, h) or {}
        out.append({"protocol_id": pid, "title": p.title, "edition": p.version, "hash": h,
                    "first_seen": info.get("first_seen"), "program_version": info.get("program_version"),
                    "host": info.get("host"), "baseline": bool(info.get("baseline")),
                    "seen": counts.get(pid, 0), "older": older.get(pid, 0)})
    return out


def table_rows(rows: list[dict]) -> list[list[str]]:
    return [[r["title"], r["protocol_id"], r["edition"] or "", short(r["hash"]),
             (when(r["first_seen"]) + (" (početno stanje)" if r["baseline"] else "")) if r["first_seen"] else "",
             r["program_version"] or "", r["host"] or "", str(r["seen"]), str(r["older"])] for r in rows]


def to_xlsx(path, rows: list[dict]) -> None:
    """The list as an Excel sheet (every value as text, the counts as numbers)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = TITLE
    xlsx_out.append(ws, HEADER)
    for c in ws[1]:
        c.font = Font(bold=True)
    data = table_rows(rows)
    for r in data:
        xlsx_out.append(ws, r[:7] + [int(r[7]), int(r[8])])
    ws.freeze_panes = "A2"
    for i, h in enumerate(HEADER, 1):
        width = max([len(h)] + [len(str(r[i - 1])) for r in data[:300]]) + 2
        ws.column_dimensions[get_column_letter(i)].width = min(width, 60)
    xlsx_out.save(wb, path)
