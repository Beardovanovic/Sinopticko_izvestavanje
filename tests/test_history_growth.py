"""v0.156.0 (code review group 4, third A): lists and sheets of one day or period read only that period, and what
they show stays exactly the same (RF3 the RFZO sheet, C46 the IHC runs, antibody usage, stock, chemicals, rotation
and non-conformances, PO1 the research count and the positivity rates, C51 the local slide index, C4 „Pretraga”).

Each test builds months or years of made-up laboratory work (no patient data), compares the new bounded reading
with the old whole-history reading (kept here as the reference) and checks that the work of one call does not grow
with the history: SQLite's virtual machine steps (a progress handler) count the rows a call really reads."""
import json
import os
import random
from datetime import date, datetime, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import rfzo as R  # noqa: E402
from sinoptik import rfzo_pregled as P  # noqa: E402
from sinoptik import rfzo_unos as U  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("growth") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    try:
        db.conn.close()
    except Exception:  # noqa: BLE001
        pass


def steps(conn, fn, every: int = 100) -> int:
    """How much work SQLite does in fn() (virtual machine steps / every): grows with the rows read."""
    n = [0]
    conn.set_progress_handler(lambda: n.__setitem__(0, n[0] + 1) or 0, every)
    try:
        fn()
    finally:
        conn.set_progress_handler(None, every)
    return n[0]


# ---------------------------------------------------------------- RF3: the RFZO sheet of one day
START = date(2025, 1, 1)


def _year_of_rfzo_work(db, days: int, first_case: int = 1, seed: int = 3, first_day: int = 0) -> None:
    """About 20 cases a day: cases with case_nums, finished orders (stains, levels, IHC), printed labels, Pregled
    lines, some ex tempore and external cases – all written straight into the tables."""
    rnd = random.Random(seed + first_case)
    conn = db.conn
    abs_ = ["ER", "PR", "HER2", "Ki-67", "CD20", "CK7"]
    conn.executemany("INSERT OR IGNORE INTO lab_antibodies (name, active) VALUES (?, 1)", [(a,) for a in abs_])
    cases, nums, orders, abl, prints, preg, ext = [], [], [], [], [], [], []
    oid = conn.execute("SELECT COALESCE(MAX(id), 0) FROM lab_orders").fetchone()[0]
    case_id = conn.execute("SELECT COALESCE(MAX(id), 0) FROM cases").fetchone()[0]
    n = first_case
    for d in range(first_day, first_day + days):
        day = (START + timedelta(days=d)).isoformat()
        for _ in range(20):
            number, pid = f"{n}/25", f"P{n:07d}"
            case_id += 1
            et = "zavrsen" if rnd.random() < 0.03 else None
            cases.append((case_id, number, pid, "breast_invasive", "1", "{}", "final", day + "T07:00:00",
                          day + "T07:00:00", et))
            nums.append((case_id, 2025, n))
            for b in range(1, rnd.randint(2, 5)):
                prints.append((number, "kasetica", f"{b:06d}", 0, "", day + "T08:00:00"))
                prints.append((number, "plocica", f"{b:06d}", 1, "HE", day + "T09:00:00"))
            later = (START + timedelta(days=d + rnd.randint(0, 3))).isoformat()
            if rnd.random() < 0.3:
                oid += 1
                orders.append((oid, number, None, pid, "histo", "PAS", "stain", 1, "A1", "done", later + "T10:00:00"))
                prints.append((number, "plocica", "000001", 2, "PAS", later + "T10:00:00"))
            if rnd.random() < 0.3:
                oid += 1
                orders.append((oid, number, None, pid, "imuno", "Imunohistohemija", "antibodies", 1, "A1", "done",
                               later + "T12:00:00"))
                for k, a in enumerate(rnd.sample(abs_, 2), 1):
                    abl.append((oid, k, a))
            if rnd.random() < 0.1:
                oid += 1
                orders.append((oid, number, None, pid, "histo", "Prekalupljivanje", "recut", 1, "A1, A2", "working",
                               None))
            if rnd.random() < 0.8:
                preg.append((number, str(n) + "/25", "num", "L026500", later + "T13:00:00"))
            if rnd.random() < 0.02:
                ext.append((f"{n}/25", 2025, n, n, pid, "revizija", 0, later + "T11:00:00"))
            n += 1
    conn.executemany("INSERT INTO cases (id, case_number, patient_id, protocol_id, protocol_version, answers, status,"
                     " created_at, updated_at, et_stage) VALUES (?,?,?,?,?,?,?,?,?,?)", cases)
    conn.executemany("INSERT INTO case_nums (case_id, year, num) VALUES (?,?,?)", nums)
    conn.executemany("INSERT INTO lab_orders (id, case_number, num, patient_id, lab, service, kind, levels, block,"
                     " status, done_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)", orders)
    conn.executemany("INSERT INTO lab_order_antibodies (order_id, n, name) VALUES (?,?,?)", abl)
    conn.executemany("INSERT OR IGNORE INTO label_prints (number, kind, code, slide, stain, by_user, host, at)"
                     " VALUES (?,?,?,?,?,'his','pc',?)", prints)
    conn.executemany("INSERT INTO rfzo_pregled (case_number, num, scope, code, at) VALUES (?,?,?,?,?)", preg)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(external_cases)")]
    need = {c[1]: c for c in conn.execute("PRAGMA table_info(external_cases)") if c[3] and c[4] is None and not c[5]}
    for e in ext:
        row = dict(zip(("case_number", "year", "first", "last", "patient_id", "kind", "blocks", "handed_at"), e))
        for c in need:
            row.setdefault(c, "x")
        keys = [k for k in row if k in cols]
        conn.execute(f"INSERT INTO external_cases ({', '.join(keys)}) VALUES ({', '.join('?' * len(keys))})",
                     [row[k] for k in keys])
    conn.commit()


def _old_sheet(conn, workplace, date_from, date_to):
    """R.sheet as v0.155.0 computed it: every line of the whole history (the reference)."""
    all_lines = [x for x in R.lines(conn) if x["workplace"] == workplace]
    names = R.code_names(conn)
    done = R.entered(conn, workplace)
    cases = {}
    for x in all_lines:
        if date_from <= (x["day"] or "") <= date_to:
            c = cases.setdefault(x["case_number"], dict(case_number=x["case_number"], patient_id=x["patient_id"],
                                                        day=x["day"], items=[], range=""))
            c["day"] = min(c["day"], x["day"])
            c["range"] = c["range"] or x.get("range", "")
            c["items"].append(x)
    totals_all = {}
    for x in all_lines:
        totals_all.setdefault(x["case_number"], []).append(x)
    out = []
    for c in sorted(cases.values(), key=lambda c: (c["day"], R.number_key(c["case_number"]))):
        t = R._totals(c["items"])
        e = done.get(c["case_number"])
        out.append(dict(case_number=c["case_number"], patient_id=c["patient_id"], day=c["day"], range=c["range"],
                        codes=[dict(code=k, name=names.get(k, ""), count=v) for k, v in sorted(t.items())],
                        entered=e, changed=bool(e) and e["codes"] != R._totals(totals_all[c["case_number"]]),
                        seen=R._totals(totals_all[c["case_number"]])))
    return out


def _old_corrections(conn, workplace):
    done = R.entered(conn, workplace)
    names = R.code_names(conn)
    by_case = {}
    for x in R.lines(conn):
        if x["workplace"] == workplace and x["case_number"] in done:
            by_case.setdefault(x["case_number"], []).append(x)
    out = []
    for number, e in sorted(done.items()):
        now = R._totals(by_case.get(number, []))
        for code in sorted(set(now) | set(e["codes"])):
            was, cur = e["codes"].get(code, 0), now.get(code, 0)
            if was != cur:
                out.append(dict(case_number=number, patient_id=e["patient_id"], code=code, name=names.get(code, ""),
                                was=was, now=cur, entered_at=e["at"], entered_name=e["by_name"], seen=now))
    return out


def test_rfzo_sheet_of_one_day_reads_only_that_day(lab):
    db, u = lab
    conn = db.conn
    _year_of_rfzo_work(db, 40)
    wps = [w["key"] for w in R.workplaces(conn)]
    key = lambda e: json.dumps(e, sort_keys=True)                                              # noqa: E731
    assert sorted(map(key, R.events(conn, R.numbers_on(conn, "2025-01-01", "2025-12-31")))) == \
        sorted(map(key, R.events(conn)))                                                       # the same events
    # some cases entered into BIRPIS, then one of them changed (a new label): corrections show it
    day = (START + timedelta(days=10)).isoformat()
    for wp in ("makroskopija", "histolab", "imunolab"):
        rows = R.sheet(conn, wp, day, day)
        assert rows
        R.mark_entered(conn, u["his"], wp, {r["case_number"]: r["seen"] for r in rows[:5]})
    first = R.sheet(conn, "makroskopija", day, day)[0]["case_number"]
    conn.execute("INSERT INTO label_prints (number, kind, code, slide, stain, by_user, host, at) VALUES"
                 " (?, 'kasetica', '000009', 0, '', 'his', 'pc', ?)", (first, (START + timedelta(days=30)).isoformat()))
    conn.commit()
    for wp in wps:
        for a, b in ((day, day), ("2025-01-03", "2025-01-09"), ("2025-02-08", "2025-02-12"), ("2026-01-01", "2026-01-01")):
            assert R.sheet(conn, wp, a, b) == _old_sheet(conn, wp, a, b), (wp, a, b)
        assert R.corrections(conn, wp) == _old_corrections(conn, wp)
    assert any(c["case_number"] == first for c in R.corrections(conn, "makroskopija"))
    q = U.day_queues(conn, "makroskopija", day, day, True)
    assert q and any(x.case_number == first and x.target for x in q)
    ref = {}
    for x in R.lines(conn):                                  # U.case_totals as v0.155.0 computed it
        if x["workplace"] == "makroskopija" and x["case_number"] in {first, "7/25"}:
            ref.setdefault(x["case_number"], {}).setdefault(x["code"], 0)
            ref[x["case_number"]][x["code"]] += x["count"]
    assert U.case_totals(conn, "makroskopija", [first, "7/25"]) == ref
    # „bez Pregled šifre”: the reference of „missing”: every line of the history
    have = {r[0] for r in conn.execute("SELECT num FROM rfzo_pregled WHERE removed_at IS NULL")}
    d2 = (START + timedelta(days=12)).isoformat()
    want = [r["num"] for r in P.missing(conn, d2, d2)]
    ref = [r[0] for r in conn.execute("SELECT case_number FROM cases WHERE et_stage IS NULL AND"
                                      " substr(created_at, 1, 10) = ? ORDER BY created_at", (d2,)) if r[0] not in have]
    assert want == ref
    # the work of one day's sheet does not grow with the history (v0.155.0: every order and label of all years)
    one = steps(conn, lambda: R.sheet(conn, "histolab", day, day))
    _year_of_rfzo_work(db, 400, first_case=900_000, first_day=50)       # ten times the history
    assert steps(conn, lambda: R.sheet(conn, "histolab", day, day)) < one * 1.5
    assert R.sheet(conn, "histolab", day, day) == _old_sheet(conn, "histolab", day, day)


# ---------------------------------------------------------------- C46: IHC runs („Ponoviti”, „Sve kontrole u redu”)
from sinoptik import ab_usage as AU  # noqa: E402
from sinoptik import chemicals as CH  # noqa: E402
from sinoptik import ihc_runs as IR  # noqa: E402
from sinoptik import nonconformance as NC  # noqa: E402
from sinoptik import supplies as Z  # noqa: E402


def _runs_history(db, days: int, first_day: int = 0, seed: int = 5) -> None:
    """Imunolab runs: every day two runs of 30 slides (ER, PR, HER2, CD20); about one control in 20 fails, most
    failed slides are repeated in a later run, some cards are cancelled."""
    rnd = random.Random(seed + first_day)
    conn = db.conn
    oid = conn.execute("SELECT COALESCE(MAX(id), 0) FROM lab_orders").fetchone()[0]
    rid = conn.execute("SELECT COALESCE(MAX(id), 0) FROM lab_runs").fetchone()[0]
    names = ("ER", "PR", "HER2 Ventana", "CD20")
    pending = []                                       # (order_id, n, name, line id of the failed run)
    lid = conn.execute("SELECT COALESCE(MAX(id), 0) FROM lab_run_lines").fetchone()[0]
    for d in range(first_day, first_day + days):
        day = (START + timedelta(days=d)).isoformat()
        for tura in ("1", "2"):
            rid += 1
            conn.execute("INSERT INTO lab_runs (id, lab, day, tura, stainer_id, started_at) VALUES (?,?,?,?,?,?)",
                         (rid, "imuno", day, tura, None, day + "T08:00:00"))
            lines = []
            for _ in range(10):
                oid += 1
                status = "cancelled" if rnd.random() < 0.03 else "done"
                conn.execute("INSERT INTO lab_orders (id, case_number, patient_id, lab, service, kind, levels, block,"
                             " status, done_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                             (oid, f"{oid}/25", "P1", "imuno", "Imunohistohemija", "antibodies", 1, "A1", status,
                              day + "T15:00:00"))
                for n, name in enumerate(rnd.sample(names, 3), 1):
                    lines.append((oid, n, name, None))
            while pending and rnd.random() < 0.8:      # repeats of earlier failed slides
                o, n, name, of = pending.pop(0)
                lines.append((o, n, name, of))
            for o, n, name, of in lines:
                lid += 1
                conn.execute("INSERT INTO lab_run_lines (id, run_id, order_id, n, name, repeat_of, added_at)"
                             " VALUES (?,?,?,?,?,?,?)", (lid, rid, o, n, name, of, day + "T08:00:00"))
            for name in ("ER", "PR", "HER2 Ventana"):
                bad = rnd.random() < 0.05
                conn.execute("INSERT INTO lab_run_controls (run_id, akey, antibody, pos_ok, neg_ok, at) VALUES"
                             " (?,?,?,?,?,?)", (rid, IR._key(name), name, 0 if bad else 1, 1, day + "T16:00:00"))
                if bad:
                    for x in conn.execute("SELECT id, order_id, n, name FROM lab_run_lines WHERE run_id=? AND name=?",
                                          (rid, name)).fetchall():
                        if rnd.random() < 0.7:
                            pending.append((x[1], x[2], x[3], x[0]))
    conn.commit()


def _old_to_repeat(conn, lab=None):
    out = []
    for r in conn.execute("SELECT l.*, o.case_number, o.patient_id, o.block, o.num, o.status AS order_status,"
                          " r.day, r.tura, r.stainer, r.stainer_id, r.lab FROM lab_run_lines l"
                          " JOIN lab_runs r ON r.id = l.run_id LEFT JOIN lab_orders o ON o.id = l.order_id"
                          + (" WHERE r.lab = ?" if lab else "") + " ORDER BY l.id", (lab,) if lab else ()):
        line = dict(r)
        if line["order_status"] in ("cancelled", "rejected"):
            continue
        last = IR._latest(conn, line["order_id"], line["n"])
        if last is not None and last["id"] == line["id"] and IR._failed(conn, line):
            out.append(line)
    return out


def test_runs_to_repeat_and_all_ok_read_only_what_they_need(lab):
    db, u = lab
    conn = db.conn
    _runs_history(db, 30)
    new = IR.to_repeat(conn, "imuno")
    assert new and new == _old_to_repeat(conn, "imuno") and IR.to_repeat(conn) == _old_to_repeat(conn)
    assert IR.to_repeat(conn, "histo") == _old_to_repeat(conn, "histo") == []
    one = steps(conn, lambda: IR.to_repeat(conn, "imuno"))
    _runs_history(db, 300, first_day=40)               # ten times the history
    assert IR.to_repeat(conn, "imuno") == _old_to_repeat(conn, "imuno")
    assert steps(conn, lambda: IR.to_repeat(conn, "imuno")) < one * 12      # grows with the failures only
    # „Sve kontrole u redu”: one run is read, not every run with its lines
    rid = conn.execute("INSERT INTO lab_runs (lab, day, tura, started_at) VALUES ('imuno', '2026-01-01', '1',"
                       " '2026-01-01T08:00:00')").lastrowid
    conn.execute("INSERT INTO lab_run_lines (run_id, order_id, n, name, added_at) VALUES (?, 1, 9, 'ER', 'x')", (rid,))
    conn.commit()
    work = steps(conn, lambda: IR.all_ok(conn, rid, u["imu"]))
    assert IR.runs(conn, run_id=rid)[0]["state"] == IR.OK
    assert work < steps(conn, lambda: IR.runs(conn)) / 20


# ---------------------------------------------------------------- C46: antibody usage
def _old_lines(conn, date_from=None, date_to=None):
    abs_ = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM lab_antibodies")}
    out = []
    for r in conn.execute(
            "SELECT a.order_id, a.n, a.antibody_id, a.name, a.area, a.used_ul, a.staining_at, o.done_at, o.status,"
            " o.case_number, o.block, o.patient_id, o.pathologist, o.eta_kind, o.eta_round, o.eta_date"
            " FROM lab_order_antibodies a JOIN lab_orders o ON o.id = a.order_id"
            " WHERE o.kind = 'antibodies' AND (o.status = 'done' OR (o.status = 'working'"
            " AND a.staining_at IS NOT NULL)) ORDER BY COALESCE(a.staining_at, o.done_at), a.order_id, a.n"):
        at = r["staining_at"] or r["done_at"]
        if not at or (date_from and at[:10] < date_from) or (date_to and at[:10] > date_to):
            continue
        d = dict(r)
        d["at"], d["day"] = at, at[:10]
        d["ul"] = r["used_ul"] if r["used_ul"] is not None else AU.per_slide(abs_.get(r["antibody_id"]), r["area"])
        out.append(d)
    return out


def _usage_history(db, days: int, first_day: int = 0, seed: int = 9) -> date:
    rnd = random.Random(seed + first_day)
    conn = db.conn
    S.add_antibodies(db, db.users.get("imu"))
    ids = [r[0] for r in conn.execute("SELECT id FROM lab_antibodies")]
    conn.execute("UPDATE lab_antibodies SET whole_ul = 100")
    oid = conn.execute("SELECT COALESCE(MAX(id), 0) FROM lab_orders").fetchone()[0]
    for d in range(first_day, first_day + days):
        day = (START + timedelta(days=d)).isoformat()
        for _ in range(rnd.randint(3, 9 + d % 5)):
            oid += 1
            status = rnd.choice(("done", "done", "done", "working", "cancelled"))
            conn.execute("INSERT INTO lab_orders (id, case_number, patient_id, lab, service, kind, levels, block,"
                         " status, done_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (oid, f"{oid}/25", "P1", "imuno", "Imunohistohemija", "antibodies", 1, "A1", status,
                          day + "T15:00:00" if status == "done" else None))
            for n, aid in enumerate(rnd.sample(ids, 2), 1):
                st = day + "T09:30:00" if rnd.random() < 0.6 else None
                conn.execute("INSERT INTO lab_order_antibodies (order_id, n, antibody_id, name, staining_at, area)"
                             " VALUES (?,?,?,(SELECT name FROM lab_antibodies WHERE id=?),?,?)",
                             (oid, n, aid, aid, st, rnd.choice((None, "1/3", "2/3"))))
    conn.commit()
    return START + timedelta(days=first_day + days - 1)


def test_antibody_usage_reads_the_period(lab, monkeypatch):
    db, u = lab
    conn = db.conn
    end = _usage_history(db, 400)
    aid = conn.execute("SELECT id FROM lab_antibodies WHERE name='Ki-67'").fetchone()[0]
    AU.add_stock(db.lab, aid, u["imu"], "set", 5000)
    conn.execute("UPDATE lab_stock_moves SET at = ?", ((end - timedelta(days=50)).isoformat() + "T10:00:00",))
    conn.commit()
    for a, b in (("2025-03-01", "2025-03-31"), ("2025-12-31", "2026-01-01"), (None, None), ("2025-06-10", None)):
        assert AU.lines(conn, a, b) == _old_lines(conn, a, b), (a, b)
    ki = dict(conn.execute("SELECT * FROM lab_antibodies WHERE id=?", (aid,)).fetchone())
    assert AU.left(conn, ki) == AU.left(conn, ki, _old_lines(conn)) is not None
    monkeypatch.setattr(AU, "lines", lambda c, f=None, t=None: _old_lines(c, f, t))
    old = (AU.suggestions(conn, end), AU.overview(conn, 3, end), AU.export_rows(conn, "2025-11-01", "2025-11-30"))
    monkeypatch.undo()
    assert (AU.suggestions(conn, end), AU.overview(conn, 3, end),
            AU.export_rows(conn, "2025-11-01", "2025-11-30")) == old
    month = steps(conn, lambda: AU.lines(conn, "2025-11-01", "2025-11-30"))
    assert month < steps(conn, lambda: _old_lines(conn, "2025-11-01", "2025-11-30")) / 5


# ---------------------------------------------------------------- C46: stock (Zalihe) books IHC slides once
def test_supplies_books_only_new_ihc_cards(lab):
    db, u = lab
    conn = db.conn
    cat = conn.execute("INSERT INTO lab_supply_categories (name) VALUES ('IHC')").lastrowid
    kit = conn.execute("INSERT INTO lab_supply_items (category_id, name, auto, auto_since) VALUES"
                       " (?, 'Detekcioni kit', 'ihc_slide', '2025-01-01T00:00:00')", (cat,)).lastrowid
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, '2025-01-01T00:00:00')", (Z.AUTO_SINCE_KEY,))
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('zalihe_automatski', '1')")
    conn.commit()
    assert Z.auto_on(conn)
    _usage_history(db, 200)
    lines_done = conn.execute("SELECT COUNT(*) FROM lab_order_antibodies a JOIN lab_orders o ON o.id = a.order_id"
                              " WHERE o.status='done'").fetchone()[0]
    assert Z.sync_ihc(conn) == lines_done and Z.sync_ihc(conn) == 0
    idle = steps(conn, lambda: Z.sync_ihc(conn))
    _usage_history(db, 600, first_day=200)
    Z.sync_ihc(conn)
    assert steps(conn, lambda: Z.sync_ihc(conn)) < max(idle, 20) * 3        # not every card since the switch
    # a card finished on a PC whose clock is a day behind is still booked, once
    conn.execute("INSERT INTO lab_orders (id, case_number, lab, service, kind, levels, block, status, done_at) VALUES"
                 " (999999, '1/26', 'imuno', 'Imunohistohemija', 'antibodies', 1, 'A1', 'done', ?)",
                 ((START + timedelta(days=798)).isoformat() + "T08:00:00",))
    conn.execute("INSERT INTO lab_order_antibodies (order_id, n, name) VALUES (999999, 1, 'ER')")
    conn.commit()
    assert Z.sync_ihc(conn) == 1 and Z.sync_ihc(conn) == 0
    every = conn.execute("SELECT COUNT(*) FROM lab_order_antibodies a JOIN lab_orders o ON o.id = a.order_id"
                         " WHERE o.status='done'").fetchone()[0]
    assert conn.execute("SELECT COUNT(*) FROM lab_supply_moves WHERE item_id=?", (kit,)).fetchone()[0] == every


# ---------------------------------------------------------------- C46: chemicals, rotation, non-conformances
def test_chemicals_problems_read_the_movements_once(lab):
    db, _u = lab
    read = []
    real = CH._live_moves
    CH._live_moves = lambda conn, item_id=None: read.append(item_id) or real(conn, item_id)
    try:
        CH.problems(db.conn)
    finally:
        CH._live_moves = real
    assert read == [None]


def test_day_filters_use_the_index_on_time(lab):
    db, u = lab
    conn = db.conn
    plan = " ".join(r[3] for r in conn.execute(
        "EXPLAIN QUERY PLAN SELECT * FROM nonconformances n WHERE n.at >= ? AND n.at < ?", ("2025-01-01", "2025-01-02")))
    assert "idx_nc_at" in plan
    assert NC._day_after("2025-12-31") == "2026-01-01"
    from sinoptik import reagent_rotation as RR
    conn.executemany("INSERT INTO label_prints (number, kind, code, slide, stain, by_user, host, at) VALUES"
                     " (?, 'kasetica', ?, 0, '', 'his', 'pc', ?)",
                     [("5/25", "000001", "2025-03-01T23:59:59"), ("5/25", "000002", "2025-03-02T00:00:00"),
                      ("5/25", "000003", "2025-03-01T00:00:00"), ("6/25", "000001", "2025-02-28T23:59:59")])
    conn.commit()
    assert RR.cassettes_suggestion(conn, "2025-03-01") == 2 and RR.cassettes_suggestion(conn, "2025-03-03") is None


# ---------------------------------------------------------------- PO1: positivity rates and the research count
def _ihc_row(antibody, result, percent=None, intensity=""):
    return {"block": "A1", "antibody": antibody, "clone": "", "result": result, "percent": percent,
            "intensity": intensity, "note": ""}


def _signed_cases(db, protocols, user, n: int, seed: int = 5) -> list[int]:
    """n signed cases of four kinds (breast with answers and IHC rows, colorectal MMR, lung, lymphoma rows)."""
    from sinoptik import ihc as IHC
    rnd = random.Random(seed)
    made = []
    for i in range(n):
        kind = i % 4
        if kind == 0:
            pid = "breast_invasive_res"
            a = {"biomarkers_done": ["er", "her2_ihc"], "er": rnd.choice(["positive", "negative"]),
                 "her2_ihc": rnd.choice(["0", "0plus", "1", "3"]),
                 "_ihc": IHC.value([_ihc_row("Ki-67", "pozitivan", rnd.randint(1, 90), "jak")])}
        elif kind == 1:
            pid = "colorectal_res"
            a = {"mmr_done": "done", "mlh1": rnd.choice(["loss", "intact"]), "pms2": "intact", "msh2": "intact",
                 "msh6": "intact"}
        elif kind == 2:
            pid, a = "lung", {}
        else:
            pid = "heme_lymphoid_bx_res"
            a = {"_ihc": IHC.value([_ihc_row("MYC", "pozitivan", rnd.choice([30, 50]), "jak"),
                                    _ihc_row("BCL2", "pozitivan", rnd.choice([40, 70]), "jak"),
                                    _ihc_row("CD20", "pozitivan", None, "jak")])}
        meta = {"case_number": f"{9000 + i}/25", "patient_id": f"G-{i}", "pathologist": ""}
        same = [r["id"] for r in db.numbered_cases(meta["case_number"]) if r["exact"]]   # F5: a second batch, on purpose
        made.append(db.save(None, meta, protocols[pid], a, "tekst", "final", user=user, same_number_ok=same))
    return made


def _plain(res) -> dict:
    return {k: {cid: (f.cat, f.day, f.protocol, f.source, f.num, f.rank) for cid, f in v.items()}
            for k, v in res.items()}


def _whole(conn):
    from sinoptik import positivity as PO
    conf = PO.settings(conn)
    return _plain(PO._build(PO._facts_by_case(conn, conf)))


def test_positivity_rates_re_read_only_the_changed_cases(lab, protocols):
    import json as _json

    from sinoptik import ihc as IHC
    from sinoptik import positivity as PO
    db, u = lab
    conn = db.conn
    pat = u.get("pat") or next(iter(u.values()))
    cases = _signed_cases(db, protocols, pat, 160)
    assert _plain(PO.results(conn)) == _whole(conn)                       # the first reading is whole
    whole = steps(conn, lambda: PO._build(PO._facts_by_case(conn, PO.settings(conn))))
    assert steps(conn, lambda: PO.results(conn)) < whole / 10             # nothing changed: nothing re-read

    def same_after(change):
        change()
        conn.commit()
        assert _plain(PO.results(conn)) == _whole(conn)

    # a new signed case, an addendum, answers changed without the case's own save, a value row, an unsigned case,
    # a deleted case, a draft (never counted), the Administrator's settings
    same_after(lambda: _signed_cases(db, protocols, pat, 2, seed=9))
    same_after(lambda: db.add_addendum(cases[2], "ALK pozitivan", pat, "Pat", kind="biomarker",
                                       protocol_id="lung_bmk", answers={"alk_immunohistochemistry": "positive"}))
    rows = _json.dumps({"_ihc": IHC.value([_ihc_row("MYC", "pozitivan", 90, "jak"),
                                           _ihc_row("BCL2", "pozitivan", 90, "jak")])})
    same_after(lambda: conn.execute("UPDATE cases SET answers=? WHERE id=?", (rows, cases[3])))
    same_after(lambda: conn.execute("UPDATE case_values SET code='loss' WHERE case_id=? AND item_id='msh2'",
                                    (cases[1],)))
    same_after(lambda: conn.execute("UPDATE cases SET status='draft' WHERE id=?", (cases[5],)))
    same_after(lambda: conn.execute("DELETE FROM cases WHERE id=?", (cases[4],)))
    same_after(lambda: db.save(None, {"case_number": "8999/25", "patient_id": "G-x", "pathologist": ""},
                               protocols["colorectal_res"], {"mmr_done": "done", "mlh1": "loss"}, "t", "draft",
                               user=pat))
    admin = u.get("admin") or pat
    same_after(lambda: PO.save_settings(conn, {"cd20": {"enabled": True, "aliases": "MS4A1"}}, admin))
    # one more signed case re-reads that case only
    _signed_cases(db, protocols, pat, 1, seed=11)
    conn.commit()
    assert steps(conn, lambda: PO.results(conn)) < whole / 10
    assert _plain(PO.results(conn)) == _whole(conn)
    # only some cases: the same results as the whole reading has for them
    some = set(cases[10:30])
    part = _plain(PO.results(conn, case_ids=some))
    assert part == {k: {c: v for c, v in got.items() if c in some} for k, got in _whole(conn).items()}


def _old_select(conn, protocols, f):
    from sinoptik import positivity as PO
    from sinoptik import research as RS
    if f.end < f.start:
        f.start, f.end = f.end, f.start
    wanted = RS._wanted_protocols(protocols, f)
    rows = conn.execute(
        "SELECT id, case_number, patient_id, protocol_id, protocol_version, answers, report_text, finalized_at"
        " FROM cases WHERE status='final' AND substr(finalized_at, 1, 10) BETWEEN ? AND ? ORDER BY finalized_at, id",
        (f.start.isoformat(), f.end.isoformat())).fetchall()
    with_marker = set(PO.results(conn).get(f.marker, {})) if f.marker else None
    out = []
    for r in rows:
        if r[3] not in protocols or (wanted is not None and r[3] not in wanted):
            continue
        if with_marker is not None and r[0] not in with_marker:
            continue
        a = RS._answers(r[5])
        if f.protocol and f.item and f.option:
            v = a.get(f.item)
            if not (v == f.option or (isinstance(v, list) and f.option in v)):
                continue
        out.append(r[0])
    return out


def test_research_count_reads_the_period_along_an_index(lab, protocols):
    from sinoptik import research as RS
    db, u = lab
    conn = db.conn
    pat = u.get("pat") or next(iter(u.values()))
    cases = _signed_cases(db, protocols, pat, 120)
    for i, cid in enumerate(cases):                                       # signed over 120 days, two a day at noon
        day = START + timedelta(days=i // 2)
        conn.execute("UPDATE cases SET finalized_at=? WHERE id=?", (f"{day.isoformat()}T12:00:0{i % 2}", cid))
    conn.commit()
    d = lambda n: START + timedelta(days=n)                               # noqa: E731
    filters = [RS.Filters(d(0), d(59)), RS.Filters(d(10), d(10)), RS.Filters(d(30), d(20)),
               RS.Filters(d(0), d(59), protocol="colorectal_res"), RS.Filters(d(0), d(59), marker="mlh1"),
               RS.Filters(d(0), d(40), marker="double_expressor"),
               RS.Filters(d(0), d(59), protocol="breast_invasive_res", item="er", option="positive"),
               RS.Filters(d(5), d(50), group=getattr(protocols["lung"], "category", None) or "Ostalo")]
    for f in filters:
        ref = _old_select(conn, protocols, RS.Filters(**{**f.__dict__}))
        assert [c["id"] for c in RS.select(conn, protocols, RS.Filters(**{**f.__dict__}))] == ref
        assert RS.count(conn, protocols, RS.Filters(**{**f.__dict__})) == len(ref)
    plan = " ".join(str(r[-1]) for r in conn.execute(
        "EXPLAIN QUERY PLAN SELECT protocol_id, COUNT(*)" + RS._IN_PERIOD + " GROUP BY protocol_id",
        ("2025-01-01", "2025-01-02")))
    assert "idx_cases_final_at" in plan
    # one day of a long history: the count reads that day, not the history
    one = lambda: RS.count(conn, protocols, RS.Filters(d(10), d(10)))     # noqa: E731
    old = lambda: _old_select(conn, protocols, RS.Filters(d(10), d(10)))  # noqa: E731
    assert steps(conn, one, 1) * 5 < steps(conn, old, 1)


# ---------------------------------------------------------------- C51: the local slide index at every opening
def _slide_index_file(path, n: int):
    """n read slides (all six readings and GLM-OCR done), 3 % not filed, as slides_timing.py of the review."""
    import sqlite3

    from sinoptik import slides as SL
    conn = sqlite3.connect(str(path))
    SL.SlideIndex(conn)
    conn.execute("DELETE FROM slide_meta WHERE key = ?", (SL.PARSED_KEY,))   # as an index of an older version
    t0 = datetime(2026, 1, 5, 7, 0, 0)
    rnd = random.Random(1)
    rows = []
    for i in range(n):
        t = t0 + timedelta(seconds=97 * i)
        case, code = f"{1 + i // 5}/26", f"{1 + i % 5:06d}"
        text = f"{case}\n{code}"
        unread = rnd.random() < 0.03
        c, k = (None, None) if unread else (case, code)
        rows.append((f"slide-{t:%Y-%m-%dT%H-%M-%S}-R1-S{1 + i % 12}", t.isoformat(), c, k,
                     "none" if unread else "ocr", "1O7 41" if unread else text, t.isoformat(), c, k, c, k,
                     "x" if unread else text, 1, text, text, "done", text, text, c, k, c, k, c, k, c, k,
                     1700000000.0 + i, "ok", 0))
    with conn:
        conn.executemany(
            "INSERT INTO slide_index (folder, scanned, case_number, code, source, ocr_text, updated_at, case_a, code_a,"
            " case_b, code_b, ocr_text_b, six, ocr_text_a_bw, ocr_text_bw, ocr3_state, ocr_text_c, ocr_text_c_bw,"
            " case_a_bw, code_a_bw, case_b_bw, code_b_bw, case_c, code_c, case_c_bw, code_c_bw, mtime, state, angle)"
            " VALUES (" + ",".join("?" * 29) + ")", rows)
    return conn


def _old_style(conn, folders) -> None:
    """What an older build left: '10 926/26' read as 926/26, a cassette 0EXT2 (written straight, like an older
    program on the indexing computer would)."""
    for i, f in enumerate(folders):
        if i % 2:
            conn.execute("UPDATE slide_index SET code = '0EXT2' WHERE folder = ?", (f,))
        else:
            conn.execute("UPDATE slide_index SET case_number = '926/26', case_a = '926/26', ocr_text = '10 926/26\n"
                         "000001', ocr_text_a_bw = '10 926/26\n000001' WHERE folder = ?", (f,))
    conn.commit()


def _slide_rows(conn):
    cols = [r[1] for r in conn.execute("PRAGMA table_info(slide_index)") if r[1] != "parsed"]
    return conn.execute(f"SELECT {', '.join(cols)} FROM slide_index ORDER BY folder").fetchall()


def test_slide_labels_are_worked_out_once_and_then_only_where_a_row_changed(tmp_path, monkeypatch):
    import shutil
    import sqlite3

    from sinoptik import slides as SL
    calls = [0]
    real = SL.parse_label_text

    def counted(lines):
        calls[0] += 1
        return real(lines)
    monkeypatch.setattr(SL, "parse_label_text", counted)
    n = 3000
    conn = _slide_index_file(tmp_path / "a.db", n)
    folders = [r[0] for r in conn.execute("SELECT folder FROM slide_index ORDER BY folder LIMIT 40")]
    _old_style(conn, folders[:20])
    idx = SL.SlideIndex(conn)                                   # a new version: the whole index once
    assert calls[0] > n * 0.9
    assert conn.execute("SELECT COUNT(*) FROM slide_index WHERE parsed = 0").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM slide_index WHERE case_number = '926/26'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM slide_index WHERE code = '0EXT2'").fetchone()[0] == 0
    calls[0] = 0
    idx.reopen(conn)                                            # the next start, a newly published index: nothing
    SL.SlideIndex(conn)
    assert calls[0] == 0
    # rows an older program changed: only those are worked out again, with the same result as a whole pass
    _old_style(conn, folders[20:40])
    conn.close()
    shutil.copy(tmp_path / "a.db", tmp_path / "b.db")
    conn = sqlite3.connect(str(tmp_path / "a.db"))
    calls[0] = 0
    SL.SlideIndex(conn)
    assert 0 < calls[0] <= 20 * 8                               # up to 6 stored texts a slide, 20 slides
    whole = sqlite3.connect(str(tmp_path / "b.db"))
    whole.execute("DELETE FROM slide_meta WHERE key = ?", (SL.PARSED_KEY,))
    whole.commit()
    SL.SlideIndex(whole)
    assert _slide_rows(conn) == _slide_rows(whole)
    assert conn.execute("SELECT COUNT(*) FROM slide_index WHERE case_number = '926/26' OR code = '0EXT2'"
                        ).fetchone()[0] == 0
    # another program version: the whole index again, once
    monkeypatch.setattr(SL.SlideIndex, "parse_rules", staticmethod(lambda: "other"))
    calls[0] = 0
    SL.SlideIndex(conn)
    assert calls[0] > n * 0.9
    calls[0] = 0
    SL.SlideIndex(conn)
    assert calls[0] == 0


# ---------------------------------------------------------------- C4: „Pretraga” with any number of matches
def test_search_works_for_more_matches_than_sqlite_variables(lab):
    import sqlite3

    from sinoptik import search_export  # noqa: F401 - the export of the result reads the same rows
    db, _u = lab
    conn = db.conn
    n = 2400
    if hasattr(conn, "setlimit"):
        conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 999)    # as after years of work: more cases than variables
    else:                                                             # pragma: no cover - a driver without setlimit
        n = 33_000
    t0 = datetime(2025, 1, 1, 8, 0, 0)
    rows = [(f"{i + 1}/25", f"P-{i}", "breast_invasive_res", "1", "{}", "final" if i % 3 else "draft", "tekst",
             (t0 + timedelta(minutes=i)).isoformat(), (t0 + timedelta(minutes=i)).isoformat(),
             (t0 + timedelta(minutes=i)).isoformat() if i % 3 else None) for i in range(n)]
    with conn:
        conn.executemany("INSERT INTO cases (case_number, patient_id, protocol_id, protocol_version, answers, status,"
                         " report_text, created_at, updated_at, finalized_at) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        ids = [r[0] for r in conn.execute("SELECT id FROM cases WHERE patient_id LIKE 'P-%'")]
        conn.executemany("INSERT INTO case_values (case_id, variable, protocol_id, item_id, code, text)"
                         " VALUES (?, 'growth_var', 'breast_invasive_res', 'growth', 'a', 'A')", [(i,) for i in ids])
    assert len(ids) == n
    newest = [r[0] for r in conn.execute("SELECT id FROM cases WHERE patient_id LIKE 'P-%' ORDER BY updated_at DESC")]
    got = db.search("P-")                                             # every case matches the patient ID
    assert [r["id"] for r in got] == newest[:500]
    assert db.search_values([], limit=100_000) == [r[0] for r in conn.execute(
        "SELECT id FROM cases ORDER BY updated_at DESC")]
    found = db.search_values([{"variable": "growth_var", "op": "=", "value": "a"}], text="P-", status="final",
                             limit=100_000)
    assert found == [i for i in newest if conn.execute("SELECT status FROM cases WHERE id=?", (i,)).fetchone()[0]
                     == "final"]
    assert [r["id"] for r in db.case_rows(found)] == found
    vals = db.values(found, ["growth_var"])
    assert len(vals) == len(found) and all(v == {"growth_var": "A"} for v in vals.values())
