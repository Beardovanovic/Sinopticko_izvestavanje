"""The registry of order sources (order_sources.py; coordinator's O-RADS/LI-RADS plan, step 1, Bojan "Go" 10 Dec
2026): the two sources the program had by name – the Centar za imidžing dijagnostiku and Nuklearna medicina – are
registered with exactly their old behaviour, and a third source registered only here (a test source, never in the
program) works through the CaseDB.save guard, the link line, the order's log, „Hitno”, the local-DB import report,
the cytology bench, the fixation times and „Novi slučaj po uputnici”, without a branch of its own anywhere."""
import os
import sqlite3
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import cyto_bench as CB  # noqa: E402
from sinoptik import dbmerge, fixation  # noqa: E402
from sinoptik import hitno as H  # noqa: E402
from sinoptik import order_links as L  # noqa: E402
from sinoptik import order_sources as OS  # noqa: E402
from sinoptik.auth import AuthError  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402
from tests.test_imaging import _users  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
KEY = "probni"
SEROUS = frozenset({"cy_serous"})
WHAT = "samo citologija seroznih tečnosti (probni izvor)"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture
def db(tmp_path, protocols):
    d = CaseDB(tmp_path / "sources.db", protocols)
    yield d
    d.conn.close()


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- a third source, only in these tests
TABLE_SQL = """
CREATE TABLE IF NOT EXISTS probni_orders (id INTEGER PRIMARY KEY, number TEXT, status TEXT DEFAULT 'ordered',
                                         patient_id TEXT, taken_at TEXT, formalin_at TEXT);
CREATE TABLE IF NOT EXISTS probni_order_log (id INTEGER PRIMARY KEY, order_id INTEGER, at TEXT, user TEXT,
                                            action TEXT, reason TEXT);
"""


class _Store:
    """Its tables are made by _tables() before use (no DDL here: the store is also read inside CaseDB.save)."""
    def __init__(self, conn):
        self.conn = conn

    def get(self, order_id):
        r = self.conn.execute("SELECT * FROM probni_orders WHERE id=?", (order_id,)).fetchone()
        return dict(r) if r else None

    def new(self, number, **kw):
        with self.conn:
            cur = self.conn.execute("INSERT INTO probni_orders (number, patient_id, taken_at, formalin_at) "
                                    "VALUES (?,?,?,?)", (number, kw.get("patient_id", "104242"),
                                                         kw.get("taken_at"), kw.get("formalin_at")))
        return self.get(cur.lastrowid)


def _tables(conn):
    conn.executescript(TABLE_SQL)


def _start(conn, order):
    return {"protocol": "cy_serous", "answers": {}, "case_number": ""}


def _fixation(order):
    return {"removed_at": order["taken_at"]} if order.get("taken_at") else None


@pytest.fixture
def third():
    src = OS.register(OS.Source(
        key=KEY, name="Probni centar", order_table="probni_orders", store=_Store, log_table="probni_order_log",
        allowed=lambda order: SEROUS, what_allowed={SEROUS: WHAT}, tab="Probna kartica", start=_start,
        fixation=_fixation, labels={"probni_orders": "probni uputi", "probni_order_log": "probni uputi"},
        cyto_rank=5))
    try:
        yield src
    finally:
        OS.unregister(KEY)
    assert OS.get(KEY) is None


def _case(db, number, protocol, user, case_id=None):
    return db.save(case_id, {"case_number": number, "patient_id": "104242"}, db.protocols[protocol], {}, "tekst",
                   "draft", user=user)


# ================================================================ the two built-in sources, as they were
def test_built_in_sources_keep_their_old_names_and_rules():
    built_in = ("img", "nm")                             # v0.143.0: the O-RADS source is registered beside them
    assert {k: v for k, v in L.SOURCES.items() if k in built_in} == {"img": "Centar za imidžing dijagnostiku",
                                                                       "nm": "Nuklearna medicina"}
    assert {k: v for k, v in L.WHAT_ALLOWED.items() if k not in OS.get("orads").what_allowed
                                                 and k not in OS.get("lirads").what_allowed} == {
        L.BREAST_BX: "samo CAP protokoli biopsije dojke (invazivni karcinom ili DCIS)",
        L.BREAST_BX | L.LYMPH_NODE: "CAP protokoli biopsije dojke ili obrazac limfnog čvora",
        L.THYROID_CYTOLOGY: "samo Betezda citologija štitaste žlezde",
        L.BREAST_CYTOLOGY: "samo citologija dojke (Jokohama sistem)"}
    assert L.allowed_for_order(L.NM, None) == L.THYROID_CYTOLOGY and L.allowed_for_order(L.IMG, None) is None
    assert L.allowed_for_order("nepoznat", {"answers": {}}) is None
    assert (L.source_tab(L.IMG), L.source_tab(L.NM), L.source_tab("nepoznat")) == \
        ("Radiologija", "Nuklearna medicina", "Radiologija")
    assert L.source_name("nepoznat") == "" and L.what_allowed(None) == ""
    assert set(H.TABLES) - {"orads_orders", "lirads_orders"} == {"lab_orders", "imaging_orders", "scanner_orders", "external_cases",
                                                "nm_orders"}
    labels = dbmerge.LABELS
    assert {t: labels[t] for t in ("imaging_reports", "imaging_orders", "imaging_log", "imaging_order_log",
                                   "nm_reports", "nm_orders", "nm_log", "nm_order_log", "order_cases")} == {
        "imaging_reports": "nalazi imidžinga", "imaging_orders": "uputi imidžinga", "imaging_log": "nalazi imidžinga",
        "imaging_order_log": "uputi imidžinga", "nm_reports": "nalazi nuklearne medicine",
        "nm_orders": "uputi nuklearne medicine", "nm_log": "nuklearna medicina",
        "nm_order_log": "nuklearna medicina", "order_cases": "veze sa uputima"}
    assert [x for x in CB.SOURCES.items() if x[0] != "orads"] == [
        ("nm", "Nuklearna medicina"), ("img", "Centar za imidžing dijagnostiku"), ("other", "Prijem (drugo odeljenje)")]
    from sinoptik import imaging_orders as O
    assert L.suggested_protocol({"answers": {"o_procedure": O.FNA}}) == "cy_breast"
    assert L.suggested_protocol({"answers": {}}) == "breast_invasive_bx" and L.suggested_protocol(None) is None


def test_built_in_sources_cannot_be_removed_and_a_source_needs_a_table():
    for key in (OS.IMG, OS.NM):
        with pytest.raises(ValueError):
            OS.unregister(key)
    with pytest.raises(ValueError):
        OS.register(OS.Source(key="x", name="X", order_table="", store=_Store))
    assert [s.key for s in OS.all_sources()][:2] == ["img", "nm"]


def test_every_protocol_a_source_allows_exists(protocols):
    for s in OS.all_sources():
        for allowed in s.what_allowed:
            assert allowed <= set(protocols), (s.key, allowed - set(protocols))


# ================================================================ a third source works everywhere
def test_third_source_goes_through_the_save_guard_the_link_line_and_its_log(db, third):
    u = _users(db)
    _tables(db.conn)
    o = _Store(db.conn).new("PRB-0001/26")
    assert L.SOURCES[KEY] == "Probni centar" and L.WHAT_ALLOWED[SEROUS] == WHAT
    assert L.allowed_for_order(KEY, o) == SEROUS
    L.link(db.conn, KEY, o["id"], "12500/26", u["pat"])          # the number first: the link waits for the case
    assert L.order_case_text(db.conn, KEY, o["id"]) == "čeka slučaj 12500/26"
    with pytest.raises(AuthError, match=r"uputnicom PRB-0001/26 \(Probni centar\): dozvoljeni su samo citologija "
                                        r"seroznih tečnosti \(probni izvor\)"):
        _case(db, "12500/26", "breast_invasive_bx", u["pat"])
    cid = _case(db, "12500/26", "cy_serous", u["pat"])
    assert L.case_of(db.conn, KEY, o["id"])["case_id"] == cid
    assert L.link_line(db.conn, cid, "12500/26") == f"Uputnica PRB-0001/26 · Probni centar · {WHAT}"
    log = [r["action"] for r in db.conn.execute("SELECT action FROM probni_order_log WHERE order_id=? ORDER BY id",
                                                (o["id"],))]
    assert log == ["linked"]
    L.unlink(db.conn, KEY, o["id"], u["admin"], "pogrešan broj")
    assert L.case_of(db.conn, KEY, o["id"]) is None
    assert [r[0] for r in db.conn.execute("SELECT action FROM probni_order_log ORDER BY id")] == ["linked", "unlinked"]
    _case(db, "12500/26", "breast_invasive_bx", u["pat"], case_id=cid)      # no link: any protocol again


def test_third_source_shares_a_case_with_an_imaging_order_only_on_common_protocols(db, third):
    u = _users(db)
    from tests.test_order_links import _orders
    _s, core, _node, _fna = _orders(db, u)
    _tables(db.conn)
    o = _Store(db.conn).new("PRB-0002/26")
    L.link(db.conn, L.IMG, core["id"], "12600/26", u["pat"])
    _case(db, "12600/26", "breast_invasive_bx", u["pat"])
    with pytest.raises(L.LinkError, match="nijedan zajednički protokol"):
        L.link(db.conn, KEY, o["id"], "12600/26", u["pat"])
    assert L.case_of(db.conn, KEY, o["id"]) is None


def test_third_source_gets_the_hitno_column_and_is_named_in_the_import_report(third):
    conn = sqlite3.connect(":memory:")
    conn.executescript(TABLE_SQL)
    assert "probni_orders" in H.TABLES
    assert H.add_columns(conn) == ["probni_orders"]
    assert H.COLUMN in {r[1] for r in conn.execute("PRAGMA table_info(probni_orders)")}
    assert H.add_columns(conn) == []
    conn.execute("INSERT INTO probni_orders (number) VALUES ('PRB-0003/26')")
    conn.execute("INSERT INTO probni_order_log (order_id, action) VALUES (1, 'x')")
    assert dbmerge.LABELS["probni_orders"] == "probni uputi"
    assert dict(dbmerge._left_out(conn)) == {"probni uputi": 2}
    conn.close()


def test_without_the_third_source_nothing_of_it_is_left():
    assert "probni_orders" not in H.TABLES and "probni_orders" not in dbmerge.LABELS
    assert KEY not in L.SOURCES and KEY not in CB.SOURCES
    conn = sqlite3.connect(":memory:")
    conn.executescript(TABLE_SQL)
    assert H.add_columns(conn) == []
    assert dict(dbmerge._left_out(conn)) == {}          # empty tables are not reported
    conn.close()


def test_third_source_on_the_cytology_bench_and_in_the_fixation_times(db, third):
    assert [k for k in CB.sources() if k != "orads"] == ["nm", "img", KEY, "other"]
    assert CB.request_text(KEY, "fluid").startswith("Probni centar · ")
    u = _users(db)
    _tables(db.conn)
    o = _Store(db.conn).new("PRB-0004/26", taken_at="2026-12-10T08:00:00")
    L.link(db.conn, KEY, o["id"], "12700/26", u["pat"])
    assert fixation.from_order(db.conn, None, "12700/26") == {"removed_at": "2026-12-10T08:00:00"}
    with db.conn:
        db.conn.execute("UPDATE probni_orders SET status='cancelled' WHERE id=?", (o["id"],))
    assert fixation.from_order(db.conn, None, "12700/26") == {}


def test_new_case_from_a_third_source_order_uses_its_start_and_tab(db, third, qapp, tmp_path):
    from PySide6.QtCore import QSettings, Qt

    from sinoptik.ui.main_window import MainWindow
    u = _users(db)
    _tables(db.conn)
    o = {**_Store(db.conn).new("PRB-0005/26"), "_source": KEY}
    assert L.order_start(db.conn, o) == _start(db.conn, o)
    w = MainWindow(db.protocols, db, u["pat"])
    w.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
    try:
        assert w.open_from_order(o)
        assert w.f_protocol.currentData(Qt.UserRole) == "cy_serous" and w.f_pid.text() == "104242"
        assert w.l_links.text().startswith(f"Uputnica PRB-0005/26 · Probni centar · {WHAT} · povezuje se pri čuvanju")
        model = w.f_protocol.model()
        assert not model.item(w.f_protocol.findData("breast_invasive_bx", Qt.UserRole)).isEnabled()
        assert model.item(w.f_protocol.findData("cy_serous", Qt.UserRole)).isEnabled()
    finally:
        w.dirty = False
        w.close()
        w.deleteLater()
