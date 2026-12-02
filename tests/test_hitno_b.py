"""„Hitno”, part B (schema 21; part A is tests/test_hitno.py): the urgent mark on the orders for the scanner, the
biopsy orders of the Centar za imidžing dijagnostiku, and the Spoljašnji materijal reception list.

Bojan, 2 Dec 2026: "Red is for Hitno, only pathologist can mark it like that" – "Everyone who gets orders sees them
red and on top". The coordinator's design (2 Dec): a pathologist or the Administrator marks a Skener card (also on
the Skener PC) and an imaging order (the Administrator's board, the pathologist's „Radiologija” tab); the receiving
lists show it red with HITNO and on top. Spoljašnji materijal gets no marking place of its own: its reception list
reads the mark of the receipt's Histolab card, never a copy of it."""
import os
import sqlite3

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as LS  # noqa: E402
from sinoptik import external as X  # noqa: E402
from sinoptik import hitno as H  # noqa: E402
from sinoptik import imaging as I  # noqa: E402
from sinoptik import imaging_orders as IO  # noqa: E402
from sinoptik import live, workplace  # noqa: E402
from sinoptik import scanner_orders as SO  # noqa: E402
from sinoptik import slides as SL  # noqa: E402
from sinoptik.auth import User, ui_visible  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

from tests.test_imaging import PW, _complete, _users  # noqa: E402

FOLDERS = [f"slide-2026-12-02T08-0{i}-00-R1-S{i}" for i in range(1, 5)]


def _user(role, name=None):
    return User(1, name or role, name or role, "", role, "", True, False)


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
    return texts


@pytest.fixture
def no_role():
    workplace.set_current(None)
    yield
    workplace.set_current(None)


# ---------------------------------------------------------------- Skener
@pytest.fixture
def shared(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "baza.db"))
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    workplace.create(conn)
    live.create(conn)
    SO.ensure(conn)
    for i, f in enumerate(FOLDERS):
        conn.execute("INSERT INTO scanner_orders (folder, scanned, created_at, reason) VALUES (?, ?, ?, ?)",
                     (f, f"2026-12-02T08:0{i + 1}:00", f"2026-12-02T08:1{i}:00Z", SO.UNREADABLE))
    conn.commit()
    yield conn
    conn.close()


def test_scanner_only_pathologist_or_admin_mark_and_it_is_logged(shared, no_role):
    before = live.counters(shared)["scanner"]
    for role in ("technician", "resident", "radiologist"):
        with pytest.raises(ValueError):
            SO.set_hitno(shared, FOLDERS[2], _user(role), True)
    assert [o["folder"] for o in SO.open_orders(shared)] == FOLDERS                 # scan order, nothing changed
    assert SO.set_hitno(shared, FOLDERS[2], _user("pathologist", "pat"), True)
    assert not SO.set_hitno(shared, FOLDERS[2], _user("pathologist", "pat"), True)  # already so
    assert SO.set_hitno(shared, FOLDERS[3], _user("admin", "admin"), True)
    assert live.counters(shared)["scanner"] > before                               # every board follows
    assert [o["folder"] for o in SO.open_orders(shared)] == [FOLDERS[2], FOLDERS[3], FOLDERS[0], FOLDERS[1]]
    assert SO.set_hitno(shared, FOLDERS[2], _user("pathologist", "pat"), False)
    assert [(r["user"], r["action"]) for r in SO.hitno_log(shared, FOLDERS[2])] == [
        ("pat", H.ON_ACTION), ("pat", H.OFF_ACTION)]
    SO.finish(shared, FOLDERS[3], "teh", SO.RESCANNED)
    with pytest.raises(SO.OrderGone):
        SO.set_hitno(shared, FOLDERS[3], _user("admin"), False)                    # finished: no more changes


def test_scanner_workplace_offers_the_mark_to_pathologists_only(no_role):
    assert H.UI_OPTION in workplace.ROLE_OPTIONS[workplace.SCANNER]
    from sinoptik.ui import hitno as hitno_ui
    workplace.set_current(workplace.SCANNER, "SKENER-PC")
    try:
        assert hitno_ui.may_set(_user("pathologist")) and hitno_ui.may_set(_user("admin"))
        assert not hitno_ui.may_set(_user("technician")) and not hitno_ui.may_set(_user("resident"))
        assert not ui_visible(_user("technician"), "lab_board")                   # nothing else of the lab here
    finally:
        workplace.set_current(None)


class _DB:
    def __init__(self, conn):
        self.conn = conn

    def setting(self, key):
        r = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return r[0] if r else None


def _board(tmp_path, shared, user):
    from sinoptik.ui.scanner_board import ScannerBoard
    idx = SL.SlideIndex(sqlite3.connect(str(tmp_path / "preparati.db")), shared=shared)
    return ScannerBoard(_DB(shared), user, standalone=False, index=idx, read=lambda *a: None)


def _cards_in_order(board):
    lay = board.list_lay
    return [lay.itemAt(i).widget().folder for i in range(lay.count()) if lay.itemAt(i).widget() is not None]


def test_scanner_board_card_red_on_top_and_live(tmp_path, shared, qapp, said, no_role):
    workplace.set_current(workplace.SCANNER, "SKENER-PC")
    pat, teh = _user("pathologist", "pat"), _user("technician", "teh")
    b, other = _board(tmp_path, shared, pat), _board(tmp_path, shared, teh)
    try:
        card = b.cards[FOLDERS[1]]
        assert card.hitno_btn.isVisibleTo(b) and card.hitno_btn.text() == H.SET_TEXT
        assert not other.cards[FOLDERS[1]].hitno_btn.isVisibleTo(other)              # technicians only see it
        assert not card.badge.isVisibleTo(b) and not card.property("hitno")
        assert card.switch_hitno()
        assert card.property("hitno") and card.badge.isVisibleTo(b) and card.hitno_btn.text() == H.UNSET_TEXT
        assert _cards_in_order(b) == [FOLDERS[1], FOLDERS[0], FOLDERS[2], FOLDERS[3]]
        other._tick()                                                                 # the other Skener PC
        oc = other.cards[FOLDERS[1]]
        assert oc.property("hitno") and oc.badge.isVisibleTo(other)
        assert _cards_in_order(other) == [FOLDERS[1], FOLDERS[0], FOLDERS[2], FOLDERS[3]]
        assert other.cards[FOLDERS[1]] is oc                                           # moved, not rebuilt
        assert b.cards[FOLDERS[1]].switch_hitno() and not b.cards[FOLDERS[1]].property("hitno")
        assert _cards_in_order(b) == FOLDERS
        SO.finish(shared, FOLDERS[2], "teh", SO.RESCANNED)                             # finished meanwhile
        assert not b.cards[FOLDERS[2]].switch_hitno() and "više nije otvorena" in said[-1]
    finally:
        workplace.set_current(None)
        for w in (b, other):
            w.close()
            w.deleteLater()


# ---------------------------------------------------------------- imaging
@pytest.fixture
def idb(tmp_path):
    d = CaseDB(tmp_path / "img.db", {})
    yield d
    d.conn.close()


def _orders(db, u):
    r = I.ImagingStore(db.conn).save(_complete(), u["rad"])
    s = IO.OrderStore(db.conn)
    made = []
    for n, times in ((1, {}), (2, {"taken_at": "2026-12-02T09:38", "formalin_at": "2026-12-02T09:40"}), (1, {})):
        o = s.new_for(r["id"], n)
        o["answers"].update({"o_needle": "14 G", "o_cores": 4, "o_clip": "Da", "o_calc": "Nije rađeno"})
        o.update(times)
        made.append(s.save(o, u["rad"]))
    return r, s, made


def test_imaging_only_pathologist_or_admin_mark_waiting_orders(idb):
    u = _users(idb)
    _r, s, (a, b, c) = _orders(idb, u)
    for who in ("rad", "teh"):
        with pytest.raises(IO.OrderError):
            s.set_hitno(c["id"], u[who], True)
    assert [o["id"] for o in s.board()["ordered"]] == [a["id"], c["id"]]
    assert s.set_hitno(c["id"], u["pat"], True) and not s.set_hitno(c["id"], u["pat"], True)
    assert s.set_hitno(b["id"], u["admin"], True)
    board = s.board()
    assert [o["id"] for o in board["ordered"]] == [c["id"], a["id"]] and board["biopsied"][0]["id"] == b["id"]
    assert [o["id"] for o in s.of_patient("104242", open_only=True)] == [c["id"], b["id"], a["id"]]
    assert [(x["user"], x["action"]) for x in s.log(c["id"])][-1] == ("pat", H.ON_ACTION)
    s.receive(b["id"], idb.users, "teh", PW, 4)
    with pytest.raises(IO.OrderError):
        s.set_hitno(b["id"], u["admin"], False)                       # received: the hurry is over
    assert s.set_hitno(a["id"], u["pat"], True)
    assert [o["id"] for o in s.of_patient("104242")] == [c["id"], a["id"], b["id"]]   # b no longer pulled up
    s.cancel(a["id"], u["rad"], "nije potrebno")
    with pytest.raises(IO.OrderError):
        s.set_hitno(a["id"], u["pat"], False)


def test_imaging_board_card_and_reception_list(idb, qapp, said, no_role):
    from PySide6.QtWidgets import QLabel, QToolButton
    from sinoptik.ui import imaging_orders as OU
    u = _users(idb)
    _r, s, (a, b, c) = _orders(idb, u)
    w = OU.ImagingBoard(idb, u["admin"])
    try:
        card = w.columns["ordered"].cards.itemAt(1).widget()
        assert card.order["id"] == c["id"] and not card.property("hitno")
        menu = card.findChild(QToolButton).menu()
        act = next(x for x in menu.actions() if x.text() == H.SET_TEXT)
        act.trigger()
        top = w.columns["ordered"].cards.itemAt(0).widget()
        assert top.order["id"] == c["id"] and top.property("hitno")
        assert H.BADGE in [lab.text() for lab in top.findChildren(QLabel)]
        assert H.UNSET_TEXT in [x.text() for x in top.findChild(QToolButton).menu().actions()]
        w.history(top.order)
        assert "označena kao hitna" in said[-1]
    finally:
        w.close()
        w.deleteLater()
    d = OU.ReceiveDialog(idb, u["teh"])
    try:
        d.pid.setText("104242")
        d.find()
        assert d.list.item(0).data(OU.Qt.UserRole)["id"] == c["id"]
        assert d.list.item(0).text().startswith(f"{H.BADGE} · {c['number']}")
        assert not d.list.item(1).text().startswith(H.BADGE)
    finally:
        d.deleteLater()


def test_pathologist_marks_from_the_radiology_tab(tmp_path, qapp, said, no_role):
    from sinoptik.ui.radiology_tab import RadiologyPanel
    db = CaseDB(tmp_path / "rad.db", load_all(LS.ROOT / "protocols"))
    try:
        u = _users(db)
        r = I.ImagingStore(db.conn).finalize(_complete(), u["rad"], {"rad": "dr Ivana Ivić"})
        s = IO.OrderStore(db.conn)
        o = s.new_for(r["id"], 1)
        o["answers"].update({"o_needle": "14 G", "o_cores": 4})
        o = s.save(o, u["rad"])
        for who, shown in (("teh", False), ("rad", False), ("pat", True), ("admin", True)):
            p = RadiologyPanel(db, user=u[who])
            try:
                p.set_patient("104242")
                assert p.hitno_btn.isVisibleTo(p) is shown, who
            finally:
                p.deleteLater()
        p = RadiologyPanel(db, user=u["pat"])
        try:
            p.set_patient("104242")
            acts = p.hitno_menu.actions()
            assert [x.text() for x in acts] == [f"{H.SET_TEXT}: uputnica {o['number']}"]
            acts[0].trigger()
            assert s.get(o["id"])[H.COLUMN] == 1
            assert p.orders.text().startswith(f"{H.BADGE} · Uputnica {o['number']}")
            assert p.hitno_menu.actions()[0].text().startswith(H.UNSET_TEXT)
            s.receive(o["id"], db.users, "teh", PW, 4)
            p._show()
            assert not p.hitno_btn.isVisibleTo(p) and not p.orders.text().startswith(H.BADGE)
        finally:
            p.deleteLater()
    finally:
        db.conn.close()


def test_main_window_gives_the_tab_its_user():
    from pathlib import Path
    main = (Path(__file__).resolve().parents[1] / "sinoptik" / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "RadiologyPanel(self.db, user=self.user)" in main and "self.radiology.user = user" in main


# ---------------------------------------------------------------- Spoljašnji materijal
@pytest.fixture(scope="module")
def protocols():
    return load_all(LS.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return LS.template(tmp_path_factory.mktemp("hitno_b") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path):
    db, u = LS.fresh(base, tmp_path, protocols)
    yield db, u
    try:
        db.conn.close()
    except Exception:  # noqa: BLE001
        pass


def _hand(db, user, number):
    return X.hand_over(db.conn, user, number=number, kind="konsultacija", sender="Opšta bolnica Proba",
                       slide_marks="H-1/26", block_marks="H-1/26", slides=1, blocks=1)


def test_external_list_reads_the_mark_of_the_histolab_card(lab, qapp, no_role):
    from sinoptik.ui.external import HITNO_COLUMN, ExternalWindow
    db, u = lab
    first = _hand(db, u["his"], "601/26")
    second = _hand(db, u["his"], "602/26")
    assert [r["case_number"] for r in X.of_day(db.conn)] == ["602/26", "601/26"]          # newest first
    assert not any(r[X.URGENT] for r in X.of_day(db.conn))
    win = ExternalWindow(db, u["his"], standalone=False)
    try:
        assert win.today.horizontalHeader().visualIndex(HITNO_COLUMN) == 0
        assert db.lab.set_hitno(first["order_id"], u["pat"], True)        # the pathologist marks the card
        rows = X.of_day(db.conn)
        assert [(r["case_number"], r[X.URGENT]) for r in rows] == [("601/26", True), ("602/26", False)]
        assert all(r[H.COLUMN] == 0 for r in rows)                        # no second copy of the mark
        win._live_changed({live.LAB})                                     # lab_log: the window follows
        assert win.today.item(0, 1).text() == "601/26" and win.today.item(0, HITNO_COLUMN).text() == H.BADGE
        assert win.today.item(1, HITNO_COLUMN).text() == ""
        db.lab.take(first["order_id"], u["his"])
        db.lab.finish(first["order_id"], u["his"])                        # finished: the hurry is over
        assert [r["case_number"] for r in X.of_day(db.conn)] == ["602/26", "601/26"]
        assert second["order_id"] != first["order_id"]
    finally:
        win.close()
        win.deleteLater()
