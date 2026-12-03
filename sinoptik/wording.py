"""Predlog teksta – wording suggestions learned from signed reports (v0.50, schema 13).

Bojan, 27 Nov 2026: the program learns from the reports a pathologist signed and proposes a Makroskopski opis
(and, on the benign templates, a Mikroskopski opis) in that pathologist's own wording, with the data of the
protocol filled in; it shows the most used wording of the last 6, 12 and 24 months, the pathologist's own and the
department's; and it keeps learning from every report that is signed. Stage 1 of the staged plan (statistics, no
neural model); the optional local model that rewrites a draft is in wording_model.py, and training the department's
own model later (stage 3) uses the draft log kept here.

Whose style (Bojan, 27 Nov 2026: "Gross description is based on signing off pathologist"): a signed text always
counts for the pathologist who signed it, whoever typed it. A pathologist (or the administrator) gets his own style;
a resident or a technician writing a case gets the style of the pathologist the case is assigned to, and an
unassigned case gets the department's (style_owner).

Nothing patient-specific is learned. Before a text is stored for learning, every number, measurement, case
number, date, cassette code and side (levi/desni) is replaced by a typed slot (mask). A draft is a real masked text of
the chosen pathologist; its slots are filled only from the current case's own protocol answers (fill), and a slot
with no data stays visible as „[___ …]” for the user to fill – a report with such a mark is not signed
(unfilled_fields). Nothing goes into a report without the user's click, and inserted text is ordinary editable text.

Stored in the shared database (SCHEMA, created by CaseDB.upgrade):
  wording_docs   one masked text per signed case and field ('gross' | 'micro'); an ex tempore case and its linked
                 regular case share one gross text, so the pair has one entry (grp). Re-signing replaces it.
  wording_sents  its sentences: the masked sentence as written and its normalised form (the counted "skeleton")
  wording_log    every draft the user inserted (masked), with the text that was finally signed (masked) – the
                 department's own training data for stage 3
  wording_terms  medical terms (MKB-10 names) for the model's glossary; imported by the administrator

No Qt in this module.
"""
from __future__ import annotations

import csv
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from . import gross

FIELDS = {"gross": "gross_description", "micro": "micro_description"}
FIELD_LABELS = {"gross": "Makroskopski opis", "micro": "Mikroskopski opis"}
ITEM_FIELD = {v: k for k, v in FIELDS.items()}
PERIODS = (6, 12, 24)                     # months
HALF_LIFE_DAYS = 180                      # recency weight of a signed text: 1 today, 1/2 after six months
MAX_PHRASES = 300
DEPARTMENT = None                         # style owner None = the whole department („Odeljenje”)

SCHEMA = """
CREATE TABLE IF NOT EXISTS wording_docs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL,
    grp         INTEGER NOT NULL,          -- the case, or for a linked regular case its ex tempore case
    field       TEXT NOT NULL,             -- gross | micro
    protocol_id TEXT NOT NULL,
    feats       TEXT NOT NULL,             -- JSON list "item=option" of the case (specimen / diagnosis), for similarity
    signer      TEXT,
    signed_at   TEXT NOT NULL,
    masked      TEXT NOT NULL,
    UNIQUE (grp, field)
);
CREATE INDEX IF NOT EXISTS idx_wording_docs_pick ON wording_docs(field, protocol_id, signed_at);
CREATE INDEX IF NOT EXISTS idx_wording_docs_case ON wording_docs(case_id);
CREATE TABLE IF NOT EXISTS wording_sents (
    doc_id   INTEGER NOT NULL REFERENCES wording_docs(id) ON DELETE CASCADE,
    pos      INTEGER NOT NULL,
    skeleton TEXT NOT NULL,
    text     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wording_sents_doc ON wording_sents(doc_id);
CREATE INDEX IF NOT EXISTS idx_wording_sents_skel ON wording_sents(skeleton);
CREATE TABLE IF NOT EXISTS wording_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER,
    field       TEXT NOT NULL,
    protocol_id TEXT,
    username    TEXT,                      -- who inserted the draft
    style       TEXT,                      -- whose style it was ('' = department)
    months      INTEGER,
    source      TEXT NOT NULL,             -- stats | model
    draft       TEXT NOT NULL,             -- masked
    created_at  TEXT NOT NULL,
    signer      TEXT,
    feats       TEXT,
    final       TEXT,                      -- masked text as signed
    signed_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_wording_log_case ON wording_log(case_id);
CREATE TABLE IF NOT EXISTS wording_terms (
    code   TEXT,
    term   TEXT NOT NULL,
    source TEXT
);
CREATE INDEX IF NOT EXISTS idx_wording_terms_code ON wording_terms(code);
"""

# ---------------------------------------------------------------- Serbian count nouns
# lemma -> (nominative singular, accusative singular, paucal 2–4, genitive plural 5+)
NOUNS = {
    "blok": ("blok", "blok", "bloka", "blokova"),
    "kaseta": ("kaseta", "kasetu", "kasete", "kaseta"),
    "kalup": ("kalup", "kalup", "kalupa", "kalupa"),
    "fragment": ("fragment", "fragment", "fragmenta", "fragmenata"),
    "komad": ("komad", "komad", "komada", "komada"),
    "komadić": ("komadić", "komadić", "komadića", "komadića"),
    "deo": ("deo", "deo", "dela", "delova"),
    "isečak": ("isečak", "isečak", "isečka", "isečaka"),
    "uzorak": ("uzorak", "uzorak", "uzorka", "uzoraka"),
    "bioptat": ("bioptat", "bioptat", "bioptata", "bioptata"),
    "cilindar": ("cilindar", "cilindar", "cilindra", "cilindara"),
    "parče": ("parče", "parče", "parčeta", "parčadi"),
    "polip": ("polip", "polip", "polipa", "polipa"),
    "čvor": ("čvor", "čvor", "čvora", "čvorova"),
    "posuda": ("posuda", "posudu", "posude", "posuda"),
}
PIECE_NOUNS = {"fragment", "komad", "komadić", "deo", "isečak", "uzorak", "bioptat", "cilindar", "parče"}
BLOCK_NOUNS = {"blok", "kaseta", "kalup"}
NUMBER_WORDS = {"jedan": 1, "jedna": 1, "jedno": 1, "jednu": 1, "dva": 2, "dve": 2, "tri": 3, "četiri": 4,
                "pet": 5, "šest": 6, "sedam": 7, "osam": 8, "devet": 9, "deset": 10}
_FORMS = {}
for _lemma, (_sg, _acc, _pau, _gpl) in NOUNS.items():
    for _form, _case in ((_gpl, ""), (_pau, ""), (_sg, ""), (_acc, "acc")):
        _FORMS.setdefault(_form, (_lemma, _case))

_NUM = r"\d+(?:[.,]\d+)?"
_UNIT = r"(?:cm|mm|ml|kg|g|µm|%)"
_X = r"\s*[x×X*]\s*"
_SLOT_RE = re.compile(r"⟦([A-Z_]+)(?::([^⟧]*))?⟧")
_CASE_RE = re.compile(r"\b\d{1,5}\s*(?:-\s*\d{1,5}\s*)?/\s*\d{2,4}\b")
_DATE_RE = re.compile(r"\b\d{1,2}\.\s?\d{1,2}\.(?:\s?(?:\d{4}|\d{2})\b)?|\b\d{4}-\d{2}-\d{2}\b")
_DIM_RE = re.compile(rf"(?<![\w,.]){_NUM}(?:\s*{_UNIT})?{_X}{_NUM}(?:\s*{_UNIT})?(?:{_X}{_NUM})?(?:\s*({_UNIT}))?\b",
                     re.I)
_COUNT_RE = re.compile(
    r"(?<![\w,.])(\d{1,3}|" + "|".join(sorted(NUMBER_WORDS, key=len, reverse=True)) + r")\s+("
    + "|".join(sorted(map(re.escape, _FORMS), key=len, reverse=True)) + r")\b", re.I)
_MEASURE_RE = re.compile(rf"(?<![\w,.]){_NUM}\s*({_UNIT})(?!\w)", re.I)
_CASSETTE_RE = re.compile(r"\b[A-Z]{1,2}\d{1,2}(?:\s*[-–]\s*[A-Z]{0,2}\d{1,2})?\b")
_DIGITS_RE = re.compile(r"\d+(?:[.,]\d+)*")
_SIDE_RE = re.compile(r"\b(lev|desn)(ima|im|ih|og|om|oj|i|a|o|e|u)\b", re.I)
_LENGTH_RE = re.compile(rf"(dužin\w*\s+(?:od\s+|oko\s+|je\s+|do\s+)?){_NUM}\s*(cm|mm)(?!\w)", re.I)
_WEIGHT_RE = re.compile(rf"((?:mas|tež)\w*\s+(?:od\s+|oko\s+|je\s+)?){_NUM}\s*(g|kg)(?!\w)", re.I)
_LESION_WORDS = ("tumor", "lezij", "promen", "čvor", "infiltrat", "ožiljak", "ulceracij", "polip", "cist", "nodus",
                 "tvorevin", "masa ")
_ABBREV = ("npr.", "tj.", "cca.", "br.", "sl.", "itd.", "dr.", "kom.", "pribl.", "max.", "min.", "tzv.")


def _is_lower(s: str) -> bool:
    return s[:1].islower()


# ---------------------------------------------------------------- masking
def mask(text: str) -> str:
    """The text with every patient-specific value replaced by a typed slot:
    ⟦BROJ_SLUCAJA⟧ ⟦DATUM⟧ ⟦DIM:mm⟧ ⟦DUZ:mm⟧ (a length) ⟦MASA:g⟧ (a weight) ⟦CNT:fragment⟧ (⟦CNT:kaseta:acc⟧)
    ⟦MERA:mm⟧ ⟦KASETA⟧ ⟦N⟧ – lengths always as mm (v0.57). No digit survives (tested). Words for the side (levi/desni) are kept as written – they
    often name a margin, not the side of the specimen – and side_warning() checks them against the case."""
    t = (text or "").replace("\r\n", "\n")
    t = _CASE_RE.sub("⟦BROJ_SLUCAJA⟧", t)
    t = _DATE_RE.sub("⟦DATUM⟧", t)
    t = _DIM_RE.sub(lambda m: f"⟦DIM:{_len_unit(m.group(1) or _first_unit(m.group(0)) or '')}⟧", t)

    def count(m):
        lemma, case = _FORMS[m.group(2).lower()]
        return f"⟦CNT:{lemma}{':' + case if case else ''}⟧"
    t = _COUNT_RE.sub(count, t)
    t = _LENGTH_RE.sub(lambda m: f"{m.group(1)}⟦DUZ:{_len_unit(m.group(2))}⟧", t)
    t = _WEIGHT_RE.sub(lambda m: f"{m.group(1)}⟦MASA:{m.group(2).lower()}⟧", t)
    t = _MEASURE_RE.sub(lambda m: f"⟦MERA:{_len_unit(m.group(1))}⟧", t)
    t = _CASSETTE_RE.sub("⟦KASETA⟧", t)
    t = _DIGITS_RE.sub("⟦N⟧", t)
    return t


def _len_unit(u: str) -> str:
    """v0.57: lengths are proposed in mm – a learned „3,5 cm” becomes a ⟦…:mm⟧ slot (the number itself is never
    kept), so the proposal asks for mm and is filled in mm."""
    u = (u or "").lower()
    return "mm" if u == "cm" else u


def _first_unit(s: str) -> str | None:
    m = re.search(_UNIT, s, re.I)
    return m.group(0) if m else None


def slots(masked: str) -> list[str]:
    return [m.group(0) for m in _SLOT_RE.finditer(masked or "")]


# ---------------------------------------------------------------- sentences
def sentences(masked: str) -> list[str]:
    """Sentences of a (masked) text, in order. A new line always ends a sentence; '.', '!', '?' end one unless
    they close a usual abbreviation (npr., tj., cca. …)."""
    out = []
    for line in (masked or "").split("\n"):
        line = line.strip()
        if not line:
            continue
        parts, cur = re.split(r"(?<=[.!?])\s+", line), ""
        for p in parts:
            cur = f"{cur} {p}" if cur else p
            if not cur.lower().endswith(_ABBREV):
                out.append(cur)
                cur = ""
        if cur:
            out.append(cur)
    return out


def skeleton(sentence: str) -> str:
    """The counted form of a sentence: lower case, one space, without the closing full stop."""
    s = re.sub(r"\s+", " ", sentence.strip().lower())
    return s.rstrip(" .;,")


# ---------------------------------------------------------------- features of a case
def _choices(it, answers: dict) -> list[str]:
    v = answers.get(it.id)
    if it.type not in ("choice", "multi") or v in (None, "", []):
        return []
    return [f"{it.id}={x}" for x in (v if isinstance(v, list) else [v]) if isinstance(x, str)]


def features(protocol, answers: dict, fld: str) -> list[str]:
    """What makes two cases alike for this field: for the gross text the specimen answers of the Makroskopski opis
    view (procedure, specimen type, site …), for the microscopic text the diagnostic answers and their MKB-10
    codes. Sides are left out (a left and a right specimen are written alike)."""
    from . import gross, nt_codes
    out: list[str] = []
    if protocol is None:
        return out
    gids = gross.gross_ids(protocol) if gross.applies(protocol) else set()
    for sec in protocol.sections:
        for it in sec.items:
            if "laterality" in it.id:
                continue
            if fld == "gross" and it.id in gids:
                out += _choices(it, answers)
            elif fld == "micro" and it.id not in gids and sec.id not in ("clinical", "comment", nt_codes.SECTION_ID,
                                                                         gross.SECTION_ID):
                out += _choices(it, answers)
    if fld == "micro" and nt_codes.applies(protocol):
        out += [f"icd10={c}" for c, _ in nt_codes.collect(protocol, answers, "icd10")]
    return sorted(set(out))


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a or b else 0.0


# ---------------------------------------------------------------- learning
def applies(protocol, fld: str) -> bool:
    if protocol is None:
        return False
    try:
        protocol.item(FIELDS[fld])
    except KeyError:
        return False
    return True


def learn_case(conn, protocols: dict, case_id: int) -> int:
    """Store (or replace) what a signed case teaches: its masked gross and microscopic text. Called in the same
    transaction as the signing save (CaseDB.save) and by rebuild(). Returns the number of texts stored."""
    r = conn.execute("SELECT id, protocol_id, answers, status, finalized_by, finalized_at, et_case FROM cases"
                     " WHERE id=?", (case_id,)).fetchone()
    if r is None or r["status"] != "final":
        return 0
    answers = json.loads(r["answers"] or "{}")
    protocol = protocols.get(r["protocol_id"])
    signed_at = r["finalized_at"] or datetime.now().isoformat(timespec="seconds")
    n = 0
    for fld, item_id in FIELDS.items():
        grp = (r["et_case"] or r["id"]) if fld == "gross" else r["id"]
        conn.execute(f"DELETE FROM wording_docs WHERE (grp=? OR case_id=?) AND {_FIELD_SQL}", (grp, r["id"], fld, fld))
        # a range case (v0.82): the gross text of every number's box is a text of its own ("gross#3")
        for pos, _num, box in (gross.boxes(answers) if fld == "gross" else [(1, "", answers)]):
            text = box.get(item_id)
            if not isinstance(text, str) or not text.strip():
                continue
            key = box_field(fld, pos)
            masked = mask(text)
            feats = features(protocol, gross.box_view(answers, pos), fld)
            cur = conn.execute(
                "INSERT INTO wording_docs (case_id, grp, field, protocol_id, feats, signer, signed_at, masked)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (r["id"], grp, key, r["protocol_id"], json.dumps(feats, ensure_ascii=False), r["finalized_by"],
                 signed_at, masked))
            conn.executemany("INSERT INTO wording_sents (doc_id, pos, skeleton, text) VALUES (?,?,?,?)",
                             [(cur.lastrowid, i, skeleton(s), s) for i, s in enumerate(sentences(masked))])
            conn.execute("UPDATE wording_log SET final=?, signed_at=?, signer=?, feats=? WHERE case_id=? AND field=?"
                         " AND final IS NULL", (masked, signed_at, r["finalized_by"], json.dumps(feats), r["id"], key))
            n += 1
    return n


# a field of a further number's box of a range case is stored as "gross#3" (v0.82): taken with "gross" everywhere
_FIELD_SQL = "(field=? OR field LIKE ? || '#%')"


def box_field(fld: str, pos: int) -> str:
    return fld if pos <= 1 else f"{fld}{gross.BOX_SEP}{pos}"


def base_field(key: str) -> str:
    return key.split(gross.BOX_SEP, 1)[0]


def forget_case(conn, case_id: int) -> None:
    """A deleted case teaches nothing (its draft log goes with it)."""
    conn.execute("DELETE FROM wording_docs WHERE case_id=?", (case_id,))
    conn.execute("DELETE FROM wording_log WHERE case_id=?", (case_id,))


ADMIN_ONLY = "Ovo podešava administrator."


def require_admin(user) -> None:
    """Everything beyond asking for a proposal is the administrator's (Bojan, 27 Nov 2026): re-learning, the MKB-10
    list, the model settings. Checked here, not only by hiding the buttons. user None = no accounts (tests)."""
    from .auth import AuthError
    if user is not None and not user.can("settings"):
        raise AuthError(ADMIN_ONLY)


def rebuild(conn, protocols: dict, user=None) -> int:
    """„Obnovi učenje iz potpisanih izveštaja” (administrator): everything learned again from the signed cases, oldest
    signature first (so that of an ex tempore pair the later signature counts)."""
    require_admin(user)
    with conn:
        conn.execute("DELETE FROM wording_sents")
        conn.execute("DELETE FROM wording_docs")
        ids = [x[0] for x in conn.execute("SELECT id FROM cases WHERE status='final'"
                                          " ORDER BY finalized_at, id").fetchall()]
        return sum(learn_case(conn, protocols, cid) for cid in ids)


def stats(conn) -> dict:
    row = conn.execute("SELECT COUNT(*), COUNT(DISTINCT signer), MIN(signed_at), MAX(signed_at) FROM wording_docs"
                       ).fetchone()
    return {"texts": row[0], "pathologists": row[1], "first": row[2], "last": row[3],
            "drafts": conn.execute("SELECT COUNT(*) FROM wording_log").fetchone()[0]}


# ---------------------------------------------------------------- whose style
def style_owner(user, assigned_to: str | None) -> str | None:
    """Username whose signed texts are „Moj stil” for this user on this case; None = the department.
    A pathologist or the administrator: himself. A resident or a technician: the pathologist the case is assigned
    to (an unassigned case: the department)."""
    from .auth import UNASSIGNED
    if user is None:
        return DEPARTMENT
    if user.role in ("admin", "pathologist"):
        return user.username
    if assigned_to and assigned_to != UNASSIGNED:
        return assigned_to
    return DEPARTMENT


def cutoff(months: int, now: datetime | None = None) -> str:
    now = now or datetime.now()
    return (now - timedelta(days=round(months * 30.44))).isoformat(timespec="seconds")


def _weight(signed_at: str, now: datetime) -> float:
    try:
        age = (now - datetime.fromisoformat(signed_at)).total_seconds() / 86400
    except ValueError:
        age = 0
    return 0.5 ** (max(age, 0) / HALF_LIFE_DAYS)


# ---------------------------------------------------------------- drafts
@dataclass
class Draft:
    text: str                  # filled, ready to insert
    masked: str                # the pathologist's masked text it came from
    signed_at: str
    signer: str | None
    similarity: float          # 0..1, how alike the source case is (specimen / diagnosis answers)
    typicality: float          # 0..1, share of its sentences in the other similar texts
    basis: int                 # how many similar texts were compared
    unfilled: int = 0
    sentences: list[str] = field(default_factory=list)


def _docs(conn, fld: str, protocol_id: str | None, signer: str | None, since: str):
    sql = f"SELECT id, protocol_id, feats, signer, signed_at, masked FROM wording_docs WHERE {_FIELD_SQL}" \
          " AND signed_at>=?"
    args: list = [fld, fld, since]
    if protocol_id:
        sql += " AND protocol_id=?"
        args.append(protocol_id)
    if signer:
        sql += " AND signer=?"
        args.append(signer)
    return conn.execute(sql, args).fetchall()


def drafts(conn, fld: str, protocol, answers: dict, signer: str | None = None, months: int = 12,
           now: datetime | None = None, limit: int = 5) -> list[Draft]:
    """Proposed texts for this field of this case, best first. From the chosen style (signer; None = department) and
    period, the signed texts of the same protocol whose cases are most alike (specimen or diagnosis answers) are
    compared; the most typical ones – the real texts whose sentences recur most among them, recent ones weighing
    more – are proposed, with the slots filled from this case."""
    now = now or datetime.now()
    rows = _docs(conn, fld, protocol.id, signer, cutoff(months, now))
    if not rows:
        return []
    mine = set(features(protocol, answers, fld))
    sims = {r["id"]: _jaccard(mine, set(json.loads(r["feats"] or "[]"))) for r in rows}
    best = max(sims.values())
    pool = [r for r in rows if sims[r["id"]] >= best - 1e-9] if best > 0 else list(rows)
    weights = {r["id"]: _weight(r["signed_at"], now) for r in pool}
    total = sum(weights.values()) or 1.0
    sents = {r["id"]: sentences(r["masked"]) for r in pool}
    freq: dict[str, float] = {}
    for r in pool:
        for sk in {skeleton(s) for s in sents[r["id"]]}:
            freq[sk] = freq.get(sk, 0.0) + weights[r["id"]]
    scored = []
    for r in pool:
        ss = sents[r["id"]]
        typ = sum(freq[skeleton(s)] for s in ss) / (len(ss) * total) if ss else 0.0
        scored.append((typ, r["signed_at"], r))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    out, seen = [], set()
    for typ, _, r in scored:
        key = skeleton(r["masked"])
        if key in seen:
            continue
        seen.add(key)
        text, missing = fill(r["masked"], protocol, answers)
        out.append(Draft(text=text, masked=r["masked"], signed_at=r["signed_at"], signer=r["signer"],
                         similarity=sims[r["id"]], typicality=typ, basis=len(pool), unfilled=missing,
                         sentences=sents[r["id"]]))
        if len(out) >= limit:
            break
    return out


@dataclass
class Phrase:
    text: str                  # the latest masked wording of this sentence
    counts: dict               # months -> in how many signed texts it was used
    last: str                  # date of the latest use
    signers: int = 1


def phrases(conn, fld: str, protocol_id: str | None, signer: str | None = None, now: datetime | None = None,
            sort_months: int = 12, limit: int = MAX_PHRASES) -> list[Phrase]:
    """„Najčešće formulacije”: the sentences used in the signed texts of the last 24 months, with the number of
    texts that used them in the last 6, 12 and 24 months, most used (in sort_months) first."""
    now = now or datetime.now()
    cuts = {m: cutoff(m, now) for m in PERIODS}
    sql = ("SELECT s.skeleton, s.text, d.signed_at, d.signer, d.id FROM wording_sents s"
           " JOIN wording_docs d ON d.id = s.doc_id WHERE (d.field=? OR d.field LIKE ? || '#%') AND d.signed_at>=?")
    args: list = [fld, fld, cuts[max(PERIODS)]]
    if protocol_id:
        sql += " AND d.protocol_id=?"
        args.append(protocol_id)
    if signer:
        sql += " AND d.signer=?"
        args.append(signer)
    acc: dict[str, dict] = {}
    for sk, text, at, who, doc in conn.execute(sql, args):
        a = acc.setdefault(sk, {"text": text, "last": at, "docs": {m: set() for m in PERIODS}, "who": set()})
        if at > a["last"]:
            a["text"], a["last"] = text, at
        for m in PERIODS:
            if at >= cuts[m]:
                a["docs"][m].add(doc)
        a["who"].add(who)
    out = [Phrase(text=a["text"], counts={m: len(a["docs"][m]) for m in PERIODS}, last=a["last"][:10],
                  signers=len(a["who"])) for a in acc.values()]
    out = [p for p in out if p.counts.get(sort_months, 0) > 0]
    out.sort(key=lambda p: (p.counts.get(sort_months, 0), p.last), reverse=True)
    return out[:limit]


# ---------------------------------------------------------------- filling the slots from this case
def plural(n: int, lemma: str, case: str = "") -> str:
    """Serbian agreement of a count noun: 1, 21 … singular; 2–4, 22–24 … paucal; 5+ and 11–14 genitive plural."""
    sg, acc, pau, gpl = NOUNS[lemma]
    if 11 <= n % 100 <= 14:
        return gpl
    if n % 10 == 1:
        return acc if case == "acc" else sg
    if 2 <= n % 10 <= 4:
        return pau
    return gpl


def _num(v) -> str:
    try:
        f = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return str(v)
    return (f"{f:.2f}".rstrip("0").rstrip(".") if f != int(f) else str(int(f))).replace(".", ",")


def count_cassettes(text: str) -> int | None:
    """Number of cassettes in a cassette key („A1 – tumor; A2–A4 margine; B1”), None when no code is found."""
    seen = set()
    for m in re.finditer(r"\b([A-Z]{1,2})(\d{1,2})(?:\s*[-–]\s*(?:([A-Z]{1,2}))?(\d{1,2}))?\b", text or ""):
        letter, a = m.group(1), int(m.group(2))
        b = int(m.group(4)) if m.group(4) and (m.group(3) in (None, letter)) else a
        for i in range(a, max(a, b) + 1):
            seen.add((letter, i))
    return len(seen) or None


def _answer_num(answers: dict, *ids):
    for i in ids:
        v = answers.get(i)
        if v not in (None, "", []):
            return v
    return None


def _side(answers: dict) -> str | None:
    for k in ("specimen_laterality", "tumor_laterality", "laterality"):
        v = answers.get(k)
        if v in ("left", "right"):
            return v
    return None


_BLANK = {"DIM": "[___ × ___ × ___ {u}]", "MERA": "[___ {u}]", "DUZ": "[___ {u}]", "MASA": "[___ {u}]",
          "N": "[___]", "KASETA": "[___]", "DATUM": "[___]", "BROJ_SLUCAJA": "[___]"}


def fill(masked: str, protocol, answers: dict) -> tuple[str, int]:
    """(text, number of slots left blank). Slots are filled only from this case's answers, and only where the
    value can belong to one place in the text:
      ⟦DIM⟧  the specimen's dimensions (gross_dimensions) – the first dimension slot of the text, unless its
             sentence is about a tumour / lesion / polyp before it (that is a lesion's size, not the specimen's);
      ⟦DUZ⟧  the length of the segment (gross_length), the first one;
      ⟦MASA⟧ the weight (gross_weight / prostate_weight), the first one;
      ⟦CNT⟧  pieces (gross_pieces / fragments) or blocks and cassettes (counted in the cassette key), only when
             the text has exactly one such count, with the noun in the right Serbian form.
    Everything else stays „[___ …]” for the user to fill."""
    answers = answers or {}
    missing = 0
    pieces = _int(_answer_num(answers, "gross_pieces", "fragments"))
    blocks = count_cassettes(answers.get("gross_cassettes") or "")
    dims = (answers.get("gross_dimensions") or "").strip()
    weight = _answer_num(answers, "gross_weight", "prostate_weight")
    length = _answer_num(answers, "gross_length")
    found = [m for m in _SLOT_RE.finditer(masked)]
    n_piece = sum(1 for m in found if m.group(1) == "CNT" and (m.group(2) or "").split(":")[0] in PIECE_NOUNS)
    n_block = sum(1 for m in found if m.group(1) == "CNT" and (m.group(2) or "").split(":")[0] in BLOCK_NOUNS)
    used: set[str] = set()

    def one(m):
        nonlocal missing
        kind, arg = m.group(1), m.group(2) or ""
        parts = arg.split(":")
        unit = parts[0] if parts else ""
        if kind in ("DIM", "DUZ", "MERA"):
            unit = _len_unit(unit)              # a slot learned before v0.57 is offered in mm as well
        if kind == "CNT":
            lemma, case = parts[0], (parts[1] if len(parts) > 1 else "")
            n = pieces if lemma in PIECE_NOUNS and n_piece == 1 else \
                blocks if lemma in BLOCK_NOUNS and n_block == 1 else None
            if n:
                return f"{n} {plural(n, lemma, case)}"
            missing += 1
            return f"[___ {NOUNS[lemma][3]}]"
        if kind == "DIM" and dims and "DIM" not in used:
            used.add("DIM")
            start = max(masked.rfind(".", 0, m.start()), masked.rfind("\n", 0, m.start())) + 1
            before = masked[start:m.start()].lower()
            if not any(w in before for w in _LESION_WORDS):
                return dims if re.search(_UNIT + r"\s*$", dims, re.I) else f"{dims} {unit or 'mm'}"
        elif kind == "DUZ" and length is not None and "DUZ" not in used:
            used.add("DUZ")
            v = float(str(length).replace(",", "."))
            return f"{_num(v)} mm"                  # gross_length is entered in mm (v0.57)
        elif kind == "MASA" and weight is not None and "MASA" not in used:
            used.add("MASA")
            v = float(str(weight).replace(",", "."))
            return f"{_num(v / 1000)} kg" if unit == "kg" else f"{_num(v)} g"
        missing += 1
        return _BLANK.get(kind, "[___]").format(u=unit)
    return _SLOT_RE.sub(one, masked), missing


def _int(v):
    try:
        n = int(float(str(v).replace(",", "."))) if v not in (None, "") else None
    except ValueError:
        return None
    return n if n and n > 0 else None


_OPPOSITE = {"left": ("desn",), "right": ("lev",)}


def side_warning(text: str, answers: dict) -> str | None:
    """A proposal comes from another case: if it names the other side than this case's specimen, say so."""
    side = _side(answers or {})
    if not side:
        return None
    other = [m.group(0) for m in _SIDE_RE.finditer(text or "") if m.group(1).lower() in _OPPOSITE[side]]
    if other:
        return (f"Proverite stranu: slučaj je {'levi' if side == 'left' else 'desni'}, a u predlogu piše "
                f"„{other[0]}”.")
    return None


def fill_sentence(masked: str, protocol, answers: dict) -> str:
    return fill(masked, protocol, answers)[0]


BLANK_MARK = "[___"


def unfilled_fields(protocol, answers: dict) -> list[str]:
    """Labels of the fields in which a „[___ …]” mark from a proposal is still left (the report is not signed so)."""
    out = []
    for fld, item_id in FIELDS.items():
        for pos, num, box in (gross.boxes(answers) if fld == "gross" else [(1, "", answers or {})]):
            v = box.get(item_id)
            if isinstance(v, str) and BLANK_MARK in v:
                out.append(FIELD_LABELS[fld] + (f" ({num})" if pos > 1 and num else ""))
    return out


# ---------------------------------------------------------------- the draft log (stage 3 training data)
def log_draft(conn, case_id: int | None, fld: str, protocol_id: str | None, username: str | None,
              style: str | None, months: int | None, source: str, text: str) -> None:
    """The user inserted a proposal: remember it (masked again, so nothing of the case is kept) until the case is
    signed, when the signed text is added beside it (learn_case)."""
    with conn:
        conn.execute("INSERT INTO wording_log (case_id, field, protocol_id, username, style, months, source, draft,"
                     " created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                     (case_id, fld, protocol_id, username, style or "", months, source, mask(text),
                      datetime.now().isoformat(timespec="seconds")))


def training_rows(conn) -> list[dict]:
    """Signed pairs (draft → signed text, both masked) with the signer, protocol and case features: the shape a
    later fine-tuning run (stage 3) reads. Only rows whose case was signed."""
    rows = conn.execute("SELECT field, protocol_id, signer, feats, source, draft, final, signed_at FROM wording_log"
                        " WHERE final IS NOT NULL ORDER BY signed_at").fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- medical terms (MKB-10 names)
def import_terms(conn, path: str | Path, user=None) -> int:
    """Import the Serbian MKB-10 list (CSV or TXT from data.gov.rs, any column order: the code is the first cell
    that looks like a code, the name the longest other cell). Replaces an earlier import. Returns rows read."""
    from .nt_codes import ICD10_RE
    require_admin(user)
    p = Path(path)
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "cp1250", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t") if text.strip() else csv.excel
    rows = []
    for cells in csv.reader(text.splitlines(), dialect):
        cells = [c.strip() for c in cells if c and c.strip()]
        code = next((c.replace(" ", "") for c in cells if ICD10_RE.match(c.replace(" ", "").rstrip("."))), None)
        names = [c for c in cells if c.replace(" ", "") != code and not ICD10_RE.match(c.replace(" ", ""))]
        if code and names:
            rows.append((code.rstrip("."), max(names, key=len), "MKB-10 (uvoz)"))
    with conn:
        conn.execute("DELETE FROM wording_terms WHERE source='MKB-10 (uvoz)'")
        conn.executemany("INSERT INTO wording_terms (code, term, source) VALUES (?,?,?)", rows)
    return len(rows)


def glossary(conn, protocol, answers: dict, fld: str, limit: int = 40) -> list[str]:
    """Medical terms for this case (level 2 of the plan): the names of the case's MKB-10 codes (imported Serbian
    list first, else the template's own wording) and the labels of the chosen answers."""
    from . import nt_codes
    terms: list[str] = []
    if protocol is not None and nt_codes.applies(protocol):
        for code, label in nt_codes.collect(protocol, answers, "icd10"):
            r = conn.execute("SELECT term FROM wording_terms WHERE code=? LIMIT 1", (code,)).fetchone()
            terms.append(r[0] if r else label)
    if protocol is not None:
        for sec in protocol.sections:
            for it in sec.items:
                for x in _choices(it, answers):
                    opt = it.option(x.split("=", 1)[1])
                    if opt and opt.label and not opt.label.lower().startswith(("drugo", "nije", "ne ")):
                        terms.append(opt.label)
    seen, out = set(), []
    for t in terms:
        k = unicodedata.normalize("NFC", t.strip())
        if k and k.lower() not in seen:
            seen.add(k.lower())
            out.append(k)
    return out[:limit]


def since_label(months: int) -> str:
    return {6: "6 meseci", 12: "12 meseci", 24: "24 meseca"}.get(months, f"{months} meseci")

