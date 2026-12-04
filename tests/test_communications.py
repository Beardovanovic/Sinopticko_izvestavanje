"""1a „Saopšteno”: a record of who was told a result, when, how and by whom; the case flag „Hitan ili neočekivan
nalaz” with its reminder at sign-out; the line „Nalaz saopšten: …” of the released report; the Administrator's list
with Excel export."""
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import case_sections as CS  # noqa: E402
from sinoptik import communications as C  # noqa: E402
from sinoptik import live  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PROTO = "breast_invasive_res"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    mk = lambda n, full, role: db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False)
    return {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist"),
            "rez": mk("rez", "Rade Rezident", "resident"),
            "teh": db.users.create("teh", "Tina Tehničar", "technician", "lozinka-1234", must_change=False,
                                   lab="histo")}


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "c.db", protocols)
    return db, _users(db)


def _case(db, protocols, number="900/26", status="draft", user=None, answers=None):
    meta = {"case_number": number, "patient_id": "P-12", "pathologist": ""}
    return db.save(None, meta, protocols[PROTO], answers or {}, "Tekst izveštaja.", status, user=user)


def _ago(minutes: int) -> str:
    return (datetime.now() - timedelta(minutes=minutes)).replace(second=0, microsecond=0).isoformat()


# ---------------------------------------------------------------- the core (no Qt)
def test_tables_exist_without_a_new_schema_number(env):
    db, _ = env
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"case_communications", "case_comm_flags"} <= tables
    triggers = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"live_case_communications_insert", "live_case_comm_flags_insert"} <= triggers


def test_a_record_is_kept_with_its_audit_row(env, protocols):
    db, u = env
    cid = _case(db, protocols, user=u["pat"])
    rev = db.rev(cid)
    before = live.counters(db.conn)[live.CASES]
    rid = C.add(db.conn, cid, kind="hitan", told_to="  Hirurgija,   dr Jović ", channel="telefon", user=u["pat"],
                told_at=_ago(5), read_back=True, note="Karcinom u materijalu holecistektomije.")
    recs = C.records(db.conn, cid)
    assert [r["id"] for r in recs] == [rid] and C.count(db.conn, cid) == 1
    r = recs[0]
    assert r["told_to"] == "Hirurgija, dr Jović" and r["told_by"] == "pat" and r["told_by_name"] == "dr Petar Patolog"
    assert r["read_back"] == 1 and r["reached"] == 1 and r["host"]
    assert db.rev(cid) == rev                                    # never a conflict for a colleague's draft
    assert live.counters(db.conn)[live.CASES] == before + 1      # the other PCs redraw the case
    audit = db.conn.execute("SELECT action, snapshot, user FROM audit WHERE case_id=? ORDER BY id DESC LIMIT 1",
                            (cid,)).fetchone()
    assert audit["action"] == "saopšteno" and "Hirurgija, dr Jović (Telefon)" in audit["snapshot"]
    assert audit["user"] == "pat"
    line = C.describe(r)
    assert "Hitan nalaz" in line and "ponovio/la nalaz" in line and "saopštio/la dr Petar Patolog" in line
    assert line.endswith("Karcinom u materijalu holecistektomije.")


def test_what_a_record_needs(env, protocols):
    db, u = env
    cid = _case(db, protocols)
    ok = dict(kind="hitan", told_to="Interna", channel="telefon", user=u["pat"])
    with pytest.raises(ValueError, match="vrstu"):
        C.add(db.conn, cid, **{**ok, "kind": "x"})
    with pytest.raises(ValueError, match="način"):
        C.add(db.conn, cid, **{**ok, "channel": "mejl"})
    with pytest.raises(ValueError, match="kome"):
        C.add(db.conn, cid, **{**ok, "told_to": "   "})
    with pytest.raises(ValueError, match="budućnosti"):
        C.add(db.conn, cid, **ok, told_at=(datetime.now() + timedelta(hours=2)).isoformat(timespec="seconds"))
    with pytest.raises(ValueError, match="ispravni"):
        C.add(db.conn, cid, **ok, told_at="sutra")
    with pytest.raises(ValueError, match="ne postoji"):
        C.add(db.conn, 9999, **ok)
    assert C.records(db.conn, cid) == [] and C.records(db.conn, None) == []


def test_flag_and_the_reminder(env, protocols):
    db, u = env
    cid = _case(db, protocols)
    assert not C.flagged(db.conn, cid) and not C.needs_reminder(db.conn, cid)
    assert C.set_flag(db.conn, cid, True, u["pat"]) and not C.set_flag(db.conn, cid, True, u["pat"])
    assert C.flagged(db.conn, cid) and C.needs_reminder(db.conn, cid)
    C.add(db.conn, cid, kind="neocekivan", told_to="Ginekologija", channel="telefon", user=u["pat"], reached=False)
    assert C.needs_reminder(db.conn, cid)                        # an attempt alone does not count
    C.add(db.conn, cid, kind="neocekivan", told_to="Ginekologija", channel="licno", user=u["pat"])
    assert not C.needs_reminder(db.conn, cid)
    assert C.set_flag(db.conn, cid, False, u["pat"]) and not C.flagged(db.conn, cid)
    actions = [r[0] for r in db.conn.execute("SELECT action FROM audit WHERE case_id=? ORDER BY id", (cid,))]
    assert "hitan/neočekivan nalaz: označeno" in actions and "hitan/neočekivan nalaz: skinuto" in actions
    assert "saopštenje – nije dobijen" in actions
    with pytest.raises(ValueError, match="ne postoji"):
        C.set_flag(db.conn, 9999, True)


def test_report_line(env, protocols):
    db, u = env
    cid = _case(db, protocols, status="final", user=u["pat"])
    assert C.with_report_line("Izveštaj.\n", db.conn, cid) == "Izveštaj.\n"
    C.add(db.conn, cid, kind="drugo", told_to="Uprava", channel="drugo", user=u["pat"])          # not this kind
    C.add(db.conn, cid, kind="hitan", told_to="Dežurni hirurg", channel="telefon", user=u["pat"],
          reached=False, told_at="2026-12-03T10:00:00")                                         # not reached
    assert C.with_report_line("Izveštaj.\n", db.conn, cid) == "Izveštaj.\n"
    C.add(db.conn, cid, kind="hitan", told_to="Dežurni hirurg", channel="telefon", user=u["pat"],
          told_at="2026-12-03T10:20:00")
    C.add(db.conn, cid, kind="ex_tempore", told_to="Sala 3", channel="licno", user=u["pat"],
          told_at="2026-12-03T09:05:00")
    text = C.with_report_line("Izveštaj.\n", db.conn, cid)
    assert text == ("Izveštaj.\n\nNalaz saopšten: Sala 3, 03.12.2026. 09:05, lično; "
                    "Dežurni hirurg, 03.12.2026. 10:20, telefon.\n")
    assert "Nalaz saopšten" not in db.get(cid)["report_text"]   # the signed text itself never changes
    db.set_setting(C.REPORT_LINE_KEY, "0")
    assert not C.report_line_on(db.conn) and C.with_report_line("Izveštaj.\n", db.conn, cid) == "Izveštaj.\n"
    assert C.with_report_line("x", db.conn, None) == "x"


def test_pick_list_grows_from_use(env, protocols):
    db, u = env
    cid = _case(db, protocols)
    for who in ("Interna, dr Ilić", "Hirurgija", "Hirurgija", "Urologija", "Hirurgija", "Urologija"):
        C.add(db.conn, cid, kind="drugo", told_to=who, channel="telefon", user=u["pat"])
    assert C.told_to_choices(db.conn) == ["Hirurgija", "Urologija", "Interna, dr Ilić"]


def test_urgent_list_is_the_administrators(env):
    db, _ = env
    assert C.urgent_list(db.conn) == C.DEFAULT_URGENT_LIST and "Vaskulitis" in C.DEFAULT_URGENT_LIST
    db.set_setting(C.URGENT_LIST_KEY, "Tuberkuloza\nMeningitis")
    assert C.urgent_list(db.conn) == "Tuberkuloza\nMeningitis"
    db.set_setting(C.URGENT_LIST_KEY, "")
    assert C.urgent_list(db.conn) == ""


def test_period_list_and_excel(env, protocols, tmp_path):
    db, u = env
    a = _case(db, protocols, "901/26")
    b = _case(db, protocols, "902/26")
    C.add(db.conn, a, kind="hitan", told_to="Hirurgija", channel="telefon", user=u["pat"],
          told_at="2026-11-30T08:00:00", read_back=True)
    C.add(db.conn, b, kind="ex_tempore", told_to="Sala 1", channel="licno", user=u["rez"],
          told_at="2026-12-01T12:30:00", note="Benigno.")
    C.add(db.conn, b, kind="hitan", told_to="Interna", channel="telefon", user=u["pat"],
          told_at="2026-10-01T12:30:00")
    recs = C.period(db.conn, "2026-11-30", "2026-12-01")
    assert [r["case_number"] for r in recs] == ["902/26", "901/26"]          # newest first, October left out
    rows = C.table_rows(recs)
    assert rows[0][:9] == ["01.12.2026. 12:30", "902/26", "P-12", "Ex tempore rezultat", "Sala 1", "Lično", "ne", "da",
                           "dr Rade Rezident"] and rows[0][9] == "Benigno."
    assert rows[1][6] == "da"
    path = tmp_path / "saopstenja.xlsx"
    C.to_xlsx(path, recs)
    from openpyxl import load_workbook
    ws = load_workbook(path).active
    assert [c.value for c in ws[1]][:3] == C.HEADER[:3] and ws.cell(2, 2).value == "902/26" and ws.max_row == 3


# ---------------------------------------------------------------- the window (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def window(qapp, protocols, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox
    import sinoptik.ui.main_window as MW
    from sinoptik.ui import communications as UI
    asked, answers, choices = [], [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)
    monkeypatch.setattr(UI, "_ask", lambda box, ch: asked.append(box.text()) or (choices.pop(0) if choices else None))

    def exec_(d):                         # the dialog of one record: fills what the test gave, presses „Upiši”
        if not answers:
            return 0
        fill = answers.pop(0)
        if fill.get("told_to") is not None:
            d.told_to.setEditText(fill["told_to"])
        if fill.get("channel"):
            d.channel.setCurrentIndex(d.channel.findData(fill["channel"]))
        if fill.get("kind"):
            d.kind.setCurrentIndex(d.kind.findData(fill["kind"]))
        d.read_back.setChecked(fill.get("read_back", False))
        d.attempt.setChecked(fill.get("attempt", False))
        d.seen_kind = d.kind.currentData()
        exec_.last = d
        d.accept()
        return 1 if d.record_id else 0
    monkeypatch.setattr(UI.CommDialog, "exec", exec_)
    made = []

    def make(db, user):
        w = MW.MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        w.asked, w.fills, w.choices, w.exec_ = asked, answers, choices, exec_
        made.append(w)
        return w
    yield make
    for w in made:
        UI.close_offer(w)
        w.dirty = False
        w.close()
        for f in w.findChildren(MW._ActivityFilter):
            QApplication.instance().removeEventFilter(f)


def _pick(w, pid=PROTO):
    from PySide6.QtCore import Qt
    w.f_protocol.setCurrentIndex(w.f_protocol.findData(pid, Qt.UserRole))
    w._protocol_changed(0)


def _tab(w):
    return w.right_tabs.tabText(w.right_tabs.indexOf(w.comm_panel))


def test_window_flag_tab_and_record(window, env, protocols):
    db, u = env
    w = window(db, u["pat"])
    assert not w.f_urgent.isHidden() and not w.f_urgent.isEnabled() and not w.a_comm.isEnabled()   # not saved yet
    _pick(w)
    w.f_case.setText("910/26")
    assert w.save("draft")
    cid = w.case_id
    assert w.f_urgent.isEnabled() and w.a_comm.isEnabled() and w.comm_panel.add_btn.isEnabled()
    assert "Vaskulitis" in w.f_urgent.toolTip() and "Vaskulitis" in w.comm_panel.help.text()
    w.f_urgent.setChecked(True)
    assert C.flagged(db.conn, cid)
    w.fills.append({"told_to": "Hirurgija, dr Jović", "channel": "telefon", "read_back": True})
    w.a_comm.trigger()
    assert [r["told_to"] for r in C.records(db.conn, cid)] == ["Hirurgija, dr Jović"]
    assert w.exec_.last.seen_kind == "hitan" and _tab(w) == "Saopšteno (1)"
    assert w.comm_panel.list.count() == 1 and "Hirurgija, dr Jović (Telefon)" in w.comm_panel.list.item(0).text()
    assert "Nalaz saopšten: Hirurgija, dr Jović, " in w.preview.toPlainText()
    w.fills.append({"told_to": ""})                                  # nothing typed: the dialog says so
    assert not w.comm_panel.add_btn.click() and any("kome" in a for a in w.asked)
    assert C.count(db.conn, cid) == 1
    w.new_case(ask=False)
    assert not w.f_urgent.isChecked() and _tab(w) == "Saopšteno" and w.comm_panel.list.count() == 0
    w.open_case(cid)
    assert w.f_urgent.isChecked() and _tab(w) == "Saopšteno (1)"


def test_sign_out_reminds_never_blocks(window, env):
    db, u = env
    w = window(db, u["pat"])
    _pick(w)
    w.f_case.setText("911/26")
    assert w.save("draft")
    w.f_urgent.setChecked(True)
    w.choices.append(None)                                             # „Odustani”: back to the case
    w.finalize()
    assert db.get(w.case_id)["status"] == "draft" and any("saopštenje nije upisano" in a for a in w.asked)
    w.choices.append("write")                                          # „Upiši saopštenje”, then the signature
    w.fills.append({"told_to": "Interna", "channel": "licno", "kind": "neocekivan"})
    w.finalize()
    c = db.get(w.case_id)
    assert c["status"] == "final" and C.records(db.conn, w.case_id)[0]["kind"] == "neocekivan"
    assert "Nalaz saopšten" not in c["report_text"]                     # stored signed text: no line
    from PySide6.QtGui import QGuiApplication
    assert "Nalaz saopšten: Interna, " in QGuiApplication.clipboard().text()      # the copied report has it
    # a record after signing does not reopen the case
    w.fills.append({"told_to": "Interna, dr Ilić", "channel": "telefon", "kind": "hitan"})
    assert w.a_comm.isEnabled()
    w.a_comm.trigger()
    assert C.count(db.conn, w.case_id) == 2 and db.get(w.case_id)["status"] == "final"

    w.new_case(ask=False)
    _pick(w)
    w.f_case.setText("912/26")
    assert w.save("draft")
    w.f_urgent.setChecked(True)
    w.choices.append("sign")                                           # „Potpiši bez toga”
    w.finalize()
    assert db.get(w.case_id)["status"] == "final" and C.count(db.conn, w.case_id) == 0


def test_ex_tempore_offer(window, env):
    db, u = env
    w = window(db, u["pat"])
    _pick(w)
    w.f_case.setText("913/26")
    w.f_frozen.setChecked(True)
    w.f_frozen_text.setPlainText("Maligno.")
    w.finalize()
    et = w.case_id
    box = w._comm_offer
    assert db.get(et)["status"] == "final" and box is not None and box.isVisible() and not box.isModal()
    w.fills.append({"told_to": "Sala 2, dr Marić", "channel": "licno"})
    box.write_button.click()
    from PySide6.QtCore import QCoreApplication
    QCoreApplication.processEvents()
    recs = C.records(db.conn, et)
    assert [r["kind"] for r in recs] == ["ex_tempore"] and w._comm_offer is None
    from PySide6.QtGui import QGuiApplication
    assert "Nalaz saopšten: Sala 2, dr Marić, " in QGuiApplication.clipboard().text()
    # a second ex tempore: the offer closes by itself when another case is opened
    w.new_case(ask=False)
    _pick(w)
    w.f_case.setText("915/26")
    w.f_frozen.setChecked(True)
    w.f_frozen_text.setPlainText("Benigno.")
    w.finalize()
    assert w._comm_offer is not None
    w.new_case(ask=False)
    assert w._comm_offer is None
    # a case that is not an ex tempore gets no offer
    _pick(w)
    w.f_case.setText("917/26")
    w.finalize()
    assert db.get(w.case_id)["status"] == "final" and w._comm_offer is None


def test_who_sees_it(window, env, protocols):
    db, u = env
    cid = _case(db, protocols, "920/26", user=u["rez"])
    db.conn.execute("UPDATE cases SET assigned_to='pat' WHERE id=?", (cid,))
    db.conn.commit()
    w = window(db, u["rez"])                                           # the resident writes records too
    w.open_case(cid)
    assert w.a_comm.isVisible() and w.a_comm.isEnabled() and w.f_urgent.isEnabled()
    assert w.right_tabs.isTabVisible(w.right_tabs.indexOf(w.comm_panel))
    t = window(db, u["teh"])                                           # the grossing window: nothing of it
    assert not t.a_comm.isVisible()
    assert t.f_urgent.isHidden()


def test_administrator_window(window, env, protocols, monkeypatch, tmp_path):
    db, u = env
    cid = _case(db, protocols, "930/26")
    C.add(db.conn, cid, kind="hitan", told_to="Hirurgija", channel="telefon", user=u["pat"], told_at=_ago(1))
    w = window(db, u["admin"])
    from sinoptik.ui import communications as UI
    d = UI.CommAdminDialog(db, w)
    assert d.table.rowCount() == 1 and d.table.item(0, 1).text() == "930/26" and "Hitan nalaz: 1" in d.count.text()
    path = tmp_path / "s.xlsx"
    monkeypatch.setattr(UI.QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
    d.export()
    assert path.exists()
    d.line_box.setChecked(False)
    assert db.setting(C.REPORT_LINE_KEY) == "0"
    d.urgent.setPlainText("Tuberkuloza\n\n  \nMeningitis")
    d.save_list()
    assert C.urgent_list(db.conn) == "Tuberkuloza\nMeningitis"
    d.close()
    r = window(db, u["rez"])
    called = []
    monkeypatch.setattr(UI, "CommAdminDialog", lambda *a: called.append(a))
    UI.show_admin(r)                                                   # Administrator only
    assert called == []
