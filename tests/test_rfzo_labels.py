"""RFZO 4b: blocks and slides counted from the labels printed in BRPIS (rfzo.record_labels, ui/labels.py).

Covers: a printed label is recorded once (a reprint counts nothing), cassettes give L025555 at Makroskopija and EXT
cassettes nothing, HE slides L026534 and special stains their codes at Histolab, Giemsa/Gomori/Retikulin and
antibody slides no code, a range number finds its patient ID, the „n nivoa” and „nastaviti niz” orders no longer
carry codes (an Administrator's own choice for them stays), the day from which counts are complete, PDF saving
records nothing, and the label window records what it printed."""
import os
from datetime import date

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import labels as LB  # noqa: E402
from sinoptik import rfzo as R  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402


@pytest.fixture
def today():
    """Today's date when the test runs (not when the file is imported: a run that crosses midnight UTC saved the rows
    under the new day and looked them up under the old one – v0.136.0 main build, 11 Dec 2026)."""
    return date.today().isoformat()


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("rfzo_labels") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path):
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


def _codes(db, wp, number):
    day = date.today().isoformat()                 # read when called, never at import (midnight UTC)
    rows = [r for r in R.sheet(db.conn, wp, day, day) if r["case_number"] == number]
    return {c["code"]: c["count"] for c in rows[0]["codes"]} if rows else {}


def _slides(number, specs):
    return LB.slide_labels(number, [LB.SlideSpec(*s) for s in specs])


def test_cassettes_and_slides(lab, today):
    db, u = lab
    S.new_case(db, u["pat"], number="800/26", patient="P800")
    S.add_antibodies(db, u["imu"])
    assert R.since_text(db.conn).endswith("(do sada nijedna).")
    cas = LB.cassette_labels("800/26", LB.parse_cassettes("1-3, EXT1"))
    assert R.record_labels(db.conn, u["his"], cas, host="PC1") == 4
    assert R.record_labels(db.conn, u["his"], cas, host="PC1") == 0          # a reprint counts once
    slides = _slides("800/26", [("1", "HE", 2), ("2", "HE", 1), ("2", "PAS", 1), ("3", "Giemsa", 1),
                                ("3", "Ki-67", 1), ("1", "Van Gieson", 1)])
    assert R.record_labels(db.conn, u["his"], slides) == 7
    assert _codes(db, "makroskopija", "800/26") == {"L025555": 3}
    assert _codes(db, "histolab", "800/26") == {"L026534": 3, "L029744": 1, "L029827": 1}
    assert db.conn.execute("SELECT host FROM label_prints WHERE kind=? LIMIT 1", (LB.CASSETTE,)).fetchone()[0] == "PC1"
    rows = R.sheet(db.conn, "histolab", today, today)
    assert rows[0]["patient_id"] == "P800"
    assert R.labels_since(db.conn) == today
    assert R.since_text(db.conn).startswith("Kalupi i pločice su potpuni od ")
    # the Administrator gives Giemsa its code
    keys = {r["key"]: r for r in R.event_rows(db.conn)}
    assert keys["stain:giemsa"]["code"] == "" and keys["blk:ext"]["code"] == "" and keys["blk"]["code"] == "L025555"
    assert "stain:ki-67" not in keys
    R.set_code(db.conn, u["admin"], "stain:giemsa", "L029686")
    assert _codes(db, "histolab", "800/26")["L029686"] == 1


def test_range_number_finds_its_patient(lab, today):
    db, u = lab
    S.new_case(db, u["pat"], number="810-812/26", patient="P810")
    R.record_labels(db.conn, u["his"], LB.cassette_labels("811/26", ["1", "2"]))
    rows = R.sheet(db.conn, "makroskopija", today, today)
    assert [(r["case_number"], r["patient_id"]) for r in rows] == [("811/26", "P810")]


def test_level_orders_carry_no_code_but_admin_choice_stays(lab):
    db, u = lab
    case = S.new_case(db, u["pat"], number="820/26", patient="P820")
    oid = S.order(db, u["pat"], S.LEVELS, case=case, block="A1", levels=3)
    db.lab.take(oid, u["his"])
    db.lab.finish(oid, u["his"])
    assert _codes(db, "histolab", "820/26") == {}
    key = next(r["key"] for r in R.event_rows(db.conn) if "nnivoa" in r["key"])
    R.set_code(db.conn, u["admin"], key, "L026534", "level")       # the Administrator's own choice
    R.create(db.conn)                                               # an upgrade leaves it alone
    assert _codes(db, "histolab", "820/26") == {"L026534": 3}


def test_label_window_records_what_it_printed(lab, qapp, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QWidget
    from sinoptik.ui import labels as UL
    db, u = lab
    parent = QWidget()
    parent.db = db
    from numcases import add_cases
    add_cases(db.conn, "830/26")                                     # SB2 (v0.154.0): labels of a real case
    qs = QSettings(str(tmp_path / "d.ini"), QSettings.IniFormat)
    d = UL.LabelDialog(parent, "830/26", cassettes=["1-2"], settings=qs, user=u["his"])
    d.driver.setCurrentIndex(d.driver.findData("zpl_file"))         # no PDF driver since 5 Dec 2026 (PR 127)
    d.path.setText(str(tmp_path / "k.zpl"))
    d.print_labels()
    assert (tmp_path / "k.zpl").exists()
    assert db.conn.execute("SELECT COUNT(*) FROM label_prints WHERE number='830/26'").fetchone()[0] == 2
    d.print_labels()                                                 # printed again: still two blocks
    assert db.conn.execute("SELECT COUNT(*) FROM label_prints WHERE number='830/26'").fetchone()[0] == 2
    d.close()
    # a window without a database records nothing (and says nothing)
    d2 = UL.LabelDialog(None, "831/26", cassettes=["1"], settings=qs, user=u["his"])
    labels = d2.labels()
    assert d2._reserve(labels) == (labels, [], "")                     # F6: nothing reserved, nothing said
    d2.close()
