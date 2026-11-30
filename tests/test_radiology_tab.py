"""„Radiologija” in the reporting window (Bojan, 29 Nov 2026): the administrator, the pathologist and the resident see
the radiologist's signed result and the diagram of the case's patient, read only; the radiologist's drafts never."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import imaging as I  # noqa: E402
from sinoptik import imaging_orders as O  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.auth import ui_visible  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

from tests.test_imaging import PW, _complete, _users  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture
def db(tmp_path, protocols):
    d = CaseDB(tmp_path / "rad.db", protocols)
    yield d
    d.conn.close()


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _signed(db, u, **kw):
    s = I.ImagingStore(db.conn)
    r = s.finalize(_complete(**kw), u["rad"], {"rad": "dr Ivana Ivić"})
    return r


def test_who_sees_the_tab(db):
    u = _users(db)
    u["rez"] = db.users.create("rez", "Rada Rezident", "resident", PW, must_change=False)
    for k in ("admin", "pat", "rez"):
        assert ui_visible(u[k], "radiology"), k
    for k in ("rad", "teh"):
        assert not ui_visible(u[k], "radiology"), k
    assert "radiology" in W.ROLE_OPTIONS[W.PATHOLOGIST] and "radiology" in W.ROLE_OPTIONS[W.GROSSING]
    assert "radiology" not in W.ROLE_OPTIONS[W.IMAGING]


def test_panel_shows_only_signed_reports_with_orders(db, qapp):
    from sinoptik.ui.radiology_tab import RadiologyPanel
    u = _users(db)
    r = _signed(db, u)
    I.ImagingStore(db.conn).save(_complete(side="L"), u["rad"])           # a draft of the other breast: never shown
    s = O.OrderStore(db.conn)
    o = s.new_for(r["id"], 1)
    o["answers"].update({"o_needle": "14 G", "o_cores": 4})
    o.update(taken_at="2026-11-29T09:38", formalin_at="2026-11-29T09:40")
    o = s.save(o, u["rad"])
    s.receive(o["id"], db.users, "teh", PW, 4)
    gone = s.new_for(r["id"], 2)
    gone["answers"].update({"o_needle": "14 G", "o_cores": 2})
    s.cancel(s.save(gone, u["rad"])["id"], u["rad"], "nije potrebno")
    p = RadiologyPanel(db)
    try:
        assert p.set_patient("104242") == 1
        assert p.pick.currentText() == "Ultrazvuk desne dojke 29.11.2026. · dr Ivana Ivić · BI-RADS 4C"
        assert "Elektronski potpisao: dr Ivana Ivić" in p.text.toPlainText()
        lines = p.orders.text().splitlines()
        assert len(lines) == 2 and lines[0].startswith(f"Uputnica {o['number']}: Nalaz 1 – masa")
        assert "hladna ishemija 2 min" in lines[1] and "primio/la Tea Tehničar" in lines[1]
        assert p.map.side == "R" and len([x for x in p.map.points if x]) == 2
        p.copy()
        from PySide6.QtGui import QGuiApplication
        assert QGuiApplication.clipboard().text().startswith("ULTRAZVUK DESNE DOJKE")
        assert p.set_patient("555") == 0 and "nema potpisanih" in p.head.text() and not p.copy_btn.isEnabled()
        assert p.set_patient("P-1") == 0 and "nije bolnički ID" in p.head.text()
        assert p.set_patient("") == 0
    finally:
        p.deleteLater()


def test_reporting_window_shows_the_tab_to_the_pathologist(db, qapp, tmp_path):
    from PySide6.QtCore import QSettings
    from sinoptik.ui.main_window import MainWindow
    u = _users(db)
    _signed(db, u)
    w = MainWindow(db.protocols, db, u["pat"])
    w.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
    try:
        idx = w.right_tabs.indexOf(w.radiology)
        assert w.right_tabs.isTabVisible(idx)
        w.f_pid.setText("104242")
        w.refresh_patient_cases()
        assert w.right_tabs.tabText(idx) == "Radiologija (1)"
        w.f_pid.setText("")
        w.refresh_patient_cases()
        assert w.right_tabs.tabText(idx) == "Radiologija"
        w.apply_role(u["teh"])
        assert not w.right_tabs.isTabVisible(idx)
    finally:
        w.dirty = False
        w.close()
        w.deleteLater()
