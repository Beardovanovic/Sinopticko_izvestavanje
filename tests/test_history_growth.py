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
