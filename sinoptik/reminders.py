"""„Podsetnici” – reminders of further analyses driven by the diagnosis (part 2, coordinator's design of 2 Dec 2026).

The rules ship in sinoptik/data/podsetnici.json: each has an id, a name, one or more triggers (a protocol and
conditions on the option ids of its answers, all of which must hold), what it suggests (an antibody panel of the
table `ab_panels`, or a laboratory analysis found by part of its name, or an antibody), its strength and source, and
whether it is on. The Administrator switches each rule on or off for the department (settings OFF_KEY); the panels
(MMR = MLH1, PMS2, MSH2, MSH6 and so on) are his to edit too.

While the pathologist fills the form the window asks `states` which rules the answers trigger. Before a reminder is
shown, the laboratory orders of this case and of the patient's other cases (same hospital patient ID) are looked at:

- an order of this case that holds what the rule suggests means it was ordered („Naručeno”, with the order's id kept
  in `case_reminders.order_id` – the order carries the rule that way, the laboratory's tables are not changed);
- an order of another case of the patient means it was done before: the reminder says „već urađeno na <PH broj>”.

Both count as answered. Otherwise the pathologist answers in the strip: „Naruči” (fills the order strip, the order
itself is sent there as usual – a resident's becomes a proposal), „Već urađeno” or „Nije potrebno” (short reason).
Unanswered reminders are listed at sign-out as a warning; they never block.

`case_reminders`: one row per case and rule – when it was first shown, the outcome, the reason, who and when. Both
tables are made at every start with CREATE TABLE IF NOT EXISTS (no schema number of their own). No Qt here.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from . import audit_store, numbering, storage

DATA_FILE = Path(__file__).with_name("data") / "podsetnici.json"
OFF_KEY = "podsetnici_iskljuceni"        # settings: ids of the rules the Administrator switched off, comma separated
ON_KEY = "podsetnici_ukljuceni"          # settings: ids of rules shipped off („ukljuceno”: false) he switched on
SEEDED_KEY = "ab_panels_seeded"          # settings: the starting panels were written once
SEEDED_KEY_2 = "ab_panels_seeded_2"      # settings: the panels of the second group of rules were written once
OUTCOMES = {"naruceno": "Naručeno", "vec_uradjeno": "Već urađeno", "nije_potrebno": "Nije potrebno"}
CLOSED_STATUSES = ("cancelled", "rejected", "impossible")
MAX_REASON = 200
SEED_PANELS = (
    ("MMR", ("MLH1", "PMS2", "MSH2", "MSH6")),
    ("Dojka", ("ER", "PR", "HER2", "Ki-67")),
    ("Endometrijum", ("MLH1", "PMS2", "MSH2", "MSH6", "p53", "ER")),
    ("HER2", ("HER2",)),
    ("p16", ("p16",)),
)
SEED_PANELS_2 = (                        # the second group of rules (shipped off); added once, also to older bases
    ("ER", ("ER",)),
    ("PD-L1", ("PD-L1",)),
    ("ALK i ROS1", ("ALK", "ROS1")),
    ("Želudac MMR i PD-L1", ("MLH1", "PMS2", "MSH2", "MSH6", "PD-L1")),
    ("BRAF V600E", ("BRAF V600E",)),
    ("Ki-67", ("Ki-67",)),
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS ab_panels (
    name        TEXT PRIMARY KEY COLLATE NOCASE,
    antibodies  TEXT NOT NULL,              -- names, one per line, as in the antibody list
    sort        INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS case_reminders (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id   INTEGER NOT NULL,
    rule_id   TEXT NOT NULL,
    shown_at  TEXT NOT NULL,
    outcome   TEXT,                         -- naruceno | vec_uradjeno | nije_potrebno; NULL = not answered
    reason    TEXT,
    found_on  TEXT,                         -- PH number of the order that answered it
    order_id  INTEGER,                      -- the order of this case that holds what the rule suggests
    by_user   TEXT,
    by_name   TEXT,
    at        TEXT,
    UNIQUE (case_id, rule_id)
);
CREATE INDEX IF NOT EXISTS idx_case_reminders_case ON case_reminders(case_id);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def create(conn) -> None:
    """The two tables and, once, the starting panels (CaseDB.upgrade, at every start)."""
    conn.executescript(SCHEMA)
    if _setting(conn, SEEDED_KEY) is None:
        with conn:
            for i, (name, abs_) in enumerate(SEED_PANELS):
                conn.execute("INSERT OR IGNORE INTO ab_panels (name, antibodies, sort) VALUES (?,?,?)",
                             (name, "\n".join(abs_), i))
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (SEEDED_KEY, "1"))
    if _setting(conn, SEEDED_KEY_2) is None:
        with conn:
            for i, (name, abs_) in enumerate(SEED_PANELS_2, start=len(SEED_PANELS)):
                conn.execute("INSERT OR IGNORE INTO ab_panels (name, antibodies, sort) VALUES (?,?,?)",
                             (name, "\n".join(abs_), i))
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (SEEDED_KEY_2, "1"))


def _setting(conn, key: str) -> str | None:
    try:
        r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    except storage.Errors:
        return None
    return r[0] if r else None


def fold(name: str) -> str:
    """Antibody names compared without case, spaces and signs: „Ki-67” = „ki67”, „HER-2/neu” = „HER2”."""
    key = re.sub(r"[^0-9a-z]", "", (name or "").lower())
    return {"her2neu": "her2", "cerbb2": "her2"}.get(key, key)


# ---------------------------------------------------------------- rules
_cache: dict = {}


def load_rules(path: Path | None = None) -> list[dict]:
    """The shipped rules ([] when the file is missing or broken)."""
    path = Path(path or DATA_FILE)
    if path not in _cache:
        try:
            _cache[path] = json.loads(path.read_text(encoding="utf-8")).get("pravila") or []
        except (OSError, ValueError):
            _cache[path] = []
    return _cache[path]


def rule(rule_id: str, rules: list[dict] | None = None) -> dict | None:
    return next((r for r in (rules if rules is not None else load_rules()) if r["id"] == rule_id), None)


def _ids(conn, key: str) -> set[str]:
    return {x for x in (_setting(conn, key) or "").split(",") if x}


def switched_off(conn) -> set[str]:
    return _ids(conn, OFF_KEY)


def switched_on(conn) -> set[str]:
    return _ids(conn, ON_KEY)


def set_rule_on(conn, rule_id: str, on: bool) -> None:
    """The Administrator's switch; it wins over the rule's shipped state („ukljuceno”)."""
    off, on_ = switched_off(conn), switched_on(conn)
    (off.discard, off.add)[not on](rule_id)
    (on_.discard, on_.add)[bool(on)](rule_id)
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (OFF_KEY, ",".join(sorted(off))))
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (ON_KEY, ",".join(sorted(on_))))


def is_on(conn, r: dict) -> bool:
    if r["id"] in switched_off(conn):
        return False
    return r["id"] in switched_on(conn) or bool(r.get("ukljuceno", True))


def selected(answers: dict, item_id: str) -> list[str]:
    v = (answers or {}).get(item_id)
    return [x for x in (v if isinstance(v, list) else [v]) if isinstance(x, str) and x]


def _holds(cond: dict, answers: dict) -> bool:
    sel = selected(answers, cond["stavka"])
    if not sel and not cond.get("i_bez_odgovora"):
        return False
    if "bilo_koja" in cond and not set(sel) & set(cond["bilo_koja"]):
        return False
    return not set(sel) & set(cond.get("nijedna") or ())


def triggered(protocol_id: str, answers: dict, rules: list[dict] | None = None) -> list[dict]:
    """The rules the answers trigger (whether on or off)."""
    out = []
    for r in rules if rules is not None else load_rules():
        for t in r.get("okidaci") or ():
            if t.get("protokol") == protocol_id and all(_holds(c, answers) for c in t.get("uslovi") or ()):
                out.append(r)
                break
    return out


def suggestion(conn, r: dict) -> str:
    """What the strip names: „MMR (MLH1, PMS2, MSH2, MSH6)” or the rule's own name."""
    if r.get("panel"):
        names = panel_antibodies(conn, r["panel"])
        return f"{r['panel']} ({', '.join(names)})" if names else r.get("naziv") or r["panel"]
    return r.get("naziv") or r["id"]


# ---------------------------------------------------------------- panels
def panels(conn) -> list[dict]:
    return [{"name": r[0], "antibodies": [x for x in r[1].splitlines() if x.strip()]}
            for r in conn.execute("SELECT name, antibodies FROM ab_panels ORDER BY sort, name")]


def panel_antibodies(conn, name: str) -> list[str]:
    r = conn.execute("SELECT antibodies FROM ab_panels WHERE name=?", (name,)).fetchone()
    return [x.strip() for x in r[0].splitlines() if x.strip()] if r else []


def save_panel(conn, name: str, antibodies, old_name: str | None = None) -> None:
    name = " ".join(str(name or "").split())
    names = [" ".join(str(x).split()) for x in antibodies if str(x).strip()]
    if not name:
        raise ValueError("Upišite ime panela.")
    if not names:
        raise ValueError("Panel treba da ima bar jedno antitelo.")
    with numbering.write_lock(conn):           # fix group 7: name check and place in the list under the lock
        if old_name and old_name.lower() != name.lower():
            if conn.execute("SELECT 1 FROM ab_panels WHERE name=?", (name,)).fetchone():
                raise ValueError(f"Panel „{name}” već postoji.")
            conn.execute("UPDATE ab_panels SET name=? WHERE name=?", (name, old_name))
        top = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM ab_panels").fetchone()[0]
        conn.execute("INSERT INTO ab_panels (name, antibodies, sort) VALUES (?,?,?) ON CONFLICT(name) DO UPDATE"
                     " SET antibodies=excluded.antibodies", (name, "\n".join(names), top))


def remove_panel(conn, name: str) -> None:
    with conn:
        conn.execute("DELETE FROM ab_panels WHERE name=?", (name,))


def match_antibodies(conn, names) -> tuple[list[int], list[str]]:
    """The ids of the antibody list for the names (compared by fold), and the names it does not have."""
    have = {}
    for r in conn.execute("SELECT id, name FROM lab_antibodies WHERE active=1 ORDER BY id"):
        have.setdefault(fold(r[1]), r[0])
    ids, missing = [], []
    for n in names:
        i = have.get(fold(n))
        if i is None:
            missing.append(n)
        elif i not in ids:
            ids.append(i)
    return ids, missing


# ---------------------------------------------------------------- what was ordered already
def _orders(conn, case_id: int | None, patient_id: str) -> list[dict]:
    """Orders of the case and of the patient's cases that are not closed without a result, with antibody names."""
    cond, args = [], []
    if case_id is not None:
        cond.append("o.case_id=?")
        args.append(case_id)
    if (patient_id or "").strip():
        cond.append("o.patient_id=?")
        args.append(patient_id.strip())
    if not cond:
        return []
    marks = ",".join("?" * len(CLOSED_STATUSES))
    rows = conn.execute(
        "SELECT o.id, o.case_id, o.case_number, o.service, o.kind, o.lab, GROUP_CONCAT(a.name, '\n') AS abs_"
        " FROM lab_orders o LEFT JOIN lab_order_antibodies a ON a.order_id = o.id"
        f" WHERE ({' OR '.join(cond)}) AND o.status NOT IN ({marks}) GROUP BY o.id ORDER BY o.id",
        (*args, *CLOSED_STATUSES)).fetchall()
    return [{**dict(r), "abs": {fold(x) for x in (r["abs_"] or "").split("\n") if x}} for r in rows]


def _covers(conn, r: dict, orders: list[dict]) -> dict | None:
    """The first order (or, for a panel, the case whose orders together) holding what the rule suggests."""
    if r.get("panel"):
        need = {fold(x) for x in panel_antibodies(conn, r["panel"])}
        if not need:
            return None
        by_case: dict = {}
        for o in orders:
            key = o["case_id"] if o["case_id"] is not None else o["case_number"]
            got = by_case.setdefault(key, set())
            got |= o["abs"]
            if need <= got:
                return o
        return None
    words = [w.lower() for w in r.get("analiza") or ()]
    aliases = {fold(x) for x in r.get("antitelo") or ()}
    for o in orders:
        if any(w in (o["service"] or "").lower() for w in words) or (aliases & o["abs"]):
            return o
    return None


def states(conn, case_id: int | None, patient_id: str, protocol_id: str, answers: dict,
           rules: list[dict] | None = None) -> list[dict]:
    """The reminders of the open form: [{rule, outcome, reason, found_on, own}] for the rules that are on and
    triggered. `own` – the order is of this case (ordered); found_on – the PH number that answers it."""
    trig = [r for r in triggered(protocol_id, answers, rules) if is_on(conn, r)]
    if not trig:
        return []
    orders = _orders(conn, case_id, patient_id)
    saved = {}
    if case_id is not None:
        saved = {row["rule_id"]: dict(row) for row in conn.execute(
            "SELECT * FROM case_reminders WHERE case_id=?", (case_id,))}
    out = []
    for r in trig:
        own = _covers(conn, r, [o for o in orders if case_id is not None and o["case_id"] == case_id])
        other = None if own else _covers(conn, r, [o for o in orders if o["case_id"] != case_id or case_id is None])
        row = saved.get(r["id"]) or {}
        out.append({"rule": r, "outcome": row.get("outcome"), "reason": row.get("reason"),
                    "found_on": (own or other or {}).get("case_number") or row.get("found_on"),
                    "order_id": (own or {}).get("id"), "own": own is not None, "before": other is not None})
    return out


def answered(state: dict) -> bool:
    return bool(state["outcome"] or state["own"] or state["before"])


def unanswered(sts: list[dict]) -> list[dict]:
    return [s for s in sts if not answered(s)]


def remember(conn, case_id: int | None, sts: list[dict], written: set | None = None) -> None:
    """Writes what the strip showed: the first time a reminder is shown, and an order found by the lookback.
    `written` (PR B): the (case, rule) pairs already written while this case is open, kept by the window, so a
    pause in typing does not open a write transaction on the shared database every time; nothing is written when
    there is nothing new."""
    if case_id is None or not sts:
        return
    new = [s for s in sts if written is None or (case_id, s["rule"]["id"]) not in written
           or ((s["own"] or s["before"]) and not s["outcome"])]
    if not new:
        return
    sts = new
    now = _now()
    with conn:
        for s in sts:
            conn.execute("INSERT OR IGNORE INTO case_reminders (case_id, rule_id, shown_at) VALUES (?,?,?)",
                         (case_id, s["rule"]["id"], now))
            if (s["own"] or s["before"]) and not s["outcome"]:
                conn.execute("UPDATE case_reminders SET outcome=?, found_on=?, order_id=?, at=? WHERE case_id=?"
                             " AND rule_id=? AND outcome IS NULL",
                             ("naruceno" if s["own"] else "vec_uradjeno", s["found_on"], s["order_id"], now, case_id,
                              s["rule"]["id"]))
                s["outcome"] = "naruceno" if s["own"] else "vec_uradjeno"
    if written is not None:
        written.update((case_id, s["rule"]["id"]) for s in sts)


def answer(conn, case_id: int, rule_id: str, outcome: str, user=None, reason: str = "") -> None:
    """„Već urađeno” or „Nije potrebno” (with its reason), written by whoever pressed it."""
    from .auth import require
    require(user, "edit", what="odgovor na podsetnik")              # C24: the store checks it too
    if outcome not in OUTCOMES:
        raise ValueError("Nepoznat odgovor na podsetnik.")
    reason = " ".join(str(reason or "").split())[:MAX_REASON]
    if outcome == "nije_potrebno" and not reason:
        raise ValueError("Upišite kratko zašto analiza nije potrebna.")
    now = _now()
    with conn:
        if conn.execute("SELECT 1 FROM cases WHERE id=?", (case_id,)).fetchone() is None:
            raise ValueError("Slučaj ne postoji (sačuvajte ga pre odgovora na podsetnik).")
        conn.execute("INSERT OR IGNORE INTO case_reminders (case_id, rule_id, shown_at) VALUES (?,?,?)",
                     (case_id, rule_id, now))
        conn.execute("UPDATE case_reminders SET outcome=?, reason=?, by_user=?, by_name=?, at=? WHERE case_id=? AND"
                     " rule_id=?", (outcome, reason or None, user.username if user else None,
                                    user.display if user else None, now, case_id, rule_id))
        conn.execute("INSERT INTO audit (case_id, at, action, snapshot, user) VALUES (?,?,?,?,?)",
                     (case_id, now, f"podsetnik {rule_id}: {OUTCOMES[outcome].lower()}",
                      audit_store.pack(reason or None), user.username if user else None))


def service_for(conn, r: dict) -> dict | None:
    """The laboratory analysis a rule without a panel suggests (by part of its name), or None."""
    words = [w.lower() for w in r.get("analiza") or ()]
    if not words:
        return None
    for row in conn.execute("SELECT * FROM lab_services WHERE active=1 ORDER BY sort, id"):
        if any(w in row["name"].lower() for w in words):
            return dict(row)
    return None


def records(conn, case_id: int | None) -> list[dict]:
    if case_id is None:
        return []
    return [dict(r) for r in conn.execute("SELECT * FROM case_reminders WHERE case_id=? ORDER BY id", (case_id,))]
