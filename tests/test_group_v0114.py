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
    pat = db.users.create("pat", "Petar Patolog", "pathologist", "lozinka-1234", title="dr", must_change=False)
    return db, {"pat": pat}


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


# ---------------------------------------------------------------- EQA findings in the non-conformance log
def test_a_non_conformance_from_the_eqa_register_shows_and_filters_as_eqa(protocols, tmp_path):
    """EQA (L9) opens the non-conformance entry (L5) with source „eqa”: it is kept as EQA (not „Laboratorija”), the
    list filters by it and the record says where it came from; older records and other sources are untouched."""
    import lab_support as S
    from PySide6.QtWidgets import QApplication, QLabel
    from sinoptik import eqa as E
    from sinoptik import nonconformance as N
    from sinoptik.ui import nonconformance as UI
    QApplication.instance() or QApplication([])
    db, u = S.fresh(S.template(tmp_path / "base.db", protocols), tmp_path, protocols)
    try:
        assert N.SOURCES[E.NC_SOURCE] == "EQA"
        kind = N.kinds(db.conn)[0]

        def exec_(d):                                   # the user picks the first kind and saves
            d.kind_buttons[kind["id"]].click()
            return d.result()
        old_exec = UI.EntryDialog.exec
        UI.EntryDialog.exec = exec_
        try:
            nid = UI.open_entry(None, db, u["admin"], place="imuno", source=E.NC_SOURCE,
                                description="EQA NordiQC, kolo Run 76\nmarker/tema: HER2")
        finally:
            UI.EntryDialog.exec = old_exec
        assert nid and N.get(db.conn, nid)["source"] == "eqa"
        plain = N.record(db.conn, u["admin"], kind["id"], "histo", description="staro")
        db.conn.execute("UPDATE nonconformances SET source = NULL WHERE id = ?", (plain,))   # an old record
        db.conn.commit()
        assert [r["id"] for r in N.query(db.conn, u["admin"], source="eqa")] == [nid]
        assert [r["id"] for r in N.query(db.conn, u["admin"], source="general")] == [plain]
        assert {r["id"] for r in N.query(db.conn, u["admin"])} == {nid, plain}
        d = UI.ListDialog(db, u["admin"])
        assert d.table.rowCount() == 2
        d.source.setCurrentIndex(d.source.findData("eqa"))
        assert d.table.rowCount() == 1
        d.source.setCurrentIndex(0)
        assert d.table.rowCount() == 2
        d.close()
        detail = UI.DetailDialog(db, u["admin"], N.get(db.conn, nid))
        assert any("(EQA)" in lab.text() for lab in detail.findChildren(QLabel))
        detail.close()
    finally:
        db.conn.close()
