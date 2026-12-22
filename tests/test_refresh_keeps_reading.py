"""Code review of 22 Dec 2026, fix group 2, third C: a refresh caused by another PC no longer resets what the user is
reading or typing.

RT7  „Pacijent” and „Radiologija” in the reporting window keep the chosen earlier report, its text and its scroll
     position at every live refresh; the list is rebuilt only when its rows changed.
PP2  an earlier version of a pathology report chosen at the imaging centre stays on the screen through the window's
     20 s refresh, until the user picks another.
BR1  what the Administrator is typing as the answer to a bug report survives a new report filed by anybody.

Made-up data only."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import bugreport as B  # noqa: E402
from sinoptik import imaging as I  # noqa: E402
from sinoptik import live  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

from tests.test_imaging import _complete, _users  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LONG = "\n".join(f"Red {i} ranijeg nalaza." for i in range(200))


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture
def db(tmp_path, protocols):
    d = CaseDB(tmp_path / "rt.db", protocols)
    yield d
    d.conn.close()


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- RT7: Radiologija
def _signed_report(db, u, date, side="R"):
    r = _complete(side=side)
    r["exam_date"] = date
    return I.ImagingStore(db.conn).finalize(r, u["rad"], {"rad": "dr Ivana Ivić"})


def test_rt7_radiology_keeps_the_chosen_report_and_its_place(db, qapp):
    from sinoptik.ui.radiology_tab import RadiologyPanel
    u = _users(db)
    older = _signed_report(db, u, "2026-10-01", "L")
    _signed_report(db, u, "2026-11-29")
    p = RadiologyPanel(db)
    p.resize(500, 300)
    p.show()
    try:
        assert p.set_patient("104242") == 2
        p.pick.setCurrentIndex(1)                       # the pathologist reads the older one
        assert p.current()["id"] == older["id"]
        p.text.verticalScrollBar().setValue(3)
        pos = p.text.verticalScrollBar().value()
        assert p.set_patient("104242") == 2             # a save on another PC: the live refresh
        assert p.current()["id"] == older["id"] and p.text.verticalScrollBar().value() == pos
        _signed_report(db, u, "2026-12-20")              # a newer report arrives: still the chosen one
        assert p.set_patient("104242") == 3
        assert p.current()["id"] == older["id"]
        assert p.set_patient("555") == 0 and p.set_patient("104242") == 3
        assert p.pick.currentIndex() == 0                # another patient in between: the newest again
    finally:
        p.deleteLater()


# ---------------------------------------------------------------- RT7: Pacijent
def test_rt7_patient_tab_keeps_the_chosen_earlier_case(db, qapp, tmp_path):
    from PySide6.QtCore import QSettings
    from sinoptik.ui.main_window import MainWindow
    us = db.users
    pat = us.create("pat9", "Petar Patolog", "pathologist", "lozinka-1234", title="dr", must_change=False)
    p = db.protocols["breast_invasive_res"]
    a = db.save(None, {"case_number": "11/26", "patient_id": "HID-7", "assigned_to": "pat9"}, p, {}, LONG, "final",
                user=pat)
    b = db.save(None, {"case_number": "12/26", "patient_id": "HID-7", "assigned_to": "pat9"}, p, {}, "DRUGI", "final",
                user=pat)
    cur = db.save(None, {"case_number": "13/26", "patient_id": "HID-7", "assigned_to": "pat9"}, p, {}, "t", user=pat)
    w = MainWindow(db.protocols, db, pat)
    w.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
    w.resize(1400, 900)
    w.show()
    try:
        w.open_case(cur)
        qapp.processEvents()
        assert w.patient_list.count() == 2
        li = next(w.patient_list.item(i) for i in range(2) if w.patient_list.item(i).data(0x0100) == a)
        w.patient_list.setCurrentItem(li)
        assert "Red 0 ranijeg nalaza" in w.patient_view.toPlainText()
        w.patient_view.verticalScrollBar().setValue(40)
        pos = w.patient_view.verticalScrollBar().value()
        assert pos > 0
        w.refresh_patient_cases()                       # another PC saved something
        assert w.patient_list.currentItem().data(0x0100) == a
        assert "Red 0 ranijeg nalaza" in w.patient_view.toPlainText()
        assert w.patient_view.verticalScrollBar().value() == pos
        db.save(None, {"case_number": "14/26", "patient_id": "HID-7", "assigned_to": "pat9"}, p, {}, "NOVI", "final",
                user=pat)                               # a new case of the patient: the list grows, the choice stays
        w.refresh_patient_cases()
        assert w.patient_list.count() == 3 and w.patient_list.currentItem().data(0x0100) == a
        assert w.patient_view.verticalScrollBar().value() == pos and w.right_tabs.tabText(2) == "Pacijent (3)"
        assert b in [w.patient_list.item(i).data(0x0100) for i in range(3)]
        w.new_case(ask=False)                           # another case: the list starts afresh
        assert w.patient_view.toPlainText() == ""
    finally:
        w.dirty = False
        w.close()
        w.deleteLater()


# ---------------------------------------------------------------- PP2
def test_pp2_earlier_version_stays_through_the_refresh(qapp, monkeypatch):
    from sinoptik.ui import pathology_panel as PP
    old = {"version": 1, "signed_at": "2026-12-01T10:00:00", "replaced_at": "2026-12-02T10:00:00",
           "signed_by": "pat", "reason": "dopuna", "text": "PRVA VERZIJA"}
    info = {"state": "final", "line": "potpisano", "text": "TRENUTNA VERZIJA", "version": 2, "signed_by": "pat",
            "signed_at": "2026-12-02T10:00:00", "earlier": [old], "note": ""}
    calls = []
    monkeypatch.setattr(PP.L, "signed_report", lambda conn, src, oid: calls.append(oid) or dict(info))

    class Db:
        conn = None
    p = PP.PathologyPanel(Db())
    try:
        p.set_order({"id": 5, "number": "U-5"})
        assert p.text.toPlainText() == "TRENUTNA VERZIJA"
        p.show_earlier(old)
        assert p.text.toPlainText() == "PRVA VERZIJA"
        p.refresh()                                     # the window's 20 s timer
        p.refresh()
        assert p.text.toPlainText() == "PRVA VERZIJA" and "RANIJA VERZIJA 1" in p.note.text()
        info["note"] = "promena negde drugde"           # the report's info changes: the chosen version still stays
        p.refresh()
        assert p.text.toPlainText() == "PRVA VERZIJA"
        acts = [a.text() for a in p.earlier_menu.actions()]
        assert acts[0] == "Trenutna verzija"
        p.show_current()
        assert p.text.toPlainText() == "TRENUTNA VERZIJA" and p.earlier is None
        p.show_earlier(old)
        p.set_order({"id": 6, "number": "U-6"})         # another order: its current report
        assert p.text.toPlainText() == "TRENUTNA VERZIJA"
    finally:
        p.deleteLater()


# ---------------------------------------------------------------- BR1
def test_br1_typed_answer_survives_a_new_report(db, qapp, monkeypatch):
    from sinoptik.ui import bugreport as ui
    admin = db.users.create("admin", "Ana Admin", "admin", "lozinka-1234", must_change=False)
    pat = db.users.create("pat", "Petar Patolog", "pathologist", "lozinka-1234", title="dr", must_change=False)
    a = B.add(db.conn, what="Prva.", user=pat, log="")
    d = ui.BugAdminDialog(db, admin)
    d.show()
    try:
        d.table.selectRow(0)
        assert d.current()["id"] == a
        d.status.setCurrentIndex(d.status.findData(B.SOLVED))
        d.note.setPlainText("Odgovor koji upravo kucam")
        B.add(db.conn, what="Druga.", user=pat, log="")   # anybody files a report: the list reloads
        d._changed({live.BUGS})
        assert d.table.rowCount() == 2 and d.current()["id"] == a
        assert d.note.toPlainText() == "Odgovor koji upravo kucam" and d.status.currentData() == B.SOLVED
        assert B.get(db.conn, a)["status"] == B.NEW         # nothing saved by itself
        d.save_btn.click()
        assert B.get(db.conn, a)["admin_note"] == "Odgovor koji upravo kucam"
    finally:
        d.close()
        d.deleteLater()
