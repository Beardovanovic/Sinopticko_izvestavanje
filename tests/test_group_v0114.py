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


# ---------------------------------------------------------------- v0.108.0: breast fixation sentence, HER2 0 labels
HER2_OLD = (("(skor 0 – bez bojenja)", "(skor 0)"), ("(skor 0, ultranizak – HER2-ultralow)", "(skor 0+)"))


def before_her2_edit(p):
    """The breast template as it was before v0.108.0 renamed the two HER2 0 labels (HER2-ultralow)."""
    q = copy.deepcopy(p)
    n = 0
    for s in q.sections:
        for it in s.items:
            for o in getattr(it, "options", None) or ():
                for new, was in HER2_OLD:
                    if new in o.label:
                        o.label = o.label.replace(new, was)
                        n += 1
    assert n >= 2
    return q


def test_fixation_sentence_survives_a_template_change_after_signing(window, env, protocols):
    """P6 puts the fixation sentence into the signed text (meta['fixation']); after the template changes, the stored
    signed text is shown and copied, sentence included, and the Administrator's new limits change nothing."""
    from datetime import datetime, timedelta
    from sinoptik import fixation as F
    db, u = env
    current = dict(protocols)
    w = window(db, u["pat"], current)
    cid = db.save(None, {"case_number": "31/26", "patient_id": "P-8"}, protocols[PROTO], dict(BREAST), "",
                  "draft", user=u["pat"])
    t0 = (datetime.now() - timedelta(days=3)).replace(hour=9, minute=0, second=0, microsecond=0)
    at = (lambda m: (t0 + timedelta(minutes=m)).isoformat(timespec="minutes"))
    F.save_times(db.conn, cid, {"removed_at": at(0), "formalin_in": at(30), "formalin_out": at(30 + 24 * 60)}, u["pat"])
    w.open_case(cid)
    w.update_preview()
    assert "Hladna ishemija: 30 min" in w.report_text()
    w.finalize()
    c = db.get(cid)
    assert c["status"] == "final" and "Hladna ishemija: 30 min" in c["report_text"]
    assert F.saved(db.conn, cid)["signed_line"].startswith("Hladna ishemija: 30 min")
    signed = c["report_text"]
    current[PROTO] = reworded(protocols[PROTO])
    F.set_limits(db.conn, True, 20, 6, 72)          # cold ischaemia 30 min would now be out of range
    w.open_case(cid)
    w.update_preview()
    shown = w.report_text()
    assert shown.rstrip("\n") == signed.rstrip("\n")
    assert "Hladna ishemija: 30 min" in shown and "Van preporučenog opsega" not in shown
    assert "(nova formulacija)" not in shown and "Hladna ishemija: 30 min" in w.preview.toPlainText()


def test_the_her2_0_label_edit_registers_new_versions_and_keeps_signed_text(window, env, protocols):
    """v0.108.0 renamed the HER2 0 labels in the two breast templates: both register as new versions (no other
    template does), and a case signed before shows „skor 0+” as signed, not the new label."""
    db, u = env
    old = dict(protocols)
    for pid in ("breast_bmk", PROTO):
        old[pid] = before_her2_edit(protocols[pid])
    T.register_quietly(db, old)
    answers = {**BREAST, "her2_ihc": "0plus"}
    text = old[PROTO].render_text(answers, {})
    assert "Negativan (skor 0+)" in text and "HER2-ultralow" not in text
    cid = db.save(None, {"case_number": "32/26", "patient_id": "P-7"}, old[PROTO], answers, text, "final",
                  user=u["pat"])
    T.register_quietly(db, protocols)                # the program updated to v0.108.0 or later
    for pid in ("breast_bmk", PROTO):
        rows = db.conn.execute("SELECT hash FROM template_versions WHERE protocol_id=?", (pid,)).fetchall()
        assert {r["hash"] for r in rows} == {T.current_hash(old[pid]), T.current_hash(protocols[pid])}
    others = db.conn.execute("SELECT COUNT(*) FROM template_versions WHERE protocol_id NOT IN (?, ?)",
                             ("breast_bmk", PROTO)).fetchone()[0]
    assert others == len(protocols) - 2
    assert T.signed_text_needed(db.conn, cid, protocols[PROTO]) is not None
    w = window(db, u["pat"], dict(protocols))
    w.open_case(cid)
    shown = w.report_text()
    assert "Negativan (skor 0+)" in shown and "HER2-ultralow" not in shown
    assert "HER2-ultralow" in protocols[PROTO].render_text(answers, {})      # a new case gets the new label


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
