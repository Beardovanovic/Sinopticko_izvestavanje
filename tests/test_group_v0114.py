"""Group v0.114.0 together with what came before it on main: template versions (P14) keep the stored signed text
of a case whose template changed after signing, so lines that other features put into the signed text at signing –
the amended report block „IZMENJENI IZVEŠTAJ” with „Prethodno izvešteno kao” (P4) – must still be in the report the
window shows and copies; and a template edited by a later version registers as a new version without breaking
anything."""
import copy
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import amendments as A  # noqa: E402
from sinoptik import template_versions as T  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402
from tests.test_engine import BREAST  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PROTO = "breast_invasive_res"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "g.db", dict(protocols))
    mk = lambda n, full, role: db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False)  # noqa: E731
    return db, {"pat": mk("pat", "Petar Patolog", "pathologist")}


def reworded(p):
    """The same template with one option label reworded: what a later program version could bring."""
    q = copy.deepcopy(p)
    for s in q.sections:
        for it in s.items:
            if getattr(it, "options", None):
                it.options[0].label = it.options[0].label + " (nova formulacija)"
                return q
    raise AssertionError("no option to reword")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def window(qapp, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox
    import sinoptik.ui.main_window as MW
    from sinoptik.ui import amendments as AUI
    from sinoptik.ui import communications as comm_ui
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *a, **k: ("Revizija preparata", True))
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)

    def pick(d):                                     # the kind of change: a changed diagnosis with its reason
        d.buttons["dijagnoza"].setChecked(True)
        d.reason.setText("Revizija: lobularni karcinom")
        d.accept()
        return 1 if d.result_value else 0
    monkeypatch.setattr(AUI.AmendmentDialog, "exec", pick)
    made = []

    def make(db, user, protocols):
        w = MW.MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        made.append(w)
        return w
    yield make
    for w in made:
        comm_ui.close_offer(w)
        w.dirty = False
        w.close()
        for f in w.findChildren(MW._ActivityFilter):
            QApplication.instance().removeEventFilter(f)


def test_amended_block_survives_a_template_change_after_signing(window, env, protocols):
    db, u = env
    current = dict(protocols)
    w = window(db, u["pat"], current)
    cid = db.save(None, {"case_number": "30/26", "patient_id": "P-9"}, protocols[PROTO], dict(BREAST), "v1\n",
                  "final", user=u["pat"])
    w.open_case(cid)
    w.reopen()
    w.answers["histologic_type"] = "ilc_classic"
    w.finalize()
    c = db.get(cid)
    assert c["status"] == "final" and c["version"] == 2 and A.for_version(db.conn, cid, 2)["kind"] == "dijagnoza"
    signed = c["report_text"]
    assert "IZMENJENI IZVEŠTAJ" in signed and "Prethodno izvešteno kao:" in signed
    # the template is unchanged: the report is rendered as before, the block is in it
    assert "Prethodno izvešteno kao:" in w.report_text()
    assert T.signed_text_needed(db.conn, cid, current[PROTO]) is None
    # a later program version rewords the template: the signed case shows and copies its stored text, block included
    current[PROTO] = reworded(protocols[PROTO])
    assert T.current_hash(current[PROTO]) != T.current_hash(protocols[PROTO])
    w.open_case(cid)
    shown = w.report_text()
    assert shown.startswith(signed.rstrip("\n")[:200])
    assert "IZMENJENI IZVEŠTAJ" in shown and "Prethodno izvešteno kao:" in shown
    assert "(nova formulacija)" not in shown
    assert "Prethodno izvešteno kao:" in w.preview.toPlainText()


def test_an_edited_template_registers_as_a_new_version(env, protocols):
    db, _ = env
    base = {pid: T.current_hash(p) for pid, p in protocols.items()}
    T.register_quietly(db, protocols)
    edited = dict(protocols)
    edited[PROTO] = reworded(protocols[PROTO])
    T.register_quietly(db, edited)
    rows = db.conn.execute("SELECT * FROM template_versions WHERE protocol_id=?", (PROTO,)).fetchall()
    assert len(rows) == 2
    assert {r["hash"] for r in rows} == {base[PROTO], T.current_hash(edited[PROTO])}
    # the other templates did not get a new version
    others = db.conn.execute("SELECT COUNT(*) FROM template_versions WHERE protocol_id != ?", (PROTO,)).fetchone()[0]
    assert others == len(protocols) - 1
