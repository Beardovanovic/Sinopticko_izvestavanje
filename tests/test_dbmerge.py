"""G7 (coordinator design, 6 Dec 2026): cases from an old local database into the department database – dry run,
backup first, only new cases with all their rows, conflicts never written, authors as disabled accounts, a second
run changes nothing, the source file is never touched."""
import hashlib
import os
import sqlite3
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S

from sinoptik import dbmerge, storage
from sinoptik.engine import load_all

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("merge") / "base.db", protocols)


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "machine_dir", lambda: tmp_path / "programdata")


@pytest.fixture
def dbs(base, protocols, tmp_path):
    """(shared db, its users, old local db, its users) – two separate copies of the template."""
    (tmp_path / "server").mkdir()
    (tmp_path / "pc").mkdir()
    shared, su = S.fresh(base, tmp_path / "server", protocols, "sinoptik.db")
    local, lu = S.fresh(base, tmp_path / "pc", protocols, "sinoptik.db")
    return shared, su, local, lu


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _final(db, user, number, text="tekst", protocols=None):
    case = S.new_case(db, user, number=number)
    p = db.protocols["breast_invasive_res"]
    db.save(case["case_id"], {"case_number": number, "patient_id": case["patient_id"], "assigned_to": "pat",
                              "pathologist": case["pathologist"]}, p, {}, text, "final", user=user)
    return case


def _close(db):
    db.conn.close()
    return db.path


def _plan(shared, path, key=None):
    with dbmerge.Source(path, key, shared.protocols, target=shared) as src:
        return dbmerge.make_plan(shared, src)


def _run(shared, admin, path, key=None, **kw):
    with dbmerge.Source(path, key, shared.protocols, target=shared) as src:
        return dbmerge.run(shared, src, admin, **kw)


# ================================================================ dry run
def test_dry_run_sorts_cases_into_new_identical_and_conflicting_and_writes_nothing(dbs):
    shared, su, local, lu = dbs
    _final(shared, su["pat"], "10/26", "isti tekst")
    _final(shared, su["pat"], "11/26", "tekst na serveru")
    _final(shared, su["pat"], "20-22/26")
    _final(local, lu["pat"], "10/26", "isti tekst")                 # identical
    _final(local, lu["pat"], "11/26", "drugi tekst na računaru")     # same number, other content
    _final(local, lu["pat"], "21/26")                                # inside the range 20-22/26 on the server
    _final(local, lu["pat"], "30/26")                                # new
    _final(local, lu["pat"], "31-32/26")                             # new range
    # an identical case is a copy of the same signed case, so it carries the same sign-out time (on a slow PC the
    # two _final calls above can fall in different seconds)
    signed = shared.conn.execute("SELECT finalized_at FROM cases WHERE case_number='10/26'").fetchone()[0]
    with local.conn:
        local.conn.execute("UPDATE cases SET finalized_at=? WHERE case_number='10/26'", (signed,))
    path = _close(local)
    before_src, before_dst = _sha(path), shared.count()
    plan = _plan(shared, path)
    assert sorted(c.number for c in plan.new) == ["30/26", "31-32/26"]
    assert [c.number for c in plan.same] == ["10/26"]
    assert {c.number: c.reason for c in plan.conflicts} == {"11/26": "isti broj, drugačiji sadržaj",
                                                            "21/26": "broj se preklapa sa: 20-22/26"}
    assert shared.count() == before_dst and _sha(path) == before_src
    text = plan.summary()
    assert "novih (biće uvezeni): 2" in text and "u sukobu" in text and "0012345" not in text
    listing = dbmerge.conflicts_text(plan)
    assert "11/26" in listing and "21/26" in listing and "0012345" not in listing


def test_dry_run_reports_authors_and_what_is_left_out(dbs):
    shared, _su, local, lu = dbs
    local.users.create("stari", "Stari Patolog", "pathologist", "lozinka-1234", title="dr", must_change=False)
    stari = local.users.get("stari")
    S.add_antibodies(local, lu["admin"], ["ER", "PR"])
    _final(local, stari, "40/26")
    _final(local, lu["pat"], "41/26")
    local.set_setting("nesto", "1")
    plan = _plan(shared, _close(local))
    assert [u["username"] for u in plan.users_new] == ["stari"]
    assert "pat" in plan.users_found and "stari" in plan.summary()
    labels = dict(plan.left_out)
    assert "spisak antitela" in labels and "settings" not in labels


# ================================================================ the import
def test_import_brings_new_cases_with_their_rows_and_skips_the_rest(dbs, tmp_path):
    shared, su, local, lu = dbs
    sids = S.add_antibodies(shared, su["admin"], ["ER", "PR", "Ki-67"])
    lids = S.add_antibodies(local, lu["admin"], ["Ki-67", "PR", "ER"])       # other ids for the same names
    assert sids["ER"] != lids["ER"]
    _final(shared, su["pat"], "11/26", "tekst na serveru")
    c = _final(local, lu["pat"], "50/26", "nalaz pedeset")
    oid = S.order(local, lu["pat"], case=c, block="A1", antibodies=[lids["ER"], lids["PR"]])
    local.add_addendum(c["case_id"], "dopuna pedeset", lu["pat"], "sig")
    _final(local, lu["pat"], "11/26", "drugi tekst")
    path = _close(local)
    src_sha = _sha(path)
    res = _run(shared, su["admin"], path)
    assert res.imported == 1 and len(res.conflicts) == 1 and res.backup is not None and res.backup.is_file()
    assert storage.verify(res.backup, None) == 1                   # the shared database before the import
    assert _sha(path) == src_sha
    new = shared.conn.execute("SELECT * FROM cases WHERE case_number='50/26'").fetchone()
    assert new["report_text"] == "nalaz pedeset" and new["status"] == "final"
    assert [r[0] for r in shared.conn.execute("SELECT text FROM addenda WHERE case_id=?", (new["id"],))] == \
        ["dopuna pedeset"]
    order = shared.conn.execute("SELECT * FROM lab_orders WHERE case_id=?", (new["id"],)).fetchone()
    assert order is not None and order["case_number"] == "50/26" and oid
    svc = shared.conn.execute("SELECT lab, name FROM lab_services WHERE id=?", (order["service_id"],)).fetchone()
    assert tuple(svc) == S.IHC
    abs_ = shared.conn.execute("SELECT antibody_id, name FROM lab_order_antibodies WHERE order_id=? ORDER BY n",
                               (order["id"],)).fetchall()
    assert [(r[0], r[1]) for r in abs_] == [(sids["ER"], "ER"), (sids["PR"], "PR")]
    assert shared.conn.execute("SELECT COUNT(*) FROM case_nums WHERE case_id=?", (new["id"],)).fetchone()[0] == 1
    assert shared.search("pedeset")                                 # the text index knows the new case
    audit = [r[0] for r in shared.conn.execute("SELECT action FROM audit WHERE case_id=?", (new["id"],))]
    assert "import" in audit and len(audit) > 1                      # its own history came along
    server_11 = shared.conn.execute("SELECT report_text FROM cases WHERE case_number='11/26'").fetchall()
    assert [r[0] for r in server_11] == ["tekst na serveru"]       # a conflict is never written
    assert dbmerge.history(shared)[-1]["new"] == 1


def test_a_second_run_changes_nothing(dbs):
    shared, su, local, lu = dbs
    c = _final(local, lu["pat"], "60/26")
    S.order(local, lu["pat"], service=S.LEVELS, case=c, block="B1", levels=2)
    path = _close(local)
    _run(shared, su["admin"], path)
    counts = {t: shared.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("cases", "lab_orders", "audit", "addenda", "report_versions", "users", "case_nums")}
    hist = dbmerge.history(shared)
    res = _run(shared, su["admin"], path)
    assert res.imported == 0 and res.skipped == 1 and res.backup is None and not res.users_created
    assert counts == {t: shared.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in counts}
    assert dbmerge.history(shared) == hist


def test_missing_author_becomes_a_disabled_account_and_existing_ones_stay(dbs):
    shared, su, local, lu = dbs
    local.users.create("stari", "Stari Patolog", "pathologist", "lozinka-1234", title="dr", must_change=False)
    local.users.update(lu["pat"].id, full_name="Drugo Ime Na Računaru")
    _final(local, local.users.get("stari"), "70/26")
    _final(local, lu["pat"], "71/26")
    res = _run(shared, su["admin"], _close(local))
    assert res.users_created == ["stari"]
    st = shared.conn.execute("SELECT active, full_name, role FROM users WHERE username='stari'").fetchone()
    assert tuple(st) == (0, "Stari Patolog", "pathologist")
    assert shared.users.get("pat").full_name == "Petar Petrović"   # never overwritten
    assert shared.conn.execute("SELECT created_by FROM cases WHERE case_number='70/26'").fetchone()[0] == "stari"


def test_only_an_administrator_imports(dbs):
    shared, su, local, lu = dbs
    _final(local, lu["pat"], "80/26")
    with pytest.raises(dbmerge.MergeError, match="Administrator"):
        _run(shared, su["pat"], _close(local))
    assert not shared.conn.execute("SELECT 1 FROM cases WHERE case_number='80/26'").fetchone()


def test_a_failing_case_leaves_no_half_rows(dbs, monkeypatch):
    shared, su, local, lu = dbs
    _final(local, lu["pat"], "90/26")
    c = _final(local, lu["pat"], "91/26")
    S.order(local, lu["pat"], service=S.LEVELS, case=c, block="A1", levels=2)
    path = _close(local)
    real = dbmerge._index

    def boom(db, case_id, row):
        if row["case_number"] == "91/26":
            raise RuntimeError("prekid")
        return real(db, case_id, row)
    monkeypatch.setattr(dbmerge, "_index", boom)
    res = _run(shared, su["admin"], path)          # C26: the bad case is reported, the run does not stop
    assert res.imported == 1 and [r.number for r in res.failed] == ["91/26"]
    assert "prekid" in res.failed[0].reason and "91/26" in dbmerge.conflicts_text(res)
    assert shared.conn.execute("SELECT COUNT(*) FROM cases WHERE case_number='90/26'").fetchone()[0] == 1
    assert not shared.conn.execute("SELECT 1 FROM cases WHERE case_number='91/26'").fetchone()
    assert not shared.conn.execute("SELECT 1 FROM lab_orders WHERE case_number='91/26'").fetchone()
    monkeypatch.setattr(dbmerge, "_index", real)
    res = _run(shared, su["admin"], path)                             # the rest comes on the next run
    assert res.imported == 1 and res.skipped == 1


def test_ex_tempore_link_and_case_pairs_follow_the_new_ids(dbs):
    shared, su, local, lu = dbs
    _final(shared, su["pat"], "1/26", "da pomeri id")                # ids differ between the two databases
    et = _final(local, lu["pat"], "100/26")
    reg = _final(local, lu["pat"], "101/26")
    local.conn.execute("UPDATE cases SET et_case=? WHERE id=?", (et["case_id"], reg["case_id"]))
    local.conn.execute("INSERT INTO cyto_histo (histo_case, cyto_case, category, at) VALUES (?,?,?,?)",
                       (reg["case_id"], et["case_id"], "saglasno", "2026-12-06T10:00:00"))
    local.conn.commit()
    _run(shared, su["admin"], _close(local))
    ids = {r[0]: r[1] for r in shared.conn.execute("SELECT case_number, id FROM cases")}
    assert shared.conn.execute("SELECT et_case FROM cases WHERE id=?", (ids["101/26"],)).fetchone()[0] == ids["100/26"]
    assert [tuple(r) for r in shared.conn.execute("SELECT histo_case, cyto_case FROM cyto_histo")] == \
        [(ids["101/26"], ids["100/26"])]


# ================================================================ the source file
def test_encrypted_source_needs_its_key_and_stays_untouched(dbs, protocols, tmp_path):
    shared, su, local, lu = dbs
    _final(local, lu["pat"], "110/26")
    plain = _close(local)
    key = storage.new_key()
    enc_path = tmp_path / "pc2" / "sinoptik.db"
    enc_path.parent.mkdir()
    src = storage.connect(plain, None)
    storage.copy_database(src, enc_path, key)
    src.close()
    assert dbmerge.needs_key(enc_path)
    with pytest.raises(storage.StorageError, match="kod za oporavak"):
        dbmerge.Source(enc_path, None, protocols, target=shared)
    with pytest.raises(storage.StorageError):
        dbmerge.Source(enc_path, storage.new_key(), protocols, target=shared)
    sha = _sha(enc_path)
    res = _run(shared, su["admin"], enc_path, key)
    assert res.imported == 1 and _sha(enc_path) == sha
    assert not list(enc_path.parent.glob("*-journal")) and sorted(p.name for p in enc_path.parent.iterdir()) == \
        ["sinoptik.db"]


def test_key_file_beside_the_old_database_is_tried(dbs, tmp_path):
    shared, *_ = dbs
    key = storage.new_key()
    storage.write_key(tmp_path / "staro" / storage.KEY_FILE, key)
    assert dbmerge.candidate_keys(shared, tmp_path / "staro" / "sinoptik.db") == [key]


def test_older_source_is_upgraded_in_a_copy_only(dbs, tmp_path):
    shared, su, local, lu = dbs
    _final(local, lu["pat"], "120/26")
    path = _close(local)
    c = sqlite3.connect(path)
    c.execute("PRAGMA user_version = 21")
    c.commit()
    c.close()
    sha = _sha(path)
    res = _run(shared, su["admin"], path)
    assert res.imported == 1 and _sha(path) == sha
    assert sqlite3.connect(path).execute("PRAGMA user_version").fetchone()[0] == 21


def test_newer_source_and_the_shared_database_itself_are_refused(dbs, protocols, tmp_path):
    shared, _su, local, _lu = dbs
    path = _close(local)
    with pytest.raises(dbmerge.MergeError, match="baza odeljenja"):
        dbmerge.Source(shared.path, None, protocols, target=shared)
    c = sqlite3.connect(path)
    c.execute("PRAGMA user_version = 999")
    c.commit()
    c.close()
    with pytest.raises(dbmerge.MergeError, match="novija"):
        dbmerge.Source(path, None, protocols, target=shared)
    junk = tmp_path / "nije.db"
    sqlite3.connect(junk).execute("CREATE TABLE x (a)").connection.commit()
    with pytest.raises(dbmerge.MergeError, match="nije baza BRPIS"):
        dbmerge.Source(junk, None, protocols, target=shared)


def test_backup_goes_to_the_backup_folder_when_it_is_set(dbs, tmp_path):
    from sinoptik.backup import BackupManager
    shared, su, local, lu = dbs
    _final(shared, su["pat"], "1/26")
    _final(local, lu["pat"], "130/26")
    bm = BackupManager(shared, active=True)
    bm.set_folder(tmp_path / "kopije")
    res = _run(shared, su["admin"], _close(local), backups=bm)
    assert res.backup.parent == tmp_path / "kopije" and res.backup.suffix == ".zip"
    assert "_pre-import" in res.backup.name
    assert shared.conn.execute("SELECT ok FROM backups WHERE kind='pre-import'").fetchone()[0] == 1


# ================================================================ the window
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_import_window_dry_run_then_import(qapp, dbs, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox, QPushButton, QWidget

    from sinoptik.ui import server_setup
    shared, su, local, lu = dbs
    _final(shared, su["pat"], "11/26", "server")
    _final(local, lu["pat"], "11/26", "računar")
    _final(local, lu["pat"], "150/26")
    path = _close(local)
    monkeypatch.setattr(server_setup.serverdb, "task_present", lambda: None)
    host = QWidget()
    host.db, host.user, host.backups, host.config = shared, su["admin"], None, storage.Config(shared.path)
    d = server_setup.ServerSetupDialog(host)
    assert "Uvezi lokalnu bazu…" in {b.text() for b in d.findChildren(QPushButton)}
    d.timer.stop()
    d.close()
    src = server_setup._open_source(host, shared, path)
    try:
        w = server_setup.ImportDialog(host, shared, su["admin"], src)
        assert w.b_import.text() == "Uvezi 1 novih slučajeva" and w.b_import.isEnabled()
        assert w.b_conflicts.isEnabled() and "11/26" in w.text.toPlainText()
        assert not shared.conn.execute("SELECT 1 FROM cases WHERE case_number='150/26'").fetchone()
        out = tmp_path / "sukobi.txt"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
        assert server_setup.save_conflicts(w, w.plan) == out and "11/26" in out.read_text(encoding="utf-8")
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
        shown = []
        monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
        from sinoptik.ui import auth_dialogs
        asked = []                                     # SD2: the Administrator's password first, as restore asks
        monkeypatch.setattr(auth_dialogs, "confirm_admin", lambda parent, users, user, purpose: asked.append(
            (user.username, purpose)) or False)
        w._import()                                    # the password was not given: nothing is written
        assert asked == [("admin", "Uvoz 1 slučajeva iz lokalne baze u bazu odeljenja.")] and w.result is None
        assert not shared.conn.execute("SELECT 1 FROM cases WHERE case_number='150/26'").fetchone()
        monkeypatch.setattr(auth_dialogs, "confirm_admin", lambda *a, **k: True)
        w._import()
        assert w.result.imported == 1 and "Uvezeno slučajeva: 1" in shown[0]
        assert shared.conn.execute("SELECT 1 FROM cases WHERE case_number='150/26'").fetchone()
        assert not w.b_import.isEnabled() and w.b_import.text() == "Uvezi 0 novih slučajeva"
        w.close()
    finally:
        src.close()


def test_import_window_asks_the_code_for_an_encrypted_source(qapp, dbs, tmp_path, monkeypatch):
    from sinoptik.ui import server_setup, storage_dialogs
    shared, su, local, lu = dbs
    _final(local, lu["pat"], "160/26")
    plain = _close(local)
    key = storage.new_key()
    enc = tmp_path / "enc" / "sinoptik.db"
    enc.parent.mkdir()
    c = storage.connect(plain, None)
    storage.copy_database(c, enc, key)
    c.close()
    asked = []

    class FakeKey:
        def __init__(self, path, parent, message):
            asked.append(message)
            self.key = storage.new_key() if len(asked) == 1 else key

        def exec(self):
            return True
    monkeypatch.setattr(storage_dialogs, "KeyEntryDialog", FakeKey)
    src = server_setup._open_source(None, shared, enc)
    try:
        assert src is not None and len(asked) == 2 and "Ključ ne odgovara" in asked[1]
        assert [c.number for c in dbmerge.make_plan(shared, src).new] == ["160/26"]
    finally:
        src.close()
    pat_result = server_setup.import_local(None, shared, su["pat"])
    assert pat_result is None                                       # only the Administrator
