"""Schema 21: „Hitno” – urgent orders are red and on top of every list (sinoptik/hitno.py).

Bojan, 2 Dec 2026: "Red orders with priority go on top of lists" – "All of tabs on all workplaces" – "Red is for
Hitno, only pathologist can mark it like that" – "Everyone who gets orders sees them red and on top".

Covers: the column on every table of orders (new and upgraded databases); the shared sort (urgent first, each list's
own order kept); who may tick and switch the mark (a pathologist or the administrator, on any open order) and its
log; the laboratory board's columns, the doctor's overview and the orders of a case – also after a live refresh and
with the LIMIT of a column; the printed order; the red card and the grey „Nije moguće” card; the check box and the
actions in the windows, hidden from everyone else."""
import os
import sqlite3
from datetime import date, datetime, time, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from PySide6.QtCore import QDate  # noqa: E402
from PySide6.QtWidgets import QLabel  # noqa: E402
from sinoptik import hitno as H  # noqa: E402
from sinoptik import lab as L  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

HISTO_VIEW = ("histo", S.BLOCK_VIEW)


# ---------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("hitno") / "base.db", protocols)


@pytest.fixture
def clock(monkeypatch):
    """sinoptik.lab._now: today from 08:00 on, one minute later at every call (the order of the cards is the
    order in which they were made). The day is frozen for the whole test – for the register and for the board's
    „Završeno” column alike – so a run that crosses midnight UTC does not move the column to the next day while
    the cards were finished on the day the test began."""
    day = date.today()
    state = {"t": datetime.combine(day, time(8, 0))}

    def now():
        state["t"] += timedelta(minutes=1)
        return state["t"].isoformat(timespec="seconds")

    class FrozenDate(date):
        @classmethod
        def today(cls):
            return cls(day.year, day.month, day.day)

    class FrozenQDate(QDate):
        @staticmethod
        def currentDate():
            return QDate(day.year, day.month, day.day)
    from sinoptik.ui import lab_window as LW
    monkeypatch.setattr(L, "_now", now)
    monkeypatch.setattr(L, "date", FrozenDate)
    monkeypatch.setattr(LW, "date", FrozenDate)
    monkeypatch.setattr(LW, "QDate", FrozenQDate)
    return state


@pytest.fixture
def lab(base, protocols, tmp_path, clock):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    try:
        db.conn.close()
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])



@pytest.fixture
def said(qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    texts = []
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: texts.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: texts.append(a[2]) or QMessageBox.Yes)
    return texts


@pytest.fixture
def made(qapp):
    """Windows a test opens; closed at the end."""
    from PySide6.QtWidgets import QApplication
    windows = []
    yield windows
    for w in windows:
        t = getattr(w, "_timer", None)
        if t is not None:
            t.stop()
        w.close()
        f = getattr(w, "_activity", None)
        if f is not None:
            QApplication.instance().removeEventFilter(f)


def _view(db, user, block, case=None, **kw) -> int:
    return S.order(db, user, HISTO_VIEW, case, block=block, **kw)


def _ids(rows) -> list[int]:
    return [r["id"] for r in rows]


# ---------------------------------------------------------------- the column and the schema
def test_new_database_has_the_column_on_every_table_of_orders(lab):
    db, _u = lab
    from sinoptik import external, scanner_orders
    from sinoptik.imaging_orders import OrderStore
    from sinoptik.thyroid_orders import NmOrderStore
    OrderStore(db.conn)
    NmOrderStore(db.conn)
    scanner_orders.ensure(db.conn)
    external.create(db.conn)
    from sinoptik import orads_orders                 # v0.143.0: the O-RADS orders (order_sources, hitno=True)
    orads_orders.ensure(db.conn)
    from sinoptik import lirads_orders                # v0.145.0: the LI-RADS liver biopsy orders (hitno=True)
    lirads_orders.ensure(db.conn)
    assert SCHEMA_VERSION == 22
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == 22
    for table in H.TABLES:
        cols = {r[1]: r for r in db.conn.execute(f"PRAGMA table_info({table})")}
        assert H.COLUMN in cols, table
        assert cols[H.COLUMN][2] == "INTEGER" and cols[H.COLUMN][3] == 1 and cols[H.COLUMN][4] == "0", table


def test_upgrade_from_schema_20_adds_the_column_and_keeps_the_orders(base, protocols, tmp_path, clock):
    db, u = S.fresh(base, tmp_path, protocols)
    from sinoptik import external, scanner_orders
    from sinoptik.imaging_orders import OrderStore
    from sinoptik.thyroid_orders import NmOrderStore
    OrderStore(db.conn)
    NmOrderStore(db.conn)
    scanner_orders.ensure(db.conn)
    external.create(db.conn)
    from sinoptik import orads_orders                 # v0.143.0: the O-RADS orders (order_sources, hitno=True)
    orads_orders.ensure(db.conn)
    from sinoptik import lirads_orders                # v0.145.0: the LI-RADS liver biopsy orders (hitno=True)
    lirads_orders.ensure(db.conn)
    oid = _view(db, u["pat"], "A1")
    for table in H.TABLES:                            # as a database of v0.66 (schema 20) has them
        db.conn.execute(f"ALTER TABLE {table} DROP COLUMN {H.COLUMN}")
    db.conn.execute("PRAGMA user_version = 20")
    db.conn.commit()
    db.conn.close()
    db = CaseDB(tmp_path / "lab.db", protocols)
    try:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == 22
        for table in H.TABLES:
            assert H.COLUMN in {r[1] for r in db.conn.execute(f"PRAGMA table_info({table})")}, table
        o = db.lab.get(oid)
        assert o["status"] == "ordered" and o[H.COLUMN] == 0 and o["block"] == "A1"
        assert H.add_columns(db.conn) == []           # every start: nothing more to add
    finally:
        db.conn.close()


def test_add_columns_skips_tables_that_do_not_exist():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE lab_orders (id INTEGER PRIMARY KEY)")
    assert H.add_columns(conn) == ["lab_orders"]
    assert H.add_columns(conn) == []
    conn.execute("INSERT INTO lab_orders (id) VALUES (1)")
    assert conn.execute("SELECT hitno FROM lab_orders").fetchone() == (0,)


# ---------------------------------------------------------------- the shared sort
def test_first_puts_urgent_rows_on_top_and_keeps_the_order_inside_both_groups():
    rows = [{"id": i, "hitno": h} for i, h in ((1, 0), (2, 1), (3, 0), (4, 1), (5, 0))]
    assert _ids(H.first(rows)) == [2, 4, 1, 3, 5]
    assert _ids(H.first(rows, urgent=lambda r: r["hitno"] and r["id"] > 2)) == [4, 1, 2, 3, 5]
    assert H.first([]) == []
    assert H.order_sql() == "hitno DESC"
    assert H.order_sql("o.", "o.status = 'x'") == "CASE WHEN o.hitno = 1 AND (o.status = 'x') THEN 0 ELSE 1 END"


# ---------------------------------------------------------------- who may tick and switch it
def test_only_a_pathologist_or_the_administrator_ticks_hitno(lab):
    db, u = lab
    a = _view(db, u["pat"], "A1", hitno=True)
    b = _view(db, u["admin"], "B1", hitno=True)
    assert db.lab.get(a)[H.COLUMN] == 1 and db.lab.get(b)[H.COLUMN] == 1
    assert [h["action"] for h in db.lab.history(a)] == ["naručeno", H.ON_ACTION]
    with pytest.raises(L.LabError, match="samo patolog"):          # a resident only proposes, without the mark
        _view(db, u["rez"], "C1", hitno=True)
    with pytest.raises(L.LabError, match="samo patolog"):          # the technician types a paper Uputnica
        db.lab.create_many(case_number="555/26", service_id=S.services(db)[HISTO_VIEW], user=u["his"],
                           parts=[("D1", ())], pathologist="dr Petar Petrović", pathologist_user="pat", paper=True,
                           hitno=True)
    assert H.may_set(u["pat"]) and H.may_set(u["pat2"]) and H.may_set(u["admin"])
    assert not any(H.may_set(u[n]) for n in ("rez", "imu", "his", "oba"))


def test_any_pathologist_switches_it_on_any_open_order_and_it_is_logged(lab):
    db, u = lab
    paper = db.lab.create_many(case_number="555/26", service_id=S.services(db)[HISTO_VIEW], user=u["his"],
                               parts=[("D1", ())], pathologist="dr Petar Petrović", pathologist_user="pat",
                               paper=True)[0]
    proposal = _view(db, u["rez"], "C1")
    for oid in (paper, proposal):
        assert db.lab.set_hitno(oid, u["pat2"], True) is True      # not his order, still his to mark
        assert db.lab.set_hitno(oid, u["pat2"], True) is False     # already so: nothing written
        last = db.lab.history(oid)[-1]
        assert (last["action"], last["user"], last["name"]) == (H.ON_ACTION, "pat2", "dr Jelena Jovanović")
        assert last["at"]
    for who in ("his", "rez", "imu"):
        with pytest.raises(L.LabError, match="samo patolog"):
            db.lab.set_hitno(paper, u[who], False)
    db.lab.set_hitno(paper, u["admin"], False)
    assert db.lab.get(paper)[H.COLUMN] == 0 and db.lab.history(paper)[-1]["action"] == H.OFF_ACTION
    # the resident who changes his proposal leaves the mark as the pathologist set it
    db.lab.update_proposal(proposal, u["rez"], block="C2", hitno=False)
    assert db.lab.get(proposal)[H.COLUMN] == 1
    db.lab.update_proposal(proposal, u["pat"], block="C3", hitno=False)
    assert db.lab.get(proposal)[H.COLUMN] == 0 and db.lab.history(proposal)[-1]["action"] == H.OFF_ACTION
    db.lab.set_hitno(proposal, u["pat"], True)
    db.lab.confirm(proposal, u["pat"])                              # the mark stays when it is confirmed
    assert db.lab.get(proposal)[H.COLUMN] == 1


def test_a_closed_order_keeps_its_mark_but_it_is_no_longer_switched(lab):
    db, u = lab
    oid = _view(db, u["pat"], "A1", hitno=True)
    db.lab.take(oid, u["his"])
    db.lab.finish(oid, u["his"])
    assert not db.lab.may_switch_hitno(u["pat"], db.lab.get(oid))
    with pytest.raises(L.LabConflict):
        db.lab.set_hitno(oid, u["pat"], False)
    assert db.lab.get(oid)[H.COLUMN] == 1


# ---------------------------------------------------------------- the lists
def test_board_columns_put_urgent_cards_first_in_their_own_order(lab):
    db, u = lab
    a, b, c, d = (_view(db, u["pat"], blk) for blk in ("A1", "B1", "C1", "D1"))
    assert _ids(db.lab.board("histo")["ordered"]) == [a, b, c, d]          # oldest first, as before
    db.lab.set_hitno(c, u["pat"], True)
    db.lab.set_hitno(d, u["pat"], True)
    assert _ids(db.lab.board("histo")["ordered"]) == [c, d, a, b]
    for oid in (a, b, c, d):
        db.lab.take(oid, u["his"])
    assert _ids(db.lab.board("histo")["working"]) == [c, d, a, b]
    db.lab.finish(a, u["his"])
    db.lab.finish(c, u["his"])
    assert _ids(db.lab.board("histo")["done"]) == [c, a]                   # the urgent one on top here too


def test_an_urgent_card_is_never_the_one_left_out_by_the_limit(lab):
    db, u = lab
    first = [_view(db, u["pat"], f"A{i}") for i in range(1, 5)]
    late = _view(db, u["pat"], "Z9", hitno=True)
    data = db.lab.board("histo", limit=3)
    assert _ids(data["ordered"]) == [late, *first[:2]] and data["total"]["ordered"] == 5


def test_overview_and_case_orders_put_open_urgent_orders_first(lab):
    db, u = lab
    case = S.new_case(db, u["pat"])
    done = _view(db, u["pat"], "A1", case, hitno=True)
    plain = _view(db, u["pat"], "B1", case)
    urgent = _view(db, u["pat"], "C1", case)
    proposal = _view(db, u["rez"], "D1", case)
    db.lab.take(done, u["his"])
    db.lab.finish(done, u["his"])
    before = _ids(db.lab.for_case(case["case_id"]))
    assert before == [proposal, urgent, plain, done]                       # proposals, open, then closed
    db.lab.set_hitno(urgent, u["pat"], True)
    assert _ids(db.lab.for_case(case["case_id"])) == [urgent, proposal, plain, done]   # the finished one stays down
    own = db._own(u["pat"], "c.")
    assert _ids(db.lab.overview(u["pat"], own)) == [urgent, proposal, plain, done]
    assert _ids(db.lab.overview(u["pat"], own, open_only=True)) == [urgent, proposal, plain]


def test_printed_order_says_hitno_at_the_top(lab):
    db, u = lab
    oid = _view(db, u["pat"], "A1", hitno=True)
    html = L.order_html(db.lab.get(oid))
    assert H.BADGE in html and html.index(H.BADGE) < html.index("Narudžbenica za dodatnu obradu")
    assert H.BADGE not in L.order_html(db.lab.get(_view(db, u["pat"], "B1")))


# ---------------------------------------------------------------- the colours
def test_red_is_only_for_hitno_and_nije_moguce_is_grey(qapp):
    from PySide6.QtGui import QColor
    from sinoptik.ui import theme
    for which in (theme.LIGHT, theme.DARK):
        t = theme.TOKENS[which]
        red, grey = QColor(t["card_hitno_bg"]), QColor(t["card_impossible_bg"])
        assert red.red() > red.blue() and red.red() > red.green(), which          # reddish
        assert max(grey.red(), grey.green(), grey.blue()) - min(grey.red(), grey.green(), grey.blue()) <= 16, which
        qss = theme.stylesheet(which)
        assert f'QFrame#labCard[hitno="true"] {{ background: {t["card_hitno_bg"]}' in qss
        assert "QLabel#hitnoBadge" in qss and t["alarm"] in qss
    # the urgent rule comes after the rules of the states, so it wins on a yellow or white card
    qss = theme.stylesheet(theme.LIGHT)
    assert qss.index('labCard[hitno="true"]') > qss.index('labCard[state="impossible"]')


# ---------------------------------------------------------------- the windows
def test_board_card_is_red_with_the_mark_and_only_the_pathologist_sees_the_action(lab, said, made):
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    plain = _view(db, u["pat"], "A1")
    urgent = _view(db, u["pat"], "B1", hitno=True)
    w = LabWindow(db, u["his"], standalone=True)
    made.append(w)
    cards = w.columns["ordered"].cards
    assert [c.order["id"] for c in cards] == [urgent, plain]
    red, other = cards
    assert red.property("hitno") is True and other.property("hitno") is False
    assert [b.text() for b in red.findChildren(QLabel, "hitnoBadge")] == [H.BADGE]
    assert other.findChild(QLabel, "hitnoBadge") is None
    assert "more" not in red.buttons                                       # the technician cannot switch it

    a = LabWindow(db, u["admin"], standalone=True)
    made.append(a)
    first = a.columns["ordered"].cards[1]                                  # the plain one
    actions = [x.text() for x in first.buttons["more"].menu().actions()]
    assert actions == [H.SET_TEXT]
    first.buttons["more"].menu().actions()[0].trigger()
    assert db.lab.get(plain)[H.COLUMN] == 1
    # both urgent now: among them the board's own order again, the oldest first
    assert [c.order["id"] for c in a.columns["ordered"].cards] == [plain, urgent]
    assert all(c.property("hitno") for c in a.columns["ordered"].cards)


def test_board_follows_a_mark_set_on_another_computer(lab, said, made):
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    a, b = _view(db, u["pat"], "A1"), _view(db, u["pat"], "B1")
    w = LabWindow(db, u["his"], standalone=True)
    made.append(w)
    assert [c.order["id"] for c in w.columns["ordered"].cards] == [a, b]
    db.lab.set_hitno(b, u["pat"], True)                # the pathologist, at his PC
    w.reload()                                         # the next tick of the live refresh
    assert [c.order["id"] for c in w.columns["ordered"].cards] == [b, a]
    assert w.columns["ordered"].cards[0].property("hitno") is True
    db.lab.take(b, u["his"])
    w.reload()
    assert [c.order["id"] for c in w.columns["working"].cards] == [b]
    assert w.columns["working"].cards[0].property("hitno") is True
    db.lab.finish(b, u["his"])
    w.reload()
    assert w.columns["done"].cards[0].property("hitno") is False        # finished: no longer red, the mark stays
    assert w.columns["done"].cards[0].findChild(QLabel, "hitnoBadge") is not None


def test_overview_shows_hitno_first_and_switches_it(lab, said, made, tmp_path):
    from sinoptik.ui import lab_orders as LO
    db, u = lab
    case = S.new_case(db, u["pat"])
    plain = _view(db, u["pat"], "A1", case)
    urgent = _view(db, u["pat"], "B1", case, hitno=True)
    w = S.fake_window(db, u["pat"], tmp_path, case)
    d = LO.LabOverviewDialog(w)
    made.extend([w, d])
    col = d.HITNO_COLUMN
    assert d.table.horizontalHeader().visualIndex(col) == 0                  # shown first
    assert [o["id"] for o in d._rows] == [urgent, plain]
    assert d.table.item(0, col).text() == H.BADGE and d.table.item(1, col).text() == ""
    assert d.b_hitno.isVisibleTo(d)
    d.table.selectRow(1)
    assert d.b_hitno.text() == H.SET_TEXT and d.b_hitno.isEnabled()
    d.b_hitno.click()
    assert db.lab.get(plain)[H.COLUMN] == 1
    assert {d.table.item(i, col).text() for i in range(2)} == {H.BADGE}

    rw = S.fake_window(db, u["rez"], tmp_path, case)
    r = LO.LabOverviewDialog(rw)                       # the resident sees the mark, not the button
    made.extend([rw, r])
    assert not r.b_hitno.isVisibleTo(r)
    r.table.selectRow(0)
    assert not r.b_hitno.isEnabled()


def test_strip_has_the_box_for_the_pathologist_only(lab, said, made, tmp_path, monkeypatch):
    from sinoptik.ui import lab_orders as LO
    db, u = lab
    monkeypatch.setattr(LO, "ask_send", lambda *a, **k: "electronic")
    case = S.new_case(db, u["pat"])
    w = S.fake_window(db, u["pat"], tmp_path, case)
    p = LO.LabOrderPanel(w)
    w.setCentralWidget(p)
    made.append(w)
    p.set_case(case["case_id"])
    assert p.hitno.isVisibleTo(p) and p.hitno.text() == H.LABEL
    p.service.setCurrentIndex(next(i for i in range(p.service.count())
                                   if (p.service.itemData(i) or {}).get("name") == S.BLOCK_VIEW
                                   and p.service.itemData(i)["lab"] == "histo"))
    p.block.setText("A1")
    p.hitno.setChecked(True)
    p.send()
    [o] = db.lab.for_case(case["case_id"])
    assert o[H.COLUMN] == 1 and not p.hitno.isChecked()                  # the form is empty again
    assert p.track_inner.findChild(QLabel, "hitnoBadge") is not None

    rw = S.fake_window(db, u["rez"], tmp_path, case)
    r = LO.LabOrderPanel(rw)
    rw.setCentralWidget(r)
    made.append(rw)
    assert not r.hitno.isVisibleTo(r)


def test_ui_option_is_the_pathologists_and_classified_for_the_workplaces():
    from sinoptik import auth as A
    from sinoptik import workplace as W
    assert A.UI_OPTIONS[H.UI_OPTION] == (H.PERMISSION,)
    assert A.PERMISSIONS[H.PERMISSION] == {"admin", "pathologist"}
    assert H.UI_OPTION in W.ROLE_OPTIONS[W.PATHOLOGIST]
    assert H.UI_OPTION not in W.ROLE_OPTIONS[W.LAB] and H.UI_OPTION not in W.ROLE_OPTIONS[W.MAKROSKOP]
