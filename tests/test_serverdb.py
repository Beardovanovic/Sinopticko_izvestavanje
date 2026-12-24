"""Server step (coordinator design, 5 Dec 2026): moving/encrypting the database keeps the dictation audio readable
and carries the folders beside it (G1), no plain weekly export of an encrypted database (G2), pre-upgrade copies
pruned (G3), the old copy deleted after 14 days (G4), a second backup folder (G5), restore with the recovery code on
a fresh PC (G6) and the „Podešavanje servera…” checklist (G8)."""
import json
import os
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import dictation_learn as L  # noqa: E402
from sinoptik import serverdb, storage  # noqa: E402
from sinoptik.backup import BackupError, BackupManager, read_report_export  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PID = "PID-SERVER-55821"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "local_dir", lambda: tmp_path / "lokalno")
    monkeypatch.setattr(storage, "machine_dir", lambda: tmp_path / "programdata")


def _admin(db):
    return db.users.create("admin", "Admin", "admin", "lozinka-1234", must_change=False)


def _case(db, protocols, user, number="1/26"):
    p = protocols["anus"]
    a = {"lymphovascular_invasion": "present"}
    cid = db.save(None, {"case_number": number, "patient_id": PID}, p, a, p.render_text(a, {}), user=user)
    db.save(cid, {"case_number": number, "patient_id": PID}, p, a, p.render_text(a, {}), status="final", user=user)
    return cid


def _audio(seconds=2.0):
    t = np.linspace(0, seconds, int(seconds * L.SAMPLE_RATE), dtype="float32")
    return (0.2 * np.sin(2 * np.pi * 220 * t)).astype("float32")


def _clip(db, user="admin"):
    return L.save_clip(db, user, "gross_description", _audio(), "tekst", "tekst", [[0.0, 2.0, "tekst"]], "m", None)


def _local_db(tmp_path, protocols, with_clip=True):
    db = CaseDB(tmp_path / "pc" / "sinoptik.db", protocols)
    u = _admin(db)
    _case(db, protocols, u)
    clip_id = _clip(db) if with_clip else None
    return db, u, clip_id


# ================================================================ G1
def test_encrypting_in_place_re_encrypts_the_audio_under_the_new_key(tmp_path, protocols):
    db, u, clip_id = _local_db(tmp_path, protocols)
    old_key = L.audio_key(db)
    token = L.clip(db.conn, clip_id).token
    f = L.clip_path(L.audio_dir(db), token)
    key = storage.new_key()
    res = serverdb.relocate(db, db.path, key)
    assert res.cases == 1 and res.clips == 1 and res.old_copy is not None and res.old_copy.is_file()
    assert res.until.date() == (datetime.now() + timedelta(days=14)).date() and res.folders == []
    assert not storage.is_plain_sqlite(db.path) and PID.encode() not in db.path.read_bytes()
    assert not list(f.parent.glob("*.novo"))
    # the file on the disk is under the new key only (the old one would not open it)
    L.decrypt(L.key_for(key), f.read_bytes(), token)
    with pytest.raises(Exception):
        L.decrypt(old_key, f.read_bytes(), token)
    enc = CaseDB(db.path, protocols, key=key)
    assert L.audio_keys(enc)[0] == L.key_for(key) and old_key in L.audio_keys(enc)      # old key: read only
    assert len(L.load_audio(enc, L.clip(enc.conn, clip_id))) > 0
    info = serverdb.moved_info(enc.conn)
    assert info["db"] == str(res.old_copy) and info["host"] == storage.hostname()


def test_a_clip_that_does_not_open_leaves_the_database_as_it_was(tmp_path, protocols):
    db, u, clip_id = _local_db(tmp_path, protocols)
    token = L.clip(db.conn, clip_id).token
    f = L.clip_path(L.audio_dir(db), token)
    f.write_bytes(L.encrypt(storage.new_key(), b"tudji kljuc", token))          # damaged / foreign clip
    path = db.path
    with pytest.raises(serverdb.ServerError, match="nije menjana"):
        serverdb.relocate(db, path, storage.new_key())
    assert storage.is_plain_sqlite(path) and not list(path.parent.glob("*_premestena_*"))
    assert not list(path.parent.glob("*_sifrovana*")) and not list(f.parent.glob("*.novo"))
    again = CaseDB(path, protocols)
    assert again.count() == 1


def test_move_to_the_share_carries_audio_and_models_and_leaves_the_originals(tmp_path, protocols):
    db, u, clip_id = _local_db(tmp_path, protocols)
    pc = db.path.parent
    (pc / "modeli" / "organi").mkdir(parents=True)
    (pc / "modeli" / "organi" / "organi.json").write_text('{"x": 1}', encoding="utf-8")
    (pc / "diktat_modeli" / "pat" / "v0001").mkdir(parents=True)
    (pc / "diktat_modeli" / "pat" / "v0001" / "model.bin").write_bytes(os.urandom(5000))
    (pc / "indeksi").mkdir()
    (pc / "indeksi" / "fotografije.db").write_bytes(b"x")
    token = L.clip(db.conn, clip_id).token
    share = tmp_path / "share" / "sinoptik.db"
    key = storage.new_key()
    res = serverdb.relocate(db, share, key)
    assert res.clips == 1
    assert (share.parent / "modeli" / "organi" / "organi.json").read_text(encoding="utf-8") == '{"x": 1}'
    assert (share.parent / "diktat_modeli" / "pat" / "v0001" / "model.bin").read_bytes() == \
        (pc / "diktat_modeli" / "pat" / "v0001" / "model.bin").read_bytes()
    assert not (share.parent / "indeksi").exists()                      # rebuilt, not carried
    assert (pc / "modeli" / "organi" / "organi.json").is_file()          # originals stay until the 14-day cleanup
    assert L.clip_path(pc / "diktati", token).is_file()
    new = L.clip_path(share.parent / "diktati", token)
    L.decrypt(L.key_for(key), new.read_bytes(), token)
    enc = CaseDB(share, protocols, key=key)
    assert len(L.load_audio(enc, L.clip(enc.conn, clip_id))) > 0
    assert set(serverdb.moved_info(enc.conn)["folders"]) == {str(pc / "modeli" / "organi"),
                                                            str(pc / "diktat_modeli"), str(pc / "diktati")}


def test_an_explicitly_set_audio_folder_stays_where_it_is(tmp_path, protocols):
    db = CaseDB(tmp_path / "pc" / "sinoptik.db", protocols)
    _admin(db)
    L.set_folders(db, str(tmp_path / "zvuk"), None)
    clip_id = _clip(db)
    token = L.clip(db.conn, clip_id).token
    key = storage.new_key()
    serverdb.relocate(db, tmp_path / "share" / "sinoptik.db", key)
    assert not (tmp_path / "share" / "diktati").exists()
    L.decrypt(L.key_for(key), L.clip_path(tmp_path / "zvuk", token).read_bytes(), token)


def test_a_clip_waiting_on_another_pc_opens_and_is_uploaded_under_the_new_key(tmp_path, protocols, monkeypatch):
    db, u, _ = _local_db(tmp_path, protocols, with_clip=False)
    monkeypatch.setattr(L, "audio_dir", lambda _db: tmp_path / "nedostupno" / "x")       # the share is down
    (tmp_path / "nedostupno").write_text("datoteka, ne folder", encoding="utf-8")
    clip_id = _clip(db)
    assert L.clip(db.conn, clip_id).audio == "local"
    monkeypatch.undo()
    monkeypatch.setattr(L, "local_dir", lambda: tmp_path / "lokalno")
    monkeypatch.setattr(storage, "machine_dir", lambda: tmp_path / "programdata")
    key = storage.new_key()
    serverdb.relocate(db, db.path, key)
    enc = CaseDB(db.path, protocols, key=key)
    c = L.clip(enc.conn, clip_id)
    assert len(L.load_audio(enc, c)) > 0                               # still under the old key, read only
    assert L.flush_local(enc) == 1
    L.decrypt(L.key_for(key), L.clip_path(L.audio_dir(enc), c.token).read_bytes(), c.token)


def test_moving_an_encrypted_database_to_a_plain_one_keeps_the_audio(tmp_path, protocols):
    key = storage.new_key()
    db = CaseDB(tmp_path / "pc" / "sinoptik.db", protocols)
    _admin(db)
    first = serverdb.relocate(db, db.path, key)
    enc = CaseDB(db.path, protocols, key=key)
    clip_id = _clip(enc)
    second = serverdb.relocate(enc, tmp_path / "plain" / "sinoptik.db", None)
    plain = CaseDB(tmp_path / "plain" / "sinoptik.db", protocols)
    assert len(L.load_audio(plain, L.clip(plain.conn, clip_id))) > 0
    # two moves from the same folder (often in the same minute): each leaves its own copy, none replaced
    assert first.old_copy and second.old_copy and first.old_copy != second.old_copy
    assert storage.is_plain_sqlite(first.old_copy) and not storage.is_plain_sqlite(second.old_copy)


def test_the_name_for_a_moved_original_never_takes_an_existing_file(tmp_path):
    old = tmp_path / "sinoptik.db"
    taken = storage.moved_name(old)
    taken.write_bytes(b"1")
    nxt = storage.moved_name(old)
    assert nxt != taken and nxt.name.startswith(taken.stem) and nxt.name.endswith("_2.db")


def test_move_refuses_an_existing_target_before_copying_anything(tmp_path, protocols):
    db, u, _ = _local_db(tmp_path, protocols)
    (db.path.parent / "modeli" / "organi").mkdir(parents=True)
    (db.path.parent / "modeli" / "organi" / "a.json").write_text("1", encoding="utf-8")
    share = tmp_path / "share" / "sinoptik.db"
    share.parent.mkdir()
    share.write_bytes(b"postoji")
    with pytest.raises(storage.StorageError, match="već postoji"):
        serverdb.relocate(db, share, None)
    assert not (share.parent / "modeli").exists() and db.count() == 1


# ================================================================ G3, G4
def test_pre_upgrade_copies_keep_the_newest_three_and_none_younger_than_14_days(tmp_path):
    db = tmp_path / "sinoptik.db"
    today = datetime(2026, 12, 20, 12, 0)
    days = [1, 3, 5, 8, 30, 40]                             # the 4th is beyond the newest 3 but young
    for i, d in enumerate(days):
        (tmp_path / f"sinoptik_pre-v{20 + i}_{today - timedelta(days=d):%Y-%m-%d_%H%M%S}.db").write_bytes(b"x")
    (tmp_path / "sinoptik_premestena_2026-01-01_0101.db").write_bytes(b"x")       # not a pre-upgrade copy
    gone = serverdb.prune_pre_upgrade(db, today)
    assert sorted(p.name[:14] for p in gone) == ["sinoptik_pre-v", "sinoptik_pre-v"]
    left = sorted(p.name for p in tmp_path.glob("sinoptik_pre-v*"))
    assert len(left) == 4 and all(f"_pre-v{20 + i}_" in " ".join(left) for i in range(4))
    # with only old copies: still the newest 3 stay
    for p in tmp_path.glob("sinoptik_pre-v*"):
        p.unlink()
    for i in range(5):
        (tmp_path / f"sinoptik_pre-v{i}_{today - timedelta(days=100 + i):%Y-%m-%d_%H%M%S}.db").write_bytes(b"x")
    serverdb.prune_pre_upgrade(db, today)
    assert len(list(tmp_path.glob("sinoptik_pre-v*"))) == 3


def test_upgrade_prunes_old_pre_upgrade_copies(tmp_path, protocols):
    db = CaseDB(tmp_path / "s" / "sinoptik.db", protocols)
    _case(db, protocols, _admin(db))
    old = datetime.now() - timedelta(days=60)
    for i in range(4):
        (tmp_path / "s" / f"sinoptik_pre-v{10 + i}_{old - timedelta(days=i):%Y-%m-%d_%H%M%S}.db").write_bytes(b"x")
    db.conn.execute("PRAGMA user_version = 21")
    db.conn.commit()
    db.conn.close()
    CaseDB(tmp_path / "s" / "sinoptik.db", protocols)
    assert len(list((tmp_path / "s").glob("sinoptik_pre-v*"))) == 3                 # new copy + newest 2 old


def test_old_copy_and_carried_folders_go_after_14_days_at_an_admins_start(tmp_path, protocols):
    db, u, _ = _local_db(tmp_path, protocols)
    pc = db.path.parent
    (pc / "modeli" / "organi").mkdir(parents=True)
    (pc / "modeli" / "organi" / "a.json").write_text("1", encoding="utf-8")
    share = tmp_path / "share" / "sinoptik.db"
    key = storage.new_key()
    res = serverdb.relocate(db, share, key)
    enc = CaseDB(share, protocols, key=key)
    admin = u
    pat = enc.users.create("pat", "Pat", "pathologist", "lozinka-1234", must_change=False)
    lines = []
    assert serverdb.cleanup_moved(enc, admin, log=lines.append) == []                   # not yet
    later = res.until + timedelta(minutes=1)
    assert serverdb.cleanup_moved(enc, pat, today=later) == []                          # not an Administrator
    info = serverdb.moved_info(enc.conn)
    enc.set_setting(serverdb.MOVED_KEY, json.dumps(dict(info, host="DRUGI-PC")))
    assert serverdb.cleanup_moved(enc, admin, today=later) == []                        # another PC's files
    enc.set_setting(serverdb.MOVED_KEY, json.dumps(info))
    done = serverdb.cleanup_moved(enc, admin, today=later, log=lines.append)
    assert str(res.old_copy) in done and not res.old_copy.exists() and not (pc / "modeli" / "organi").exists()
    assert not (pc / "diktati").exists() and len(lines) == len(done) and serverdb.moved_info(enc.conn) is None
    assert (share.parent / "modeli" / "organi" / "a.json").is_file() and enc.count() == 1


# ================================================================ G2
def test_encrypted_database_writes_the_weekly_export_only_inside_the_backup(tmp_path, protocols):
    key = storage.new_key()
    db, u, _ = _local_db(tmp_path / "x", protocols, with_clip=False)
    serverdb.relocate(db, db.path, key)
    enc = CaseDB(db.path, protocols, key=key)
    bm = BackupManager(enc, tmp_path / "bak")
    rec = bm.run("manual")
    assert bm.export_reports() is None and bm.export_reports(force=True) is None
    assert not (tmp_path / "bak" / "izvestaji").exists()
    z = zipfile.ZipFile(rec["file"])
    assert set(z.namelist()) == {"sinoptik.db", "izvestaji.sifrovano"}
    assert PID.encode() not in z.read("izvestaji.sifrovano")
    inner = zipfile.ZipFile(__import__("io").BytesIO(read_report_export(rec["file"], key)))
    data = json.loads(inner.read(next(n for n in inner.namelist() if n.endswith(".json"))))
    assert data[0]["patient_id"] == PID and any(n.endswith(".txt") for n in inner.namelist())
    with pytest.raises(BackupError):
        read_report_export(rec["file"], storage.new_key())
    rec2 = bm.run("manual")                                  # once a week only
    assert zipfile.ZipFile(rec2["file"]).namelist() == ["sinoptik.db"]
    out = bm.export_reports_plain(tmp_path / "rucno")        # the Administrator's own action
    assert PID in (out / "svi_finalizovani.json").read_text(encoding="utf-8")


def test_plain_database_export_is_unchanged(tmp_path, protocols):
    db, u, _ = _local_db(tmp_path, protocols, with_clip=False)
    bm = BackupManager(db, tmp_path / "bak")
    rec = bm.run("manual")
    assert zipfile.ZipFile(rec["file"]).namelist() == ["sinoptik.db"]
    out = bm.export_reports()
    assert out is not None and PID in (out / "svi_finalizovani.json").read_text(encoding="utf-8")


# ================================================================ G5
def test_second_folder_gets_a_checked_copy_and_a_failure_never_stops_the_backup(tmp_path, protocols):
    db, u, _ = _local_db(tmp_path, protocols, with_clip=False)
    bm = BackupManager(db, tmp_path / "bak")
    bm.set_folder(tmp_path / "bak")
    with pytest.raises(BackupError):
        bm.set_mirror(tmp_path / "bak")
    with pytest.raises(BackupError):
        bm.set_mirror(db.path.parent)
    assert bm.mirror(Path("x.zip")) is None                 # no second folder: nothing
    bm.set_mirror(tmp_path / "drugi")
    rec = bm.run("manual")
    copy = tmp_path / "drugi" / Path(rec["file"]).name
    assert copy.read_bytes() == Path(rec["file"]).read_bytes() and bm.mirror_problem() is None
    assert not list((tmp_path / "drugi").glob("*.kopira"))
    (tmp_path / "pokvaren").write_text("datoteka, ne folder", encoding="utf-8")
    bm.set_mirror(tmp_path / "pokvaren")
    rec = bm.run("manual")                                   # the backup itself is fine
    assert Path(rec["file"]).is_file() and rec["ok"] == 1
    problem = bm.mirror_problem()
    assert problem and "|" in problem
    bm.set_mirror(None)
    assert bm.mirror_problem() is None and bm.mirror_folder is None


# ================================================================ G6
def test_restore_on_a_fresh_pc_needs_the_recovery_code_and_keeps_an_existing_file(tmp_path, protocols):
    key = storage.new_key()
    db, u, _ = _local_db(tmp_path / "x", protocols, with_clip=False)
    serverdb.relocate(db, db.path, key)
    enc = CaseDB(db.path, protocols, key=key)
    rec = BackupManager(enc, tmp_path / "bak").run("manual")
    with pytest.raises(storage.StorageError, match="kod za oporavak"):
        serverdb.open_backup(rec["file"], None)
    with pytest.raises(storage.StorageError, match="ne odgovara"):
        serverdb.open_backup(rec["file"], storage.new_key())
    info, raw, tmp = serverdb.open_backup(rec["file"], storage.parse_recovery_code(storage.recovery_code(key)))
    assert info.encrypted and info.cases == 1
    tmp.cleanup()
    with pytest.raises(BackupError):
        serverdb.open_backup(tmp_path / "x" / "pc" / "sinoptik.db", key)              # not a zip
    target = tmp_path / "novi" / "sinoptik.db"
    target.parent.mkdir()
    target.write_bytes(b"stara datoteka")
    n, kept = serverdb.restore_fresh(rec["file"], key, target)
    assert n == 1 and kept.read_bytes() == b"stara datoteka" and "_pre-restore_" in kept.name
    assert CaseDB(target, protocols, key=key).search(PID)


def test_restore_into_the_open_database_copies_it_first_even_without_a_backup_folder(tmp_path, protocols):
    key = storage.new_key()
    db, u, _ = _local_db(tmp_path, protocols, with_clip=False)
    serverdb.relocate(db, db.path, key)
    enc = CaseDB(db.path, protocols, key=key)
    rec = BackupManager(enc, tmp_path / "bak").run("manual")
    bm = BackupManager(enc)                                   # no backup folder set
    with pytest.raises(BackupError, match="drugim ključem"):
        bm.restore(rec["file"], storage.new_key())
    enc.delete(enc.search(PID)[0]["id"], u)
    assert bm.restore(rec["file"], key) == 1 and enc.search(PID)
    assert list(enc.path.parent.glob("sinoptik_pre-restore_*.db"))
    plain = CaseDB(tmp_path / "plain" / "sinoptik.db", protocols)        # an encrypted copy, no code typed
    with pytest.raises(BackupError, match="kod za oporavak"):
        BackupManager(plain).restore(rec["file"])
    assert BackupManager(plain).restore(rec["file"], key) == 1 and plain.search(PID)   # with the code: converted


# ================================================================ G8
def test_checklist_follows_the_setup(tmp_path, protocols):
    db, u, _ = _local_db(tmp_path, protocols, with_clip=False)
    cfg = storage.Config(db.path)
    steps = {s.key: s for s in serverdb.checklist(db, cfg, BackupManager(db), task=False, report=None)}
    assert [*steps] == ["place", "encrypt", "code", "backup", "task", "mirror", "check", "upgrade"]
    assert steps["encrypt"].level == serverdb.TODO and steps["code"].level == serverdb.INFO
    assert steps["check"].level == serverdb.TODO and steps["upgrade"].level == serverdb.OK
    key = storage.new_key()
    share = tmp_path / "share" / "sinoptik.db"
    serverdb.relocate(db, share, key)
    enc = CaseDB(share, protocols, key=key)
    bm = BackupManager(enc, tmp_path / "bak")
    bm.set_folder(tmp_path / "bak")
    bm.set_mirror(tmp_path / "drugi")
    bm.run("manual")
    serverdb.confirm_code_kept(enc, u)
    cfg = storage.Config(share, encrypted=True, server=True, source=tmp_path / "sinoptik.ini")
    steps = {s.key: s for s in serverdb.checklist(enc, cfg, bm, task=True, report=("ok", "provera_PC.txt"))}
    assert all(s.level == serverdb.OK for s in steps.values()), steps
    workstation = storage.Config(Path("//SERVER/Sinoptik/sinoptik.db"), encrypted=True, server=False)
    steps = {s.key: s for s in serverdb.checklist(enc, workstation, bm, report=("upozorenje", "p.txt"))}
    assert steps["task"].level == serverdb.INFO and steps["check"].level == serverdb.WARN
    serverdb.storage.machine_dir().mkdir(parents=True, exist_ok=True)
    (serverdb.storage.machine_dir() / f"provera_{storage.hostname()}_2026-12-05_220000.txt").write_text(
        "BRPIS\n\nREZULTAT: sve provere su prošle.\n", encoding="utf-8")
    assert serverdb.last_check_report()[0] == "ok"


def test_server_setup_window_and_admin_start(qapp, tmp_path, protocols, monkeypatch):
    from PySide6.QtWidgets import QMessageBox, QPushButton
    from sinoptik.ui import server_setup
    db, u, _ = _local_db(tmp_path, protocols, with_clip=False)
    bm = BackupManager(db, tmp_path / "bak", active=True)
    monkeypatch.setattr(serverdb, "task_present", lambda: None)
    from PySide6.QtWidgets import QWidget
    host = QWidget()
    host.db, host.user, host.backups, host.config = db, u, bm, storage.Config(db.path)
    d = server_setup.ServerSetupDialog(host)
    assert set(d.rows) == {"place", "encrypt", "code", "backup", "task", "mirror", "check", "upgrade"}
    assert d.rows["encrypt"][0].text() == "✖"
    labels = {b.text() for b in d.findChildren(QPushButton)}
    assert {"Baza podataka…", "Odštampaj kod…", "Rezervne kopije…", "Vrati iz rezervne kopije…"} <= labels
    d.timer.stop()
    d.close()
    # the Administrator's start: a failed second folder is shown once, the work goes on
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: shown.append(a[2]) or QMessageBox.Ok)
    bm.set_mirror(tmp_path / "drugi")
    db.set_setting("backup_mirror_error", "2026-12-05T02:00:00|disk pun")
    assert server_setup.on_admin_start(db, u, bm) == [] and "disk pun" in shown[0]
    pat = db.users.create("pat", "Pat", "pathologist", "lozinka-1234", must_change=False)
    shown.clear()
    server_setup.on_admin_start(db, pat, bm)
    assert shown == []


def test_first_run_offers_restore_from_a_backup(qapp, tmp_path, protocols, monkeypatch):
    from sinoptik.ui import server_setup
    from sinoptik.ui.storage_dialogs import FirstRunDialog
    d = FirstRunDialog(tmp_path / "data")
    assert "rezervne kopije" in d.restore.text()
    cfg = storage.Config(tmp_path / "data" / "sinoptik.db", encrypted=True)
    monkeypatch.setattr(server_setup, "restore_on_fresh_pc", lambda parent, ddir: (cfg, b"k" * 32))
    d.restore.setChecked(True)
    d._ok()
    assert d.result() and d.config is cfg and d.key == b"k" * 32


def test_restore_on_fresh_pc_flow(qapp, tmp_path, protocols, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from sinoptik.ui import server_setup, storage_dialogs
    key = storage.new_key()
    db, u, _ = _local_db(tmp_path / "x", protocols, with_clip=False)
    serverdb.relocate(db, db.path, key)
    enc = CaseDB(db.path, protocols, key=key)
    enc.set_setting("backup_dir", str(tmp_path / "stari_server" / "kopije"))     # R5: the old server's folders
    enc.set_setting("backup_mirror_dir", str(tmp_path / "bak"))
    rec = BackupManager(enc, tmp_path / "bak").run("manual")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (rec["file"], ""))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.Ok)
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]) or QMessageBox.Ok)
    chosen = tmp_path / "nove_kopije"
    chosen.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(chosen))

    class Entry:
        def __init__(self, *a, **k):
            self.key = key

        def exec(self):
            return True
    monkeypatch.setattr(storage_dialogs, "KeyEntryDialog", Entry)
    saved = []
    monkeypatch.setattr(storage, "save_config", lambda cfg, target=None: saved.append(cfg))
    monkeypatch.setattr(storage, "write_key", lambda path, k: saved.append(k))
    cfg, got = server_setup.restore_on_fresh_pc(None, tmp_path / "data")
    assert got == key and cfg.encrypted and cfg.server and cfg.db_path == tmp_path / "data" / "sinoptik.db"
    restored = CaseDB(cfg.db_path, protocols, key=key)
    assert key in saved and restored.count() == 1
    # R5: the old server's folder was confirmed but is not reachable here → said, and the folder chosen instead;
    # the reachable second folder stays. R7: the restored database carries no backup lock.
    assert any("nisu dostupni" in w and "stari_server" in w for w in warned)
    assert restored.setting("backup_dir") == str(chosen) and restored.setting("backup_mirror_dir") == str(tmp_path / "bak")
    assert restored.setting("backup_lock") is None


def test_main_window_has_the_server_setup_entry():
    src = (ROOT / "sinoptik" / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "Podešavanje servera…" in src and "server_ui.show_setup(self)" in src
