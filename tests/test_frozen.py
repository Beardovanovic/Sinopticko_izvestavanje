"""v0.35: ex tempore analysis – one material, two numbers: nnnn/yy frozen section, nnnn+1/yy the rest."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import frozen as F  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "f.db", protocols)
    mk = lambda n, full, role: db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False)
    users = {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist"),
             "pat2": mk("pat2", "Vera Druga", "pathologist"), "rez": mk("rez", "Rade Rezident", "resident")}
    return db, F.FrozenPairs(db.conn), users


def test_numbers():
    assert F.next_number("0812/26") == "0813/26"
    assert F.next_number("812/2026") == "813/2026"
    assert F.next_number("0999-26") == "1000-26"
    assert F.next_number("C-12/26") == "C-13/26"
    assert F.next_number("abc") == "" and F.norm_case("abc") == ""
    assert F.norm_case("0812/2026") == "812/26"
    assert {"812/26", "0812/26", "812/2026", "0812-26"} <= set(F.variants("812/26"))


def test_pairs(env):
    db, fp, u = env
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION   # no schema change
    assert fp.mark("0812/26", u["pat"]) == "813/26"
    assert fp.mark("812/2026") == "813/26"                    # again: nothing changes
    assert fp.pair("812/26") == ("frozen", "813/26")
    assert fp.pair("0813/26") == ("main", "812/26")
    assert fp.pair("814/26") is None and fp.pair("") is None
    with pytest.raises(ValueError):
        fp.mark("813/26")                                      # 813 is already the rest of 812
    with pytest.raises(ValueError):
        fp.mark("811/26")                                      # its rest would be 812, the ex tempore number
    with pytest.raises(ValueError):
        fp.mark("x")
    fp.unmark("0812/26")
    assert fp.pair("813/26") is None
    assert F.report_line("frozen", "813/26").startswith("Ex tempore analiza (frozen section). Ostatak materijala")
    assert "pod brojem 812/26" in F.report_line("main", "812/26") and F.report_line(None, "") == ""


# ---------------------------------------------------------------- the window (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _close(w):
    from PySide6.QtWidgets import QApplication
    from sinoptik.ui.main_window import _ActivityFilter
    w.dirty = False
    w.close()
    for f in w.findChildren(_ActivityFilter):
        QApplication.instance().removeEventFilter(f)


def test_window_two_numbers(qapp, env, protocols, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox
    import sinoptik.ui.main_window as MW
    db, fp, u = env
    asked = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)
    w = MW.MainWindow(protocols, db, u["pat"])
    w.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
    try:
        w.f_case.setText("0812/26")
        w.f_pid.setText("P-77")
        assert w.f_pair.isHidden()
        w.f_frozen.setChecked(True)
        assert not w.f_pair.isHidden() and "0813/26" in w.f_pair.text()
        w.update_preview()
        assert w.preview.toPlainText().startswith("Ex tempore analiza (frozen section)")
        assert w.save("draft")
        first = w.case_id
        assert fp.pair("812/26") == ("frozen", "813/26")
        assert "pod brojem 0813/26" in db.get(first)["report_text"]

        w.open_pair()                                          # the rest of the material: a new case 0813/26
        assert w.case_id is None and w.f_case.text() == "0813/26" and w.f_pid.text() == "P-77"
        assert w.f_frozen.isHidden() and "Ex tempore: 812/26" in w.f_pair.text()
        assert w.save("draft")
        second = w.case_id
        assert db.get(second)["report_text"].startswith("Deo materijala je upućen na ex tempore analizu pod brojem 812/26.")

        w.open_pair()                                          # and back
        assert w.case_id == first and w.f_frozen.isChecked()
        w.open_pair()
        assert w.case_id == second

        w.open_case(first)                                     # unchecking removes the pair
        w.f_frozen.setChecked(False)
        assert w.save("draft") and fp.pair("813/26") is None
        w.open_case(second)
        assert w.f_pair.isHidden() and not w.f_frozen.isHidden()

        w.new_case(ask=False)                                  # 811 would make 812 its rest: refused, not saved
        w.f_case.setText("812/26")
        w.f_frozen.setChecked(True)
        assert w.save("draft")
        w.new_case(ask=False)
        w.f_case.setText("811/26")
        w.f_frozen.setChecked(True)
        n = db.count()
        assert not w.save("draft") and db.count() == n and any("ex tempore" in a for a in asked)
        assert not w.f_frozen.isChecked() or w.case_id is None
    finally:
        _close(w)


def test_signed_pair_stays(qapp, env, protocols, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox
    import sinoptik.ui.main_window as MW
    db, fp, u = env
    asked = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)
    w = MW.MainWindow(protocols, db, u["pat"])
    w.settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    try:
        w.f_case.setText("500/26")
        w.f_frozen.setChecked(True)
        assert w.save("draft")
        first = w.case_id
        w.open_pair()
        assert w.save("draft")
        assert not fp.signed("500/26")
        w.finalize()                                           # the rest of the material (501/26) is signed
        assert db.get(w.case_id)["status"] == "final" and fp.signed("500/26") and fp.signed("501/26")
        with pytest.raises(ValueError):
            fp.unmark("500/26")
        w.open_case(first)                                     # the ex tempore draft: the box cannot be unchecked
        assert w.f_frozen.isChecked() and not w.f_frozen.isEnabled()
        w.f_frozen.setChecked(False)                           # even if it were, saving keeps the pair
        assert not w.save("draft") and fp.pair("500/26") == ("frozen", "501/26")
    finally:
        _close(w)


def test_frozen_case_view_and_report(qapp, env, protocols, monkeypatch, tmp_path):
    """v0.39: an ex tempore case shows only Makroskopski opis and EX TEMPORE NALAZ."""
    import json
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox
    import sinoptik.ui.main_window as MW
    from sinoptik import case_sections as CS, export
    db, fp, u = env
    asked, reply = [], {"warning": QMessageBox.No}
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]) or reply["warning"])
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)
    w = MW.MainWindow(protocols, db, u["pat"])
    w.settings = QSettings(str(tmp_path / "v.ini"), QSettings.IniFormat)
    try:
        w.show()
        w.f_case.setText("700/26")
        assert w.frozen_box.isHidden() and not w.f_protocol.isHidden()
        w.f_frozen.setChecked(True)
        assert CS.frozen_active(w.answers)
        assert not w.frozen_box.isHidden() and w.f_protocol.isHidden() and w.f_view.isHidden()
        assert w.form.filter == w.protocol.frozen_ids() and w.form.filter
        if w.lab_panel is not None:
            assert w.lab_panel.isHidden()
        w.f_frozen_text.setPlainText("Metastaza karcinoma u limfnom čvoru.")
        text = w.preview.toPlainText()
        assert "EX TEMPORE ANALIZA (FROZEN SECTION)" in text
        assert "EX TEMPORE NALAZ\nMetastaza karcinoma u limfnom čvoru." in text
        assert "Prema:" not in text
        doc = json.loads(export.to_json(w.protocol, w.answers, w.meta()))
        assert doc["ex_tempore"] == {"active": True, "finding": "Metastaza karcinoma u limfnom čvoru."}
        assert w.save("draft")
        cid = w.case_id

        w.f_frozen.setChecked(False)                         # normal view back, the finding is kept
        assert w.frozen_box.isHidden() and not w.f_protocol.isHidden() and w.form.filter is None
        assert CS.frozen_text(w.answers) == "Metastaza karcinoma u limfnom čvoru."
        w.update_preview()
        assert "EX TEMPORE NALAZ" not in w.preview.toPlainText()
        w.f_frozen.setChecked(True)
        assert w.f_frozen_text.toPlainText() == "Metastaza karcinoma u limfnom čvoru."

        w.f_frozen_text.setPlainText("")                     # empty finding: asked, default No
        w.finalize()
        assert any("EX TEMPORE NALAZ je prazan" in a for a in asked) and db.get(cid)["status"] == "draft"
        w.f_frozen_text.setPlainText("Benigno.")
        w.finalize()
        c = db.get(cid)
        assert c["status"] == "final" and "EX TEMPORE NALAZ\nBenigno." in c["report_text"]
        assert "Elektronski potpisao" in c["report_text"]

        w.open_pair()                                        # the rest of the material: a normal case
        assert w.frozen_box.isHidden() and not w.f_protocol.isHidden() and not CS.frozen_active(w.answers)
        w.open_case(cid)
        assert not w.frozen_box.isHidden() and w.f_frozen_text.isReadOnly()
    finally:
        _close(w)
