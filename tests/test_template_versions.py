"""P14: template version control – a version identity per template (edition + content hash), the registry of seen
versions, the version each case was started and signed with, the quiet line „Šablon je izmenjen od početka rada”
with „Šta je promenjeno”, signed reports that never change with the template, and the Administrator's window
„Verzije šablona…” with a diff between any two versions and Excel export."""
import copy
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import template_versions as T  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import Protocol, load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PID = "nt_skin"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    mk = lambda n, full, role: db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False)
    return {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist")}


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "t.db", dict(protocols))
    return db, _users(db)


def changed(p: Protocol) -> Protocol:
    """A new version of the template: an option reworded, one removed, one added, an item added, an item removed."""
    q = copy.deepcopy(p)
    proc = next(it for s in q.sections for it in s.items if it.id == "procedure")
    proc.options = [o for o in proc.options if o.id != "shave"]
    proc.options[0].label = proc.options[0].label + " (nova formulacija)"
    proc.options.append(copy.deepcopy(proc.options[-1]))
    proc.options[-1].id, proc.options[-1].label = "laser", "Laserska ekscizija"
    sec = next(s for s in q.sections if any(it.id == "site_detail" for it in s.items))
    extra = copy.deepcopy(next(it for it in sec.items if it.id == "site_detail"))
    extra.id, extra.label = "site_side", "Strana"
    sec.items = [it for it in sec.items if it.id != "site_detail"] + [extra]
    return q


def _case(db, protocols, user, answers=None, status="draft", number="100/26", protocol=None):
    meta = {"case_number": number, "patient_id": "P-1", "pathologist": ""}
    return db.save(None, meta, protocol or protocols[PID], answers or {"procedure": "shave", "site_detail": "levo"},
                   "TEKST", status, user=user)


# ---------------------------------------------------------------- version identity
def test_hash_ignores_key_order_and_whitespace(tmp_path):
    src = json.loads((ROOT / "protocols" / f"{PID}.json").read_text(encoding="utf-8"))
    a = tmp_path / "a" / f"{PID}.json"
    b = tmp_path / "b" / f"{PID}.json"
    a.parent.mkdir()
    b.parent.mkdir()

    def reverse(o):
        if isinstance(o, dict):
            return {k: reverse(o[k]) for k in reversed(list(o))}
        if isinstance(o, list):
            return [reverse(x) for x in o]
        return o
    a.write_text(json.dumps(src, ensure_ascii=False), encoding="utf-8")
    b.write_text(json.dumps(reverse(src), ensure_ascii=False, indent=7), encoding="utf-8")
    pa, pb = Protocol.load(a), Protocol.load(b)
    assert T.current_hash(pa) == T.current_hash(pb)
    assert T.dumps({"b": 1, "a": [1, 2]}) == T.dumps({"a": [1, 2], "b": 1}) == '{"a":[1,2],"b":1}'


def test_hash_follows_wording_not_hints_notes_or_visibility(protocols):
    p = protocols[PID]
    h = T.current_hash(p)
    q = copy.deepcopy(p)
    it = q.sections[0].items[0]
    it.hint, it.note, it.show_if = "novi savet", "Z", {"item": "x", "in": ["y"]}
    q.notes = {"Z": {"title": "x", "text": "y"}}
    assert T.current_hash(q) == h                   # hints, notes and show_if (the cytology switches) do not count
    it.label = it.label + "!"
    assert T.current_hash(q) != h
    assert T.current_hash(p) == h                   # the original is unchanged
    assert len(T.label(p.version, h).split(" · ")[1]) == T.SHORT


def test_every_shipped_template_has_a_version(protocols):
    hashes = {pid: T.current_hash(p) for pid, p in protocols.items()}
    assert len(hashes) == len(protocols) and all(len(h) == 64 for h in hashes.values())


# ---------------------------------------------------------------- tables and the registry
def test_tables_without_a_new_schema_number(env):
    db, _ = env
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master")}
    assert {"template_versions", "case_templates"} <= names
    T.create(db.conn)                                # again at the next start: nothing breaks


def test_registry_baseline_and_new_versions(env, protocols):
    db, _ = env
    assert T.register(db.conn, protocols, program_version="0.90.0", host="PC-1") == len(protocols)
    assert T.register(db.conn, protocols, program_version="0.90.0", host="PC-1") == 0
    first = T.versions(db.conn, PID)
    assert len(first) == 1 and first[0]["baseline"] == 1 and first[0]["program_version"] == "0.90.0"
    new = changed(protocols[PID])
    assert T.register(db.conn, {PID: new}, program_version="0.95.0", host="PC-2") == 1
    vs = T.versions(db.conn, PID)
    assert [v["baseline"] for v in vs] == [1, 0] and vs[1]["program_version"] == "0.95.0" and vs[1]["host"] == "PC-2"
    assert T.content(db.conn, PID, vs[0]["hash"]) == T.canonical(protocols[PID])     # the JSON of each version kept
    assert T.content(db.conn, PID, vs[1]["hash"]) == T.canonical(new)


def test_version_at(env, protocols):
    db, _ = env
    rows = [{"hash": "a", "first_seen": "2026-12-01T08:00:00"}, {"hash": "b", "first_seen": "2026-12-10T08:00:00"}]
    assert T.version_at(db.conn, PID, "2026-01-01T00:00:00", rows) == "a"      # before every version: the baseline
    assert T.version_at(db.conn, PID, "2026-12-05T00:00:00", rows) == "a"
    assert T.version_at(db.conn, PID, "2026-12-10T08:00:00", rows) == "b"
    assert T.version_at(db.conn, PID, None, rows) == "a"
    assert T.version_at(db.conn, "nepoznat", "2026-12-05", []) is None


# ---------------------------------------------------------------- per case
def test_case_records_started_and_signed_version(env, protocols):
    db, u = env
    cid = _case(db, protocols, u["pat"])
    h = T.current_hash(protocols[PID])
    r = db.conn.execute("SELECT * FROM case_templates WHERE case_id=?", (cid,)).fetchone()
    assert r["started_hash"] == h and r["signed_hash"] is None and r["protocol_id"] == PID
    assert T.versions(db.conn, PID)[0]["hash"] == h      # a save registers the version it uses
    new = changed(protocols[PID])
    c = db.get(cid)
    db.save(cid, {"case_number": "100/26", "patient_id": "P-1", "pathologist": ""}, new, c["answers"], "T2",
            "final", user=u["pat"], expected_rev=c["rev"])
    r = db.conn.execute("SELECT * FROM case_templates WHERE case_id=?", (cid,)).fetchone()
    assert r["started_hash"] == h and r["signed_hash"] == T.current_hash(new)


def test_changing_the_protocol_restarts_the_version(env, protocols):
    db, u = env
    cid = _case(db, protocols, u["pat"])
    c = db.get(cid)
    other = protocols["nt_appendix"]
    db.save(cid, {"case_number": "100/26", "patient_id": "P-1", "pathologist": ""}, other, {}, "T", "draft",
            user=u["pat"], expected_rev=c["rev"])
    r = db.conn.execute("SELECT * FROM case_templates WHERE case_id=?", (cid,)).fetchone()
    assert r["protocol_id"] == "nt_appendix" and r["started_hash"] == T.current_hash(other)


def test_old_case_gets_the_version_of_its_creation(env, protocols):
    db, u = env
    old_p, new_p = protocols[PID], changed(protocols[PID])
    with db.conn:
        T.ensure(db.conn, old_p, at="2025-01-01T08:00:00")
        T.ensure(db.conn, new_p, at="2025-03-01T08:00:00")
    cid = _case(db, protocols, u["pat"])
    with db.conn:                                     # a case from before BRPIS kept versions
        db.conn.execute("DELETE FROM case_templates WHERE case_id=?", (cid,))
        db.conn.execute("UPDATE cases SET created_at='2025-02-01T10:00:00' WHERE id=?", (cid,))
    assert T.case_versions(db.conn, db.get(cid))["recorded"] is False
    ch = T.changed_since_start(db.conn, cid, new_p)    # inferred, nothing written
    assert ch and ch["old"] == T.current_hash(old_p) and ch["new"] == T.current_hash(new_p)
    assert db.conn.execute("SELECT COUNT(*) FROM case_templates WHERE case_id=?", (cid,)).fetchone()[0] == 0
    c = db.get(cid)
    db.save(cid, {"case_number": "100/26", "patient_id": "P-1", "pathologist": ""}, new_p, c["answers"], "T",
            "draft", user=u["pat"], expected_rev=c["rev"])
    r = db.conn.execute("SELECT * FROM case_templates WHERE case_id=?", (cid,)).fetchone()
    assert r["started_hash"] == T.current_hash(old_p) and r["started_at"] == "2025-02-01T10:00:00"
    assert T.changed_since_start(db.conn, cid, new_p)["old"] == T.current_hash(old_p)


def test_change_since_start_diff_and_orphans(env, protocols):
    db, u = env
    cid = _case(db, protocols, u["pat"])
    old_p, new_p = protocols[PID], changed(protocols[PID])
    assert T.changed_since_start(db.conn, cid, old_p) is None
    T.ensure(db.conn, new_p)
    ch = T.changed_since_start(db.conn, cid, new_p)
    assert ch and ch["info"]["hash"] == T.current_hash(new_p)
    assert T.line_text(ch).startswith(T.LINE + " (nova verzija od ")
    rows = T.diff(T.content(db.conn, PID, ch["old"]), T.content(db.conn, PID, ch["new"]))
    kinds = {(r["kind"], r["what"]) for r in rows}
    assert {("dodato", "opcija"), ("uklonjeno", "opcija"), ("izmenjeno", "opcija"), ("dodato", "stavka"),
            ("uklonjeno", "stavka")} <= kinds
    assert any(r["new"] == "Laserska ekscizija" for r in rows)
    assert any(r["new"].endswith("(nova formulacija)") for r in rows)
    text = T.diff_text(rows)
    assert "DODATO" in text and "UKLONJENO" in text and "IZMENJENO" in text and "Strana" in text
    orphans = T.orphan_answers(db.get(cid)["answers"], T.canonical(old_p), T.canonical(new_p))
    whys = {o["why"] for o in orphans}
    assert whys == {"opcija više ne postoji", "stavka je uklonjena"}
    assert any(o["answer"] == "levo" for o in orphans)          # in the old wording, to enter again
    assert db.get(cid)["answers"]["procedure"] == "shave"         # nothing dropped from the case
    assert T.diff_text([]).startswith("Nema razlika")


def test_signed_report_never_follows_the_template(env, protocols):
    db, u = env
    cid = _case(db, protocols, u["pat"], status="final")
    old_p, new_p = protocols[PID], changed(protocols[PID])
    assert T.signed_text_needed(db.conn, cid, old_p) is None          # unchanged: the rendering is the signed text
    assert T.signed_text_needed(db.conn, cid, new_p) == "TEKST"       # changed: the stored signed text
    assert T.changed_since_start(db.conn, cid, new_p) is None         # no line on a signed case
    draft = _case(db, protocols, u["pat"], number="101/26")
    assert T.signed_text_needed(db.conn, draft, new_p) is None


def test_old_signed_case_keeps_its_text(env, protocols):
    db, u = env
    old_p, new_p = protocols[PID], changed(protocols[PID])
    with db.conn:
        T.ensure(db.conn, old_p, at="2025-01-01T08:00:00")
    cid = _case(db, protocols, u["pat"], status="final")
    with db.conn:
        db.conn.execute("DELETE FROM case_templates WHERE case_id=?", (cid,))
        db.conn.execute("UPDATE cases SET created_at='2025-01-20T10:00:00', finalized_at='2025-01-21T10:00:00'"
                        " WHERE id=?", (cid,))
    assert T.signed_text_needed(db.conn, cid, old_p) is None
    with db.conn:
        T.ensure(db.conn, new_p, at="2025-03-01T08:00:00")
    assert T.signed_text_needed(db.conn, cid, new_p) == "TEKST"


def test_unsigned_on_older_and_overview(env, protocols, tmp_path):
    db, u = env
    a = _case(db, protocols, u["pat"], number="100/26")
    _case(db, protocols, u["pat"], number="101/26", status="final")
    new_p = changed(protocols[PID])
    with db.conn:
        T.ensure(db.conn, new_p)
    current = {**protocols, PID: new_p}
    assert T.unsigned_on_older(db.conn, current) == {PID: 1}
    rows = T.overview(db.conn, current)
    row = next(r for r in rows if r["protocol_id"] == PID)
    assert row["older"] == 1 and row["seen"] == 2 and row["hash"] == T.current_hash(new_p)
    table = T.table_rows([row])[0]
    assert table[1] == PID and table[3] == T.short(row["hash"]) and table[8] == "1"
    path = tmp_path / "v.xlsx"
    T.to_xlsx(path, rows)
    from openpyxl import load_workbook
    ws = load_workbook(path).worksheets[0]
    assert ws.cell(1, 1).value == "Šablon" and ws.max_row == len(rows) + 1
    found = next(r for r in ws.iter_rows(min_row=2, values_only=True) if r[1] == PID)
    assert found[8] == 1 and isinstance(found[3], str)
    c = db.get(a)
    db.save(a, {"case_number": "100/26", "patient_id": "P-1", "pathologist": ""}, new_p, c["answers"], "T", "final",
            user=u["pat"], expected_rev=c["rev"])
    assert T.unsigned_on_older(db.conn, current) == {}


def test_register_quietly_survives_a_broken_connection(protocols, tmp_path):
    db = CaseDB(tmp_path / "q.db", dict(protocols))
    db.conn.close()
    assert T.register_quietly(db, protocols) == 0


# ---------------------------------------------------------------- the windows (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def window(qapp, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox
    import sinoptik.ui.main_window as MW
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    made = []

    def make(db, user, protocols):
        w = MW.MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        made.append(w)
        return w
    yield make
    for w in made:
        w.dirty = False
        w.close()
        for f in w.findChildren(MW._ActivityFilter):
            QApplication.instance().removeEventFilter(f)


def test_quiet_line_and_changes_dialog(window, env, protocols, monkeypatch):
    from sinoptik.ui import template_versions as UI
    db, u = env
    cid = _case(db, protocols, u["pat"])
    current = dict(protocols)
    w = window(db, u["pat"], current)
    w.open_case(cid)
    assert w.tv_box.isHidden()                               # template unchanged: nothing shown
    current[PID] = changed(protocols[PID])                   # a new program version brought a new template
    w.open_case(cid)
    assert not w.tv_box.isHidden() and w.l_tv.text().startswith(T.LINE)
    assert w.form.isEnabled()                                # nothing blocks
    seen = {}
    monkeypatch.setattr(UI.ChangesDialog, "exec", lambda d: seen.setdefault("d", d) and 0)
    w.tv_btn.click()
    d = seen["d"]
    assert "Laserska ekscizija" in d.text.toPlainText() and d.orphans.rowCount() == 2
    assert w.answers["procedure"] == "shave"                 # the old answer stays in the case


def test_signed_case_previews_and_copies_its_stored_text(window, env, protocols):
    from PySide6.QtGui import QGuiApplication
    db, u = env
    cid = _case(db, protocols, u["pat"], status="final")
    current = dict(protocols)
    w = window(db, u["pat"], current)
    w.open_case(cid)
    # code review C38 (decision 1 of fix group 2): a signed case always shows its stored text, template changed or not
    assert w.report_text().startswith("TEKST")
    current[PID] = changed(protocols[PID])
    w.open_case(cid)
    assert w.report_text().startswith("TEKST") and w.tv_box.isHidden()
    w.copy_report(silent=True)
    assert QGuiApplication.clipboard().text().startswith("TEKST")


def test_admin_window(window, env, protocols, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog
    from sinoptik.ui import template_versions as UI
    db, u = env
    _case(db, protocols, u["pat"])
    current = dict(protocols)
    current[PID] = changed(protocols[PID])
    w = window(db, u["admin"], current)
    d = UI.VersionsDialog(db, current, w)
    assert d.table.rowCount() == len(current)
    assert "nepotpisanih slučajeva na starijoj verziji: 1" in d.count.text()
    d.only_older.setChecked(True)
    assert d.table.rowCount() == 1
    d.table.selectRow(0)
    assert d.pid == PID and d.versions.rowCount() == 2 and "Laserska ekscizija" in d.diff.toPlainText()
    d.v_from.setCurrentIndex(1)
    d.show_diff()
    assert d.diff.toPlainText().startswith("Izaberite dve")
    path = tmp_path / "x.xlsx"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
    d.export()
    assert path.is_file()
    d.close()
    assert any(a.text() == "Verzije šablona…" for a in w.settings_menu.actions())
