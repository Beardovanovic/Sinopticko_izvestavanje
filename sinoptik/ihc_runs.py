"""IHC runs and controls (3a, coordinator's plan from the market research, 2 Dec 2026).

No Qt here, so it can be tested on its own. No schema bump: the tables are made with CREATE TABLE IF NOT EXISTS at
every start (CaseDB.upgrade), like ab_usage and photo_store.

- A run is one staining run in Imunolab: a day, a stainer and a tura. The slides go into it from „Na bojenju…”: a
  ticked antibody line joins the run of today, of the line's stainer (its own, else the order's; none = „stainer nije
  upisan”) and of the order's tura for today (else the first, as Plava sveska counts it). Klon and lot of the antibody
  are copied onto the line at that moment. Taking the tick off takes the line out again while its control is not
  judged yet; afterwards it stays, as history.
- Controls (Bojan, 2 Dec 2026: a separate control slide per run, and „only ER, PR, HER2 and PDL1”): every run that
  stained one of those antibodies gets one control row per such antibody – positive control in order or not,
  negative control in order or not, the control tissue or block, a comment, who judged it and when. „Sve kontrole u
  redu” judges a whole run in one step. Other antibodies get no control.
- A failed control: that antibody's patient slides in the run are „Ponoviti”. They are sent into staining again from
  the window („Na bojenju ponovo”), which makes new run lines linked to the old ones (repeat_of); no order is made.
  Until the repeat's control passes the pathologist sees „kontrola nije prošla – ponavlja se” on that antibody, and
  while nothing is judged yet „kontrola bojenja još nije upisana”. Never blocks anything, never printed.
- Excel: „Kontrole bojenja” of a period and „Pločice po lotu” (every stained slide with klon, lot and its control);
  in the window: which slides a lot stained.

3b, Histolab special stains (coordinator's plan, 3 Dec 2026): the same runs and controls, with lab 'histo'. A
special stain is a plain Histolab analysis that is not one of the seeded non-stain ones (Kalup na uvid,
Prekalupljivanje, Dodatno sečenje, Doneti rezervu); every one of them gets a control unless the Administrator
switched it off (settings key STAIN_OFF_KEY, a list of service ids – no schema change). Histolab has no „Na
bojenju” step, so the order joins the Histolab run of the day (tura 1, no stainer) at „Završeno i predato”, as line
0 named after the analysis. One control per stain per run, Ponoviti and „Na bojenju ponovo” as in Imunolab.

3c, HE: one daily control tick per stainer (in order or not, a comment, who and when; corrected the same day).
It never blocks anything.
"""
from __future__ import annotations

import re
from . import xlsx_out

SCHEMA = """
CREATE TABLE IF NOT EXISTS lab_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    lab         TEXT NOT NULL DEFAULT 'imuno',
    day         TEXT NOT NULL,                 -- YYYY-MM-DD
    tura        TEXT NOT NULL DEFAULT '1',
    stainer_id  INTEGER,                       -- NULL: the stainer was not written down
    stainer     TEXT,                          -- its name when the run was made (kept whatever happens to it)
    started_by  TEXT,
    started_name TEXT,
    started_at  TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_lab_runs_key ON lab_runs(lab, day, tura, IFNULL(stainer_id, 0));
CREATE TABLE IF NOT EXISTS lab_run_lines (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      INTEGER NOT NULL,
    order_id    INTEGER NOT NULL,
    n           INTEGER NOT NULL,              -- the antibody line of the order
    antibody_id INTEGER,
    name        TEXT NOT NULL,                 -- the antibody as named on the order
    clone       TEXT,                          -- klon and lot when the slide went into the run
    lot         TEXT,
    repeat_of   INTEGER,                       -- the run line whose failed control this slide repeats
    added_by    TEXT,
    added_name  TEXT,
    added_at    TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_lab_run_lines_key ON lab_run_lines(run_id, order_id, n);
CREATE INDEX IF NOT EXISTS idx_lab_run_lines_order ON lab_run_lines(order_id, n);
CREATE TABLE IF NOT EXISTS lab_run_controls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      INTEGER NOT NULL,
    akey        TEXT NOT NULL,                 -- the antibody's name without letter case (one control per antibody)
    antibody    TEXT NOT NULL,
    pos_ok      INTEGER,                       -- 1 in order · 0 not · NULL not judged
    neg_ok      INTEGER,
    tissue      TEXT,                          -- control tissue or block
    comment     TEXT,
    by_user     TEXT,
    by_name     TEXT,
    at          TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_lab_run_controls_key ON lab_run_controls(run_id, akey);
-- v0.156.0 (C46): the failed controls alone, so „Ponoviti” reads only the runs that failed, not every line ever
CREATE INDEX IF NOT EXISTS idx_lab_run_controls_failed ON lab_run_controls(run_id) WHERE pos_ok = 0 OR neg_ok = 0;
CREATE TABLE IF NOT EXISTS lab_he_controls (       -- 3c: the daily HE control of a stainer
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    day         TEXT NOT NULL,                 -- YYYY-MM-DD
    stainer_id  INTEGER,                       -- NULL: the laboratory has no stainer on its list
    stainer     TEXT,
    ok          INTEGER NOT NULL,              -- 1 in order · 0 not
    comment     TEXT,
    by_user     TEXT,
    by_name     TEXT,
    at          TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_lab_he_controls_key ON lab_he_controls(day, IFNULL(stainer_id, 0));
"""
CONTROLLED_EXACT = ("er", "pr")                # Bojan: controls only for ER, PR, HER2 and PD-L1
CONTROLLED_PREFIX = ("her2", "pdl1")           # „HER2 Ventana”, „PD-L1 22C3” …; never ERG or PRAME
NO_STAINER = "stainer nije upisan"
MAX_TEXT = 200
RUN_ACTION = "kontrola bojenja"               # lab_log: a control judged (refreshes the boards)
REPEAT_ACTION = "ponovljeno bojenje"
OK, FAILED, PENDING, REPEATING = "ok", "failed", "pending", "repeating"
STATE_TEXT = {OK: "kontrola u redu", FAILED: "kontrola nije prošla – ponoviti",
              PENDING: "kontrola bojenja još nije upisana", REPEATING: "kontrola nije prošla – ponavlja se"}
DAYS_SHOWN = 14                               # the window lists the runs of the last two weeks
IMUNO, HISTO = "imuno", "histo"
STAIN_OFF_KEY = "lab_stain_controls_off"      # 3b: settings – the special stains the Administrator switched off
STAIN_LINE = 0                                # 3b: a Histolab order is one slide, line 0 of its run
STAIN_ACTION = "kontrola specijalnog bojenja"  # lab_log: the Administrator switched a stain's control on or off
HE_ACTION = "HE kontrola"


class RunError(Exception):
    pass


def create(conn) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def _now() -> str:
    from . import lab
    return lab._now()


def _key(name: str | None) -> str:
    return re.sub(r"[\W_]", "", (name or "").casefold())      # letters and digits only


def controlled(name: str | None) -> bool:
    """Is this antibody one whose runs get a control (ER, PR, HER2, PD-L1)?"""
    k = _key(name)
    return k in CONTROLLED_EXACT or any(k.startswith(p) for p in CONTROLLED_PREFIX)


def _text(v) -> str | None:
    v = " ".join(str(v or "").split())[:MAX_TEXT]
    return v or None


def tura_of(order: dict, day: str) -> str:
    """The order's tura for that day (the round the technician entered), else the first – as Plava sveska counts."""
    if order.get("eta_kind") == "round" and order.get("eta_round") and (order.get("eta_date") or "") == day:
        return " ".join(str(order["eta_round"]).split()) or "1"
    return "1"


def control_state(c: dict | None) -> str:
    if c is None:
        return PENDING
    if c.get("pos_ok") == 0 or c.get("neg_ok") == 0:
        return FAILED
    if c.get("pos_ok") == 1 and c.get("neg_ok") == 1:
        return OK
    return PENDING


def _who(user) -> tuple:
    return (user.username if user else None, user.display if user else None)


def _need(user, lab: str = IMUNO) -> None:
    """The laboratory of the run (its technicians) and the administrator keep the runs and judge the controls."""
    if user is None:
        return
    from .lab import user_labs
    if not user.can("lab_work") or lab not in user_labs(user):
        raise RunError("Kontrole bojenja vodi Histolab." if lab == HISTO else "Kontrole bojenja vodi Imunolab.")


def _run_lab(conn, run_id) -> str:
    r = conn.execute("SELECT lab FROM lab_runs WHERE id=?", (run_id,)).fetchone()
    return r[0] if r else IMUNO


def _checked(lab: str, name: str | None) -> bool:
    """Does this slide of a run of that laboratory get a control: every Histolab special stain (it joined the run
    only because it is on the list), in Imunolab ER, PR, HER2 and PD-L1."""
    return lab == HISTO or controlled(name)


def _stainer_name(conn, stainer_id) -> str | None:
    if not stainer_id:
        return None
    r = conn.execute("SELECT name FROM lab_devices WHERE id=?", (stainer_id,)).fetchone()
    return r[0] if r else None


def _run(conn, day: str, tura: str, stainer_id, user, now: str, lab: str = IMUNO) -> int:
    r = conn.execute("SELECT id FROM lab_runs WHERE lab=? AND day=? AND tura=? AND IFNULL(stainer_id, 0)=?",
                     (lab, day, tura, stainer_id or 0)).fetchone()
    if r:
        return r[0]
    cur = conn.execute("INSERT INTO lab_runs (lab, day, tura, stainer_id, stainer, started_by, started_name,"
                       " started_at) VALUES (?,?,?,?,?,?,?,?)",
                       (lab, day, tura, stainer_id or None, _stainer_name(conn, stainer_id), *_who(user), now))
    return cur.lastrowid


def _antibody(conn, antibody_id) -> dict:
    r = conn.execute("SELECT clone, lot FROM lab_antibodies WHERE id=?", (antibody_id,)).fetchone() \
        if antibody_id else None
    return {"clone": r[0], "lot": r[1]} if r else {"clone": None, "lot": None}


def _insert_line(conn, run_id: int, order_id: int, line: dict, user, now: str, repeat_of=None) -> None:
    ab = _antibody(conn, line.get("antibody_id"))
    conn.execute("INSERT OR IGNORE INTO lab_run_lines (run_id, order_id, n, antibody_id, name, clone, lot, repeat_of,"
                 " added_by, added_name, added_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (run_id, order_id, line["n"], line.get("antibody_id"), line["name"], ab["clone"], ab["lot"],
                  repeat_of, *_who(user), now))


def _latest(conn, order_id: int, n: int) -> dict | None:
    r = conn.execute("SELECT * FROM lab_run_lines WHERE order_id=? AND n=? ORDER BY id DESC LIMIT 1",
                     (order_id, n)).fetchone()
    return dict(r) if r else None


def _control(conn, run_id: int, name: str) -> dict | None:
    r = conn.execute("SELECT * FROM lab_run_controls WHERE run_id=? AND akey=?", (run_id, _key(name))).fetchone()
    return dict(r) if r else None


# ---------------------------------------------------------------- from „Na bojenju…” (inside the caller's transaction)
def lines_on(conn, order: dict, ns, user) -> None:
    """The antibody lines ns of an IHC order went into staining: each joins today's run of its stainer and tura.
    A line already in a run whose control is not judged yet stays where it is."""
    now = _now()
    day = now[:10]
    tura = tura_of(order, day)
    known = {a["n"]: a for a in order.get("antibodies") or []}
    for n in ns:
        a = known.get(n)
        if a is None:
            continue
        last = _latest(conn, order["id"], n)
        if last is not None and not _judged(conn, last):
            continue
        stainer_id = a.get("stainer_id") or order.get("stainer_id")
        _insert_line(conn, _run(conn, day, tura, stainer_id, user, now), order["id"], a, user, now,
                     repeat_of=last["id"] if last is not None and _failed(conn, last) else None)


def lines_off(conn, order_id: int, ns) -> None:
    """The tick of these lines was taken off (or the card given back): out of their run while not judged."""
    for n in ns:
        last = _latest(conn, order_id, n)
        if last is not None and not _judged(conn, last):
            conn.execute("DELETE FROM lab_run_lines WHERE id=?", (last["id"],))
            _drop_empty(conn, last["run_id"])


def _judged(conn, line: dict) -> bool:
    c = _control(conn, line["run_id"], line["name"])
    return c is not None and (c.get("pos_ok") is not None or c.get("neg_ok") is not None)


def _failed(conn, line: dict) -> bool:
    return (_checked(_run_lab(conn, line["run_id"]), line["name"])
            and control_state(_control(conn, line["run_id"], line["name"])) == FAILED)


def _drop_empty(conn, run_id: int) -> None:
    if not conn.execute("SELECT 1 FROM lab_run_lines WHERE run_id=? LIMIT 1", (run_id,)).fetchone():
        conn.execute("DELETE FROM lab_run_controls WHERE run_id=?", (run_id,))
        conn.execute("DELETE FROM lab_runs WHERE id=?", (run_id,))


# ---------------------------------------------------------------- the state of a slide
def line_state(conn, order_id: int, n: int) -> str | None:
    """OK, FAILED, PENDING, REPEATING for a controlled antibody's slide that went into a run; None otherwise."""
    last = _latest(conn, order_id, n)
    if last is None or not _checked(_run_lab(conn, last["run_id"]), last["name"]):
        return None
    state = control_state(_control(conn, last["run_id"], last["name"]))
    if state == PENDING and last.get("repeat_of"):
        return REPEATING
    return state


def states(conn, order_ids) -> dict[tuple[int, int], str]:
    """{(order_id, n): state} of every slide of these orders that went into a run with a control."""
    ids = sorted({int(i) for i in order_ids or [] if i})
    if not ids:
        return {}
    pairs = conn.execute(f"SELECT DISTINCT order_id, n FROM lab_run_lines WHERE order_id IN ({','.join('?' * len(ids))})",
                         ids).fetchall()
    out = {}
    for order_id, n in pairs:
        s = line_state(conn, order_id, n)
        if s is not None:
            out[(order_id, n)] = s
    return out


# ---------------------------------------------------------------- the window
def runs(conn, date_from: str | None = None, date_to: str | None = None, lab: str | None = None,
         run_id: int | None = None) -> list[dict]:
    """The runs of a period, newest first: {"id", "day", "tura", "stainer", …, "lines": [...], "controls":
    [{"akey", "antibody", "pos_ok", "neg_ok", "tissue", "comment", "by_name", "at", "state", "slides"}],
    "state"} – in Imunolab controls only for ER, PR, HER2 and PD-L1; a run without them has state None.
    lab: imuno | histo → only that laboratory's runs; None → all. run_id (v0.156.0): only that run."""
    where, args = [], []
    if run_id is not None:
        where.append("id = ?")
        args.append(int(run_id))
    if lab in (IMUNO, HISTO):
        where.append("lab = ?")
        args.append(lab)
    if date_from:
        where.append("day >= ?")
        args.append(date_from)
    if date_to:
        where.append("day <= ?")
        args.append(date_to)
    out = []
    for r in conn.execute("SELECT * FROM lab_runs" + (f" WHERE {' AND '.join(where)}" if where else "")
                          + " ORDER BY day DESC, tura DESC, id DESC", args):
        run = dict(r)
        run["stainer"] = (run["stainer"] or _stainer_name(conn, run["stainer_id"])
                          or ("" if run["lab"] == HISTO else NO_STAINER))     # Histolab: special stains by hand
        run["lines"] = [dict(x) for x in conn.execute(
            "SELECT l.*, o.case_number, o.patient_id, o.block, o.num FROM lab_run_lines l"
            " LEFT JOIN lab_orders o ON o.id = l.order_id WHERE l.run_id=? ORDER BY l.id", (run["id"],))]
        saved = {c["akey"]: dict(c) for c in conn.execute("SELECT * FROM lab_run_controls WHERE run_id=?",
                                                          (run["id"],))}
        controls, seen = [], set()
        for line in run["lines"]:
            k = _key(line["name"])
            if not _checked(run["lab"], line["name"]) or k in seen:
                continue
            seen.add(k)
            c = saved.get(k) or {"akey": k, "antibody": line["name"], "pos_ok": None, "neg_ok": None,
                                 "tissue": None, "comment": None, "by_name": None, "at": None}
            c["state"] = control_state(saved.get(k))
            c["slides"] = sum(1 for x in run["lines"] if _key(x["name"]) == k)
            controls.append(c)
        run["controls"] = controls
        states_ = {c["state"] for c in controls}
        run["state"] = (None if not controls else FAILED if FAILED in states_ else
                        PENDING if PENDING in states_ else OK)
        out.append(run)
    return out


def judge(conn, run_id: int, antibody: str, user, *, pos_ok=None, neg_ok=None, tissue: str = "",
          comment: str = "") -> None:
    """The control of one antibody (a Histolab run: one stain) of a run: positive and negative in order
    (True/False/None), tissue, comment."""
    run = conn.execute("SELECT * FROM lab_runs WHERE id=?", (run_id,)).fetchone()
    if run is None:
        raise RunError("Tura bojenja više ne postoji.")
    _need(user, run["lab"])
    if not _checked(run["lab"], antibody):
        raise RunError("Kontrola se upisuje samo za ER, PR, HER2 i PD-L1.")
    if not conn.execute("SELECT 1 FROM lab_run_lines WHERE run_id=? AND name=? COLLATE NOCASE LIMIT 1",
                        (run_id, antibody)).fetchone() and not any(
            _key(r[0]) == _key(antibody) for r in conn.execute("SELECT name FROM lab_run_lines WHERE run_id=?",
                                                                 (run_id,))):
        raise RunError(f"U ovoj turi nije bojeno {antibody}.")

    def b(v):
        return None if v is None else 1 if v else 0
    now = _now()
    who = _who(user)
    with conn:
        conn.execute("INSERT INTO lab_run_controls (run_id, akey, antibody, pos_ok, neg_ok, tissue, comment, by_user,"
                     " by_name, at) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(run_id, akey) DO UPDATE SET"
                     " antibody=excluded.antibody, pos_ok=excluded.pos_ok, neg_ok=excluded.neg_ok,"
                     " tissue=excluded.tissue, comment=excluded.comment, by_user=excluded.by_user,"
                     " by_name=excluded.by_name, at=excluded.at",
                     (run_id, _key(antibody), antibody, b(pos_ok), b(neg_ok), _text(tissue), _text(comment),
                      *who, now))
        state = control_state({"pos_ok": b(pos_ok), "neg_ok": b(neg_ok)})
        conn.execute("INSERT INTO lab_log (order_id, at, action, user, name, detail) VALUES (NULL,?,?,?,?,?)",
                     (now, RUN_ACTION, *who, f"{run_label(dict(run))} · {antibody}: {STATE_TEXT[state]}"))


def all_ok(conn, run_id: int, user, tissue: str = "") -> int:
    """„Sve kontrole u redu”: every control of the run not judged yet is in order. Returns how many were written."""
    run = next(iter(runs(conn, run_id=run_id)), None)        # v0.156.0 (C46): that run, not every run
    if run is None:
        raise RunError("Tura bojenja više ne postoji.")
    _need(user, run["lab"])
    todo = [c for c in run["controls"] if c["pos_ok"] is None and c["neg_ok"] is None]
    for c in todo:
        judge(conn, run_id, c["antibody"], user, pos_ok=True, neg_ok=True, tissue=tissue or c.get("tissue") or "",
              comment=c.get("comment") or "")
    return len(todo)


def _day(d: str) -> str:
    return f"{d[8:10]}.{d[5:7]}.{d[:4]}." if len(d or "") == 10 else (d or "")


def run_label(run: dict) -> str:
    """„03.12.2026. · tura 2 · Bond III-1”; a Histolab run without a stainer: „03.12.2026. · tura 1”."""
    stainer = run.get("stainer") or ("" if run.get("lab") == HISTO else NO_STAINER)
    return f"{_day(run.get('day') or '')} · tura {run.get('tura') or '1'}" + (f" · {stainer}" if stainer else "")


def to_repeat(conn, lab: str | None = None) -> list[dict]:
    """Slides whose last run failed its control and that are not repeated yet („Ponoviti”), oldest first.
    lab: imuno | histo → only that laboratory's runs.
    v0.156.0 (C46): read from the failed controls (their own index) and their runs' lines that are still the last
    line of their slide, in one statement – not every run line ever with three look-ups each."""
    out, seen = [], set()
    for r in conn.execute("SELECT l.*, o.case_number, o.patient_id, o.block, o.num, o.status AS order_status,"
                          " r.day, r.tura, r.stainer, r.stainer_id, r.lab, c.akey AS _akey"
                          " FROM lab_run_controls c INDEXED BY idx_lab_run_controls_failed"
                          " JOIN lab_runs r ON r.id = c.run_id JOIN lab_run_lines l ON l.run_id = c.run_id"
                          " LEFT JOIN lab_orders o ON o.id = l.order_id"
                          " WHERE (c.pos_ok = 0 OR c.neg_ok = 0)"
                          + (" AND r.lab = ?" if lab in (IMUNO, HISTO) else "")
                          + " AND NOT EXISTS (SELECT 1 FROM lab_run_lines l2 WHERE l2.order_id = l.order_id"
                          " AND l2.n = l.n AND l2.id > l.id) ORDER BY l.id",
                          (lab,) if lab in (IMUNO, HISTO) else ()):
        line = dict(r)
        akey = line.pop("_akey")
        if line["order_status"] in ("cancelled", "rejected") or line["id"] in seen:
            continue
        if _key(line["name"]) != akey or not _checked(line["lab"], line["name"]):
            continue                                   # another antibody of the run failed, not this one
        seen.add(line["id"])
        out.append(line)
    return out


def repeat(conn, line_ids, user, *, stainer_id=None, tura: str = "1", lab: str = IMUNO) -> int:
    """„Na bojenju ponovo”: the slides (run line ids from to_repeat) go into today's run of that stainer and tura
    of the laboratory, linked to the run whose control failed. Returns how many."""
    _need(user, lab)
    waiting = {x["id"]: x for x in to_repeat(conn, lab)}
    ids = [int(i) for i in line_ids or [] if int(i) in waiting]
    if not ids:
        raise RunError("Izaberite pločice koje se ponavljaju.")
    now = _now()
    tura = " ".join(str(tura or "1").split()) or "1"
    with conn:
        run_id = _run(conn, now[:10], tura, stainer_id, user, now, lab)
        for i in ids:
            old = waiting[i]
            if old["run_id"] == run_id:
                raise RunError("Ponovljeno bojenje ide u drugu turu, ne u onu čija kontrola nije prošla.")
            _insert_line(conn, run_id, old["order_id"], {"n": old["n"], "antibody_id": old["antibody_id"],
                                                         "name": old["name"]}, user, now, repeat_of=i)
            conn.execute("INSERT INTO lab_log (order_id, at, action, user, name, detail) VALUES (?,?,?,?,?,?)",
                         (old["order_id"], now, REPEAT_ACTION, *_who(user),
                          f"{old['name']}: " + run_label({"day": now[:10], "tura": tura, "lab": lab,
                                                          "stainer": _stainer_name(conn, stainer_id)})))
    return len(ids)


def by_lot(conn, lot: str) -> list[dict]:
    """Every slide stained with this lot (any antibody), newest run first."""
    lot = " ".join((lot or "").split())
    if not lot:
        return []
    return [dict(r) for r in conn.execute(
        "SELECT l.*, o.case_number, o.patient_id, o.block, o.num, r.day, r.tura,"
        " COALESCE(r.stainer, (SELECT d.name FROM lab_devices d WHERE d.id = r.stainer_id)) AS stainer"
        " FROM lab_run_lines l JOIN lab_runs r ON r.id = l.run_id LEFT JOIN lab_orders o ON o.id = l.order_id"
        " WHERE l.lot = ? COLLATE NOCASE ORDER BY r.day DESC, r.tura DESC, l.id", (lot,))]


# ---------------------------------------------------------------- Excel
CONTROL_HEADER = ["Datum", "Tura", "Stainer", "Antitelo", "Pločica", "Pozitivna kontrola", "Negativna kontrola",
                  "Kontrolno tkivo / kalup", "Komentar", "Ocenio/la", "Kada", "Stanje"]
LOT_HEADER = ["Datum", "Tura", "Stainer", "PH broj", "ID pacijenta", "Kalup", "Antitelo", "Klon", "Lot",
              "Ponavlja", "Kontrola"]


def _tick(v) -> str:
    return "" if v is None else "u redu" if v else "nije u redu"


def export_rows(conn, date_from: str, date_to: str, lab: str | None = IMUNO) -> tuple[list[list], list[list]]:
    """(rows of „Kontrole bojenja”, rows of „Pločice po lotu”) for the period, oldest first."""
    from datetime import date, datetime
    from .lab import block_cell
    controls, slides = [], []
    for run in reversed(runs(conn, date_from, date_to, lab)):
        day = date.fromisoformat(run["day"])
        for c in run["controls"]:
            at = datetime.fromisoformat(c["at"]) if c.get("at") else None
            controls.append([day, run["tura"], run["stainer"], c["antibody"], c["slides"], _tick(c["pos_ok"]),
                             _tick(c["neg_ok"]), c.get("tissue") or "", c.get("comment") or "",
                             c.get("by_name") or "", at, STATE_TEXT[c["state"]]])
        states_ = {c["akey"]: c["state"] for c in run["controls"]}
        for line in run["lines"]:
            k = _key(line["name"])
            slides.append([day, run["tura"], run["stainer"], line.get("case_number") or "",
                           line.get("patient_id") or "",
                           block_cell({"num": line.get("num"), "block": line.get("block")}), line["name"],
                           line.get("clone") or "", line.get("lot") or "", "da" if line.get("repeat_of") else "",
                           STATE_TEXT[states_[k]] if k in states_ else "bez kontrole"])
    return controls, slides


def export_xlsx(conn, path, date_from: str, date_to: str, lab: str = IMUNO) -> None:
    """Imunolab: „Kontrole bojenja” and „Pločice po lotu”; Histolab: „Kontrole bojenja”, „Pločice” and
    „HE kontrola”."""
    from .lab import registry_to_xlsx
    controls, slides = export_rows(conn, date_from, date_to, lab)
    more = [("Pločice po lotu", LOT_HEADER, slides, "D2")]
    if lab == HISTO:
        more = [("Pločice", LOT_HEADER, slides, "D2"), ("HE kontrola", HE_HEADER, he_export_rows(
            conn, date_from, date_to), "C2")]
    registry_to_xlsx(path, CONTROL_HEADER, controls, more=more)
    from openpyxl import load_workbook
    wb = load_workbook(path)
    wb.worksheets[0].title = "Kontrole bojenja"
    xlsx_out.save(wb, path)


# ---------------------------------------------------------------- 3b: Histolab special stains
def _seeded_histo() -> set[str]:
    from .lab import SEED_SERVICES
    return {name.casefold() for lab, name, _kind in SEED_SERVICES if lab == HISTO}


def stains_off(conn) -> set[int]:
    """The special stains the Administrator switched off (service ids)."""
    import json
    try:
        r = conn.execute("SELECT value FROM settings WHERE key=?", (STAIN_OFF_KEY,)).fetchone()
        return {int(i) for i in json.loads(r[0])} if r and r[0] else set()
    except (ValueError, TypeError):
        return set()


def is_stain(service: dict | None) -> bool:
    """A Histolab special stain: a plain Histolab analysis that is not one of the seeded non-stain ones."""
    return bool(service) and service.get("lab") == HISTO and service.get("kind") == "plain" \
        and (service.get("name") or "").casefold() not in _seeded_histo()


def stain_controlled(conn, service: dict | None) -> bool:
    """Does an order of this analysis get a control: a special stain the Administrator did not switch off."""
    return is_stain(service) and service.get("id") not in stains_off(conn)


def stains(conn) -> list[dict]:
    """Every Histolab special stain (also those no longer offered) with "control": True/False."""
    off = stains_off(conn)
    out = []
    for r in conn.execute("SELECT * FROM lab_services WHERE lab=? AND kind='plain' ORDER BY sort, id", (HISTO,)):
        s = dict(r)
        if is_stain(s):
            s["control"] = s["id"] not in off
            out.append(s)
    return out


def set_stain_control(conn, service_id: int, on: bool, user) -> None:
    """The Administrator switches the control of a special stain on or off (for every PC at once)."""
    import json
    if user is not None and user.role != "admin":
        raise RunError("Kontrolu specijalnog bojenja uključuje i isključuje administrator.")
    r = conn.execute("SELECT * FROM lab_services WHERE id=?", (service_id,)).fetchone()
    if r is None or not is_stain(dict(r)):
        raise RunError("Ovo nije specijalno bojenje Histolaba.")
    off = stains_off(conn)
    off = (off - {service_id}) if on else (off | {service_id})
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)",
                     (STAIN_OFF_KEY, json.dumps(sorted(off)) if off else None))
        conn.execute("INSERT INTO lab_log (order_id, at, action, user, name, detail) VALUES (NULL,?,?,?,?,?)",
                     (_now(), STAIN_ACTION, *_who(user), f"{r['name']}: {'uključena' if on else 'isključena'}"))


def stain_done(conn, order: dict, user) -> None:
    """„Završeno i predato” of a Histolab order (inside the caller's transaction): a special stain with a control
    joins the Histolab run of today (tura 1, no stainer) as line 0, unless its slide is already in a run whose
    control is not judged yet."""
    if order.get("lab") != HISTO or order.get("kind") != "plain":
        return
    service = {"id": order.get("service_id"), "lab": HISTO, "kind": "plain", "name": order.get("service")}
    if not stain_controlled(conn, service):
        return
    last = _latest(conn, order["id"], STAIN_LINE)
    if last is not None and not _judged(conn, last):
        return
    now = _now()
    _insert_line(conn, _run(conn, now[:10], "1", None, user, now, HISTO), order["id"],
                 {"n": STAIN_LINE, "antibody_id": None, "name": order["service"]}, user, now,
                 repeat_of=last["id"] if last is not None and _failed(conn, last) else None)


# ---------------------------------------------------------------- 3c: the daily HE control of each stainer
HE_HEADER = ["Datum", "Stainer", "HE kontrola", "Komentar", "Upisao/la", "Kada"]


def _stainers(conn) -> list[tuple]:
    from .lab import natural_key
    rows = conn.execute("SELECT id, name FROM lab_devices WHERE kind='stainer' AND active=1").fetchall()
    return sorted(((r[0], r[1]) for r in rows), key=lambda r: natural_key(r[1]))


def he_today(conn, day: str | None = None) -> list[dict]:
    """One row per active stainer (and any stainer already ticked that day): {"stainer_id", "stainer", "ok",
    "comment", "by_name", "at"}; ok None = not ticked yet. Without any stainer on the list: one row
    „stainer nije upisan”."""
    day = day or _now()[:10]
    saved = {r["stainer_id"] or 0: dict(r) for r in conn.execute("SELECT * FROM lab_he_controls WHERE day=?", (day,))}
    stainers = _stainers(conn)
    ids = {i for i, _n in stainers}
    rows = [(i, n) for i, n in stainers] + [(k or None, v["stainer"]) for k, v in saved.items() if k not in ids]
    if not rows:
        rows = [(None, None)]
    out = []
    for i, name in rows:
        s = saved.get(i or 0) or {}
        out.append({"stainer_id": i, "stainer": name or s.get("stainer") or NO_STAINER, "ok": s.get("ok"),
                    "comment": s.get("comment"), "by_name": s.get("by_name"), "at": s.get("at")})
    return out


def he_mark(conn, stainer_id, ok: bool, user, comment: str = "") -> None:
    """Today's HE control of a stainer: in order or not, with a comment. Ticked again the same day, it replaces
    the earlier tick (who and when are the last ones). Histolab and the administrator; never blocks anything."""
    _need(user, HISTO)
    now = _now()
    name = _stainer_name(conn, stainer_id)
    if stainer_id and name is None:
        raise RunError("Stainer više ne postoji.")
    with conn:
        conn.execute("DELETE FROM lab_he_controls WHERE day=? AND IFNULL(stainer_id, 0)=?", (now[:10], stainer_id or 0))
        conn.execute("INSERT INTO lab_he_controls (day, stainer_id, stainer, ok, comment, by_user, by_name, at)"
                     " VALUES (?,?,?,?,?,?,?,?)",
                     (now[:10], stainer_id or None, name, 1 if ok else 0, _text(comment), *_who(user), now))
        conn.execute("INSERT INTO lab_log (order_id, at, action, user, name, detail) VALUES (NULL,?,?,?,?,?)",
                     (now, HE_ACTION, *_who(user), f"{name or NO_STAINER}: {_tick(bool(ok))}"))


def he_history(conn, date_from: str | None = None, date_to: str | None = None) -> list[dict]:
    """The HE ticks of a period, newest first."""
    where, args = [], []
    if date_from:
        where.append("day >= ?")
        args.append(date_from)
    if date_to:
        where.append("day <= ?")
        args.append(date_to)
    rows = [dict(r) for r in conn.execute("SELECT * FROM lab_he_controls" + (f" WHERE {' AND '.join(where)}"
                                                                              if where else "")
                                          + " ORDER BY day DESC, stainer, id", args)]
    for r in rows:
        r["stainer"] = r["stainer"] or NO_STAINER
    return rows


def he_export_rows(conn, date_from: str, date_to: str) -> list[list]:
    from datetime import date, datetime
    return [[date.fromisoformat(r["day"]), r["stainer"], _tick(bool(r["ok"])), r.get("comment") or "",
             r.get("by_name") or "", datetime.fromisoformat(r["at"])]
            for r in sorted(he_history(conn, date_from, date_to), key=lambda r: (r["day"], r["stainer"], r["id"]))]
