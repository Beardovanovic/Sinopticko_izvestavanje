"""Drugo mišljenje: a second look inside the department (coordinator's design of 10 Dec 2026).

- On an unsigned case the pathologist who owns it (or the Administrator) asks a colleague for a second look
  („Traži drugo mišljenje…”): a colleague of the pathologist level, the kind („Konsultacija” or „Obavezno drugo
  čitanje”) and an optional question (`second_looks`, one row per request).
- The colleague has the list „Za drugo mišljenje” with the number of open requests on the toolbar. From it the case
  is seen read only (the saved report text, its photos and scanned slides) for as long as the request is open or
  answered, even though the case is not the colleague's: this is the only widening of case access (may_look).
- The colleague answers „Saglasan”, „Delimično saglasan” or „Nisam saglasan” with a comment (required unless
  „Saglasan”). The requester sees the answer in a strip on the case and may add a closing note on how a
  disagreement was settled. A request is withdrawn only before it is answered.
- Required double sign-out: the Administrator's rule list (`second_look_rules`: a protocol group – the organ system
  of the protocol picker – or one protocol, optionally one choice item and its value), empty by default, nothing
  built in. When a rule matches a case without an answered „Obavezno drugo čitanje”, the signature shows a warning
  passed by typing a reason (`second_look_passes`); the Administrator may make it a block (MODE_KEY).
- The report: nothing is printed by default. With PRINT_KEY on, an unsigned case with an answered request shows the
  line „Slučaj je pregledao i drugi patolog: …”; the requests whose names went into the signed text are marked
  (`on_report`) at the signature, so a signed report never changes, whatever is answered or set later.
- The Administrator's list „Druga mišljenja…”: every request of a period, Excel export. No charts, no statistics.
- Residents are not asked and do not ask; other levels do not see it (permission „second_look”). No patient names
  or admission numbers anywhere: the PH number and the hospital patient ID only.

The tables are made at every start with CREATE TABLE IF NOT EXISTS (no schema number of their own); live.py counts
the changes of `second_looks` in the area „cases”. Every step writes a row of the case's audit log. No Qt here: the
windows are in sinoptik/ui/second_look.py.
"""
from __future__ import annotations

from datetime import date, datetime

from . import audit_store
from . import xlsx_out

TITLE = "Drugo mišljenje"
ASK = "Traži drugo mišljenje…"
INBOX = "Za drugo mišljenje"
ADMIN = "Druga mišljenja…"
RULES = "Obavezno drugo čitanje – pravila…"
PERM = "second_look"                 # auth.PERMISSIONS: admin, pathologist

CONSULT, REQUIRED = "consult", "required"
KINDS = {CONSULT: "Konsultacija", REQUIRED: "Obavezno drugo čitanje"}
AGREE, PARTIAL, DISAGREE = "agree", "partial", "disagree"
AGREEMENTS = {AGREE: "Saglasan", PARTIAL: "Delimično saglasan", DISAGREE: "Nisam saglasan"}
OPEN, ANSWERED, WITHDRAWN = "open", "answered", "withdrawn"
STATUSES = {OPEN: "čeka odgovor", ANSWERED: "odgovoreno", WITHDRAWN: "povučeno"}

MODE_KEY = "second_look_mode"        # settings: "warn" (default) | "block"
WARN, BLOCK = "warn", "block"
PRINT_KEY = "second_look_print"      # settings: "1" = the line on the report (default off)
REPORT_LINE = "Slučaj je pregledao i drugi patolog"
REVIEWER_ROLE = "pathologist"        # only colleagues of the pathologist level are asked

MAX_QUESTION = 1000
MAX_COMMENT = 2000
MAX_NOTE = 2000
MAX_REASON = 500
MIN_REASON = 5

SCHEMA = """
CREATE TABLE IF NOT EXISTS second_looks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id         INTEGER NOT NULL,
    kind            TEXT NOT NULL,              -- consult | required
    requested_by    TEXT,
    requested_name  TEXT,                       -- the names as they were then
    requested_at    TEXT NOT NULL,
    reviewer        TEXT NOT NULL,
    reviewer_name   TEXT,
    question        TEXT,
    status          TEXT NOT NULL DEFAULT 'open',   -- open | answered | withdrawn
    agreement       TEXT,                       -- agree | partial | disagree
    comment         TEXT,
    answered_at     TEXT,
    closing_note    TEXT,
    closed_by       TEXT,
    closed_name     TEXT,
    closed_at       TEXT,
    withdrawn_by    TEXT,
    withdrawn_at    TEXT,
    on_report       INTEGER NOT NULL DEFAULT 0  -- the name went into the signed report text
);
CREATE INDEX IF NOT EXISTS idx_second_look_case ON second_looks(case_id);
CREATE INDEX IF NOT EXISTS idx_second_look_reviewer ON second_looks(reviewer, status);
CREATE TABLE IF NOT EXISTS second_look_rules (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    category    TEXT,                           -- a protocol group (Protocol.category) ...
    protocol_id TEXT,                           -- ... or one protocol
    item_id     TEXT,                           -- optionally one choice item of that protocol
    option_id   TEXT,                           -- ... and its value
    label       TEXT,                           -- how the Administrator saw it when adding (for the list)
    created_by  TEXT,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS second_look_passes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL,
    rules       TEXT,                           -- the rules that matched, as they read
    reason      TEXT NOT NULL,
    by_user     TEXT,
    by_name     TEXT,
    at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_second_look_pass_case ON second_look_passes(case_id);
"""


class SecondLookError(ValueError):
    """What the window must tell the user as it is."""


def create(conn) -> None:
    """The three tables (CaseDB.upgrade, at every start, before live.create)."""
    conn.executescript(SCHEMA)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def fmt_date(iso: str | None) -> str:
    """'2026-12-10T11:05:00' -> '10.12.2026.'"""
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}." if iso and len(iso) >= 10 else (iso or "")


def fmt_time(iso: str | None) -> str:
    """'2026-12-10T11:05:00' -> '10.12.2026. 11:05'"""
    return f"{fmt_date(iso)} {iso[11:16]}".strip() if iso and len(iso) >= 16 else fmt_date(iso)


def _text(text, limit: int) -> str:
    lines = [ln.rstrip() for ln in str(text or "").replace("\r\n", "\n").split("\n")]
    return "\n".join(lines).strip()[:limit]


def _one_line(text, limit: int = 200) -> str:
    return " ".join(str(text or "").split())[:limit]


def _uname(user) -> str | None:
    return user.username if user is not None else None


def _display(user) -> str | None:
    return user.display if user is not None else None


# ---------------------------------------------------------------- who may
def may_use(user) -> bool:
    """Sees the feature at all: the pathologist and the Administrator (no users at all: tests, everything)."""
    return user is None or user.can(PERM)


def may_manage(user) -> bool:
    return user is None or user.can("manage")


def _owner(user, case: dict) -> bool:
    if user is None or user.can("see_all"):
        return True
    from .auth import sees_case
    return sees_case(user, case)


def may_request(user, case: dict | None) -> bool:
    """Asks for a second look on this case: the pathologist who owns it or the Administrator, while unsigned."""
    return (case is not None and may_use(user) and case.get("status") != "final" and _owner(user, case))


def _need(ok: bool, what: str) -> None:
    if not ok:
        raise SecondLookError(what)


def _audit(conn, case_id: int, action: str, text: str, user) -> None:
    conn.execute("INSERT INTO audit (case_id, at, action, snapshot, user) VALUES (?,?,?,?,?)",
                 (case_id, _now(), action, audit_store.pack(text), _uname(user)))


def _case(conn, case_id: int) -> dict | None:
    r = conn.execute("SELECT id, case_number, patient_id, protocol_id, status, created_by, prepared_by, finalized_by,"
                     " assigned_to FROM cases WHERE id=?", (case_id,)).fetchone()
    return dict(r) if r else None


def _users(conn):
    """The user list on this connection without Users.__init__ (its CREATE script would commit an open
    transaction of the caller)."""
    from .auth import Users
    store = Users.__new__(Users)
    store.conn = conn
    return store


# ---------------------------------------------------------------- requests
def _owners(case: dict | None) -> set:
    from .auth import OWNER_COLUMNS
    return {case.get(k) for k in OWNER_COLUMNS if case and case.get(k)}


def reviewers(conn, case_id: int | None, user) -> list:
    """The colleagues who may be asked: active users of the pathologist level, not the one who asks and none of the
    case's own users (who see it anyway). Residents and other levels are never offered."""
    case = _case(conn, case_id) if case_id is not None else None
    skip = {_uname(user), *_owners(case)}
    return [u for u in _users(conn).all() if u.active and u.role == REVIEWER_ROLE and u.username not in skip]


def get(conn, rid: int) -> dict | None:
    r = conn.execute("SELECT s.*, c.case_number, c.patient_id, c.protocol_id, c.status AS case_status"
                     " FROM second_looks s LEFT JOIN cases c ON c.id = s.case_id WHERE s.id=?", (rid,)).fetchone()
    return dict(r) if r else None


def request(conn, case_id: int, reviewer: str, kind: str, question: str = "", user=None) -> int:
    """A new request; returns its id."""
    _need(kind in KINDS, "Izaberite vrstu: konsultacija ili obavezno drugo čitanje.")
    question = _text(question, MAX_QUESTION + 1)
    _need(len(question) <= MAX_QUESTION, f"Pitanje može imati najviše {MAX_QUESTION} znakova.")
    with conn:
        case = _case(conn, case_id)
        _need(case is not None, "Slučaj ne postoji. Sačuvajte slučaj pre zahteva za drugo mišljenje.")
        _need(case["status"] != "final", "Slučaj je potpisan – drugo mišljenje se traži pre potpisa.")
        _need(may_request(user, case), "Drugo mišljenje traži patolog kome je slučaj dodeljen (ili administrator).")
        rev = _users(conn).get(reviewer or "")
        _need(rev is not None and rev.active and rev.role == REVIEWER_ROLE,
              "Drugo mišljenje se traži od kolege sa nivoom patologa.")
        _need(rev.username != _uname(user) and rev.username not in _owners(case),
              "Izaberite drugog patologa (ne onog čiji je slučaj).")
        dup = conn.execute("SELECT 1 FROM second_looks WHERE case_id=? AND reviewer=? AND status=?",
                           (case_id, rev.username, OPEN)).fetchone()
        _need(dup is None, f"Zahtev kolegi {rev.display} za ovaj slučaj već čeka odgovor.")
        cur = conn.execute(
            "INSERT INTO second_looks (case_id, kind, requested_by, requested_name, requested_at, reviewer,"
            " reviewer_name, question) VALUES (?,?,?,?,?,?,?,?)",
            (case_id, kind, _uname(user), _display(user), _now(), rev.username, rev.display, question or None))
        _audit(conn, case_id, "drugo mišljenje: zahtev",
               f"{KINDS[kind]} – {rev.display}" + (f" – {question}" if question else ""), user)
    return cur.lastrowid


def _may_handle(user, s: dict, conn) -> bool:
    """The requester, the case's owner or the Administrator: withdraws, writes the closing note."""
    if user is None or user.can("manage") or s.get("requested_by") == user.username:
        return True
    case = _case(conn, s["case_id"])
    return case is not None and may_use(user) and _owner(user, case)


def withdraw(conn, rid: int, user=None) -> None:
    with conn:
        s = get(conn, rid)
        _need(s is not None, "Zahtev ne postoji.")
        _need(s["status"] == OPEN, "Odgovoreni zahtev se ne povlači." if s["status"] == ANSWERED
              else "Zahtev je već povučen.")
        _need(_may_handle(user, s, conn), "Zahtev povlači onaj ko ga je poslao (ili administrator).")
        conn.execute("UPDATE second_looks SET status=?, withdrawn_by=?, withdrawn_at=? WHERE id=? AND status=?",
                     (WITHDRAWN, _uname(user), _now(), rid, OPEN))
        _audit(conn, s["case_id"], "drugo mišljenje: povučeno", f"{KINDS.get(s['kind'], s['kind'])} – "
               f"{s.get('reviewer_name') or s['reviewer']}", user)


def answer(conn, rid: int, agreement: str, comment: str = "", user=None) -> None:
    """The colleague's answer, once."""
    _need(agreement in AGREEMENTS, "Izaberite: saglasan, delimično saglasan ili nisam saglasan.")
    comment = _text(comment, MAX_COMMENT + 1)
    _need(len(comment) <= MAX_COMMENT, f"Komentar može imati najviše {MAX_COMMENT} znakova.")
    _need(bool(comment) or agreement == AGREE, "Upišite komentar (obavezan ako niste potpuno saglasni).")
    with conn:
        s = get(conn, rid)
        _need(s is not None, "Zahtev ne postoji.")
        _need(user is None or s["reviewer"] == user.username, "Na zahtev odgovara kolega kome je upućen.")
        _need(s["status"] != WITHDRAWN, "Zahtev je povučen.")
        _need(s["status"] == OPEN, "Na zahtev je već odgovoreno.")
        conn.execute("UPDATE second_looks SET status=?, agreement=?, comment=?, answered_at=? WHERE id=? AND status=?",
                     (ANSWERED, agreement, comment or None, _now(), rid, OPEN))
        _audit(conn, s["case_id"], "drugo mišljenje: odgovor",
               f"{s.get('reviewer_name') or s['reviewer']}: {AGREEMENTS[agreement]}"
               + (f" – {comment}" if comment else ""), user)


def set_closing_note(conn, rid: int, note: str, user=None) -> None:
    """How a disagreement was settled (any answered request; an empty note clears it)."""
    note = _text(note, MAX_NOTE + 1)
    _need(len(note) <= MAX_NOTE, f"Završna napomena može imati najviše {MAX_NOTE} znakova.")
    with conn:
        s = get(conn, rid)
        _need(s is not None, "Zahtev ne postoji.")
        _need(s["status"] == ANSWERED, "Završna napomena se piše posle odgovora kolege.")
        _need(_may_handle(user, s, conn), "Završnu napomenu piše onaj ko je tražio drugo mišljenje "
                                          "(ili administrator).")
        conn.execute("UPDATE second_looks SET closing_note=?, closed_by=?, closed_name=?, closed_at=? WHERE id=?",
                     (note or None, _uname(user) if note else None, _display(user) if note else None,
                      _now() if note else None, rid))
        _audit(conn, s["case_id"], "drugo mišljenje: završna napomena" if note
               else "drugo mišljenje: završna napomena obrisana", note or "", user)


def case_requests(conn, case_id: int, include_withdrawn: bool = False) -> list[dict]:
    """The requests of a case, oldest first (the strip shows the open and the answered ones)."""
    sql = "SELECT * FROM second_looks WHERE case_id=?" + ("" if include_withdrawn else " AND status != 'withdrawn'")
    return [dict(r) for r in conn.execute(sql + " ORDER BY requested_at, id", (case_id,))]


def inbox(conn, username: str) -> list[dict]:
    """„Za drugo mišljenje”: the requests to the user that are open or answered, open first, newest first."""
    return [dict(r) for r in conn.execute(
        "SELECT s.*, c.case_number, c.patient_id, c.protocol_id, c.status AS case_status FROM second_looks s"
        " JOIN cases c ON c.id = s.case_id WHERE s.reviewer=? AND s.status IN ('open', 'answered')"
        " ORDER BY s.status != 'open', COALESCE(s.answered_at, s.requested_at) DESC, s.id DESC", (username,))]


def open_count(conn, username: str | None) -> int:
    if not username:
        return 0
    return conn.execute("SELECT COUNT(*) FROM second_looks s JOIN cases c ON c.id = s.case_id"
                        " WHERE s.reviewer=? AND s.status='open'", (username,)).fetchone()[0]


def may_look(conn, user, rid: int) -> bool:
    """Whether the user may see the request's case read only: he is the colleague asked and the request is open or
    answered (the only widening of case access). The case's own users see it anyway."""
    s = get(conn, rid)
    if s is None or s["status"] == WITHDRAWN or s.get("case_number") is None:
        return False
    return user is None or (may_use(user) and s["reviewer"] == user.username)


def look(conn, rid: int, user=None) -> dict:
    """The request with its case for the read-only view (checks may_look)."""
    _need(may_look(conn, user, rid), "Slučaj vidi samo kolega kome je upućen zahtev, dok zahtev nije povučen.")
    s = get(conn, rid)
    r = conn.execute("SELECT report_text, pathologist FROM cases WHERE id=?", (s["case_id"],)).fetchone()
    s["report_text"] = (r[0] if r else "") or ""
    s["pathologist"] = (r[1] if r else "") or ""
    return s


def request_line(s: dict) -> str:
    """One request as the strip and the lists read it."""
    who = s.get("reviewer_name") or s.get("reviewer") or ""
    head = f"{KINDS.get(s['kind'], s['kind'])} – {who}, {fmt_date(s.get('requested_at'))}"
    if s.get("status") == ANSWERED:
        line = f"{head}: {AGREEMENTS.get(s.get('agreement'), '')}"
        if s.get("comment"):
            line += f" – {_one_line(s['comment'], 300)}"
        if s.get("closing_note"):
            line += f" · Završna napomena: {_one_line(s['closing_note'], 300)}"
        return line
    return f"{head}: {STATUSES.get(s.get('status'), s.get('status') or '')}"


# ---------------------------------------------------------------- required double sign-out
def rules(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM second_look_rules ORDER BY id")]


def rule_label(rule: dict, protocols: dict | None = None) -> str:
    """„Dojka (sve)” / „Invazivni karcinom dojke – Histološki tip = Lobularni”."""
    if rule.get("protocol_id"):
        p = (protocols or {}).get(rule["protocol_id"])
        head = p.title if p else rule["protocol_id"]
        if rule.get("item_id") and p is not None:
            try:
                it = p.item(rule["item_id"])
            except KeyError:
                it = None
            if it is not None:
                opt = it.option(rule.get("option_id") or "")
                return f"{head} – {it.label} = {opt.label if opt else rule.get('option_id')}"
        if rule.get("item_id"):
            return rule.get("label") or f"{head} – {rule['item_id']} = {rule.get('option_id')}"
        return f"{head} (svi slučajevi)"
    return f"{rule.get('category') or '?'} (sve vrste protokola)"


def add_rule(conn, category: str | None = None, protocol_id: str | None = None, item_id: str | None = None,
             option_id: str | None = None, protocols: dict | None = None, user=None) -> int:
    _need(may_manage(user), "Pravila za obavezno drugo čitanje unosi administrator.")
    category = _one_line(category) or None
    protocol_id = _one_line(protocol_id) or None
    item_id = _one_line(item_id) or None
    option_id = _one_line(option_id) or None
    _need(bool(category) != bool(protocol_id), "Izaberite grupu protokola ili jedan protokol.")
    _need(not (item_id or option_id) or (protocol_id and item_id and option_id),
          "Vrednost polja se bira uz jedan protokol (polje i vrednost).")
    if protocols is not None and protocol_id:
        p = protocols.get(protocol_id)
        _need(p is not None, "Protokol ne postoji.")
        if item_id:
            try:
                it = p.item(item_id)
            except KeyError:
                it = None
            _need(it is not None and it.option(option_id) is not None, "Polje ili vrednost ne postoji u protokolu.")
    rule = {"category": category, "protocol_id": protocol_id, "item_id": item_id, "option_id": option_id}
    label = rule_label(rule, protocols)
    with conn:
        same = conn.execute("SELECT 1 FROM second_look_rules WHERE category IS ? AND protocol_id IS ? AND item_id IS ?"
                            " AND option_id IS ?", (category, protocol_id, item_id, option_id)).fetchone()
        _need(same is None, "Isto pravilo već postoji.")
        cur = conn.execute("INSERT INTO second_look_rules (category, protocol_id, item_id, option_id, label, created_by,"
                           " created_at) VALUES (?,?,?,?,?,?,?)",
                           (category, protocol_id, item_id, option_id, label, _uname(user), _now()))
    return cur.lastrowid


def remove_rule(conn, rule_id: int, user=None) -> None:
    _need(may_manage(user), "Pravila za obavezno drugo čitanje menja administrator.")
    with conn:
        conn.execute("DELETE FROM second_look_rules WHERE id=?", (rule_id,))


def _value_matches(answers: dict, item_id: str, option_id: str) -> bool:
    v = (answers or {}).get(item_id)
    if isinstance(v, (list, tuple, set)):
        return option_id in v
    return v == option_id


def matching_rules(conn, protocol, answers: dict) -> list[dict]:
    """The rules that ask for a required second reading of a case of this protocol with these answers."""
    out = []
    for r in rules(conn):
        if r.get("protocol_id"):
            if r["protocol_id"] != protocol.id:
                continue
            if r.get("item_id") and not _value_matches(answers, r["item_id"], r.get("option_id")):
                continue
        elif r.get("category") != getattr(protocol, "category", None):
            continue
        out.append(r)
    return out


def has_required_answer(conn, case_id: int | None) -> bool:
    if case_id is None:
        return False
    return conn.execute("SELECT 1 FROM second_looks WHERE case_id=? AND kind=? AND status=?",
                        (case_id, REQUIRED, ANSWERED)).fetchone() is not None


def sign_need(conn, case_id: int | None, protocol, answers: dict) -> list[dict]:
    """The matching rules when the case has no answered „Obavezno drugo čitanje” (empty: nothing to say)."""
    found = matching_rules(conn, protocol, answers)
    if not found or has_required_answer(conn, case_id):
        return []
    return found


def mode(db_or_conn) -> str:
    v = _setting(db_or_conn, MODE_KEY)
    return BLOCK if v == BLOCK else WARN


def prints(db_or_conn) -> bool:
    return _setting(db_or_conn, PRINT_KEY) == "1"


def _setting(db_or_conn, key: str):
    conn = getattr(db_or_conn, "conn", db_or_conn)
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else None


def set_settings(conn, block: bool | None = None, print_line: bool | None = None, user=None) -> None:
    _need(may_manage(user), "Ovo podešava administrator.")
    with conn:
        if block is not None:
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (MODE_KEY, BLOCK if block else WARN))
        if print_line is not None:
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)",
                         (PRINT_KEY, "1" if print_line else "0"))


def record_pass(conn, case_id: int, found: list[dict], reason: str, protocols: dict | None = None, user=None) -> int:
    """Signed without the required second reading: the typed reason (the window asks before the signature)."""
    reason = _one_line(reason, MAX_REASON + 1)
    _need(len(reason) >= MIN_REASON, "Upišite razlog (bar nekoliko reči).")
    _need(len(reason) <= MAX_REASON, f"Razlog može imati najviše {MAX_REASON} znakova.")
    text = "; ".join(rule_label(r, protocols) for r in found)
    with conn:
        cur = conn.execute("INSERT INTO second_look_passes (case_id, rules, reason, by_user, by_name, at)"
                           " VALUES (?,?,?,?,?,?)", (case_id, text, reason, _uname(user), _display(user), _now()))
        _audit(conn, case_id, "drugo mišljenje: potpis bez obaveznog drugog čitanja", f"{text} – {reason}", user)
    return cur.lastrowid


# ---------------------------------------------------------------- the line on the report
def report_line(conn, case_id: int | None, status: str | None, print_on: bool | None = None) -> str | None:
    """„Slučaj je pregledao i drugi patolog: dr …” or None. A signed case: only the requests marked at its signature
    (so the signed text never changes); an unsigned case: the answered requests while PRINT_KEY is on."""
    if case_id is None:
        return None
    if status == "final":
        rows = conn.execute("SELECT DISTINCT reviewer_name, reviewer FROM second_looks WHERE case_id=? AND on_report=1"
                            " ORDER BY answered_at, id", (case_id,)).fetchall()
    else:
        if not (prints(conn) if print_on is None else print_on):
            return None
        rows = conn.execute("SELECT DISTINCT reviewer_name, reviewer FROM second_looks WHERE case_id=? AND status=?"
                            " ORDER BY answered_at, id", (case_id, ANSWERED)).fetchall()
    names = []
    for r in rows:
        n = r[0] or r[1]
        if n and n not in names:
            names.append(n)
    return f"{REPORT_LINE}: {', '.join(names)}." if names else None


def mark_signed(conn, case_id: int, printed: bool) -> None:
    """After a signature: the requests whose names the signed text carries (none when the line was off)."""
    with conn:
        conn.execute("UPDATE second_looks SET on_report=0 WHERE case_id=?", (case_id,))
        if printed:
            conn.execute("UPDATE second_looks SET on_report=1 WHERE case_id=? AND status=?", (case_id, ANSWERED))


# ---------------------------------------------------------------- the Administrator's list
HEADER = ["Datum zahteva", "Broj slučaja", "ID pacijenta", "Vrsta", "Traži", "Drugi patolog", "Pitanje", "Stanje",
          "Saglasnost", "Komentar", "Datum odgovora", "Završna napomena"]
PASS_HEADER = ["Datum", "Broj slučaja", "ID pacijenta", "Pravilo", "Razlog", "Potpisao"]


def _check_range(date_from: str, date_to: str) -> tuple[str, str]:
    try:
        a, b = date.fromisoformat(str(date_from)[:10]), date.fromisoformat(str(date_to)[:10])
    except ValueError:
        raise SecondLookError("Datum nije ispravan.") from None
    if a > b:
        a, b = b, a
    return a.isoformat(), b.isoformat()


def period(conn, date_from: str, date_to: str, user=None) -> list[dict]:
    """Every request asked between the two dates (inclusive), newest first."""
    _need(may_manage(user), "Spisak drugih mišljenja vidi administrator.")
    a, b = _check_range(date_from, date_to)
    return [dict(r) for r in conn.execute(
        "SELECT s.*, c.case_number, c.patient_id FROM second_looks s LEFT JOIN cases c ON c.id = s.case_id"
        " WHERE substr(s.requested_at, 1, 10) BETWEEN ? AND ? ORDER BY s.requested_at DESC, s.id DESC", (a, b))]


def passes(conn, date_from: str, date_to: str, user=None) -> list[dict]:
    _need(may_manage(user), "Spisak drugih mišljenja vidi administrator.")
    a, b = _check_range(date_from, date_to)
    return [dict(r) for r in conn.execute(
        "SELECT p.*, c.case_number, c.patient_id FROM second_look_passes p LEFT JOIN cases c ON c.id = p.case_id"
        " WHERE substr(p.at, 1, 10) BETWEEN ? AND ? ORDER BY p.at DESC, p.id DESC", (a, b))]


def table_rows(recs: list[dict]) -> list[list[str]]:
    return [[fmt_time(r.get("requested_at")), r.get("case_number") or "", r.get("patient_id") or "",
             KINDS.get(r.get("kind"), r.get("kind") or ""), r.get("requested_name") or r.get("requested_by") or "",
             r.get("reviewer_name") or r.get("reviewer") or "", r.get("question") or "",
             STATUSES.get(r.get("status"), r.get("status") or ""), AGREEMENTS.get(r.get("agreement"), ""),
             r.get("comment") or "", fmt_time(r.get("answered_at")), r.get("closing_note") or ""] for r in recs]


def pass_rows(recs: list[dict]) -> list[list[str]]:
    return [[fmt_time(r.get("at")), r.get("case_number") or "", r.get("patient_id") or "", r.get("rules") or "",
             r.get("reason") or "", r.get("by_name") or r.get("by_user") or ""] for r in recs]


def to_xlsx(path, recs: list[dict], pass_recs: list[dict] | None = None) -> None:
    """The requests on the first sheet; the signatures without a required second reading on the second."""
    from .search_export import to_xlsx as write
    write(path, HEADER, table_rows(recs), title="Druga mišljenja")
    if pass_recs is None:
        return
    from openpyxl import load_workbook
    from openpyxl.styles import Font
    wb = load_workbook(path)
    ws = wb.create_sheet("Bez obaveznog čitanja")
    xlsx_out.append(ws, PASS_HEADER)
    for c in ws[1]:
        c.font = Font(bold=True)
    for row in pass_rows(pass_recs):
        xlsx_out.append(ws, row)
    ws.freeze_panes = "A2"
    xlsx_out.save(wb, path)
