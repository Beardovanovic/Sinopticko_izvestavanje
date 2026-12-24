"""R10 (backup restore drill, 23 Dec 2026; CI thread, v0.159.1): every version proves on Linux and on Windows, before
its zip is made, that a backup restores.

The drill is tools/ci/proba_vracanja.py, the same script the department runs on a spare PC (restore drill of
23 Dec 2026, pred-pilot/restore-proba), run here as its own process on a "clean machine" (its own empty
PROGRAMDATA, APPDATA, LOCALAPPDATA: no key, no sinoptik.ini, no settings), with the recovery code typed into it
as a person would. It restores through the program's own first-start path (serverdb.open_backup + restore_fresh)
and checks integrity, the HMAC of every page, that the program opens it, the signed reports, the audit trail and
the weekly export inside the zip.

- a backup made by the real nightly run (main.py --backup) of an encrypted server database with MADE-UP cases
  (signed, drafts, addenda, an amended report, lab orders, a bug report with a screenshot; half of them written
  before the database was encrypted) restores, and the restored database is the original row for row;
- a valid code of another key is told as a wrong code, a damaged database inside an intact zip as a damaged copy
  (R2), a mistyped code is refused three times;
- a frozen backup made by v0.42.1 (schema 9, kept in tests/data/proba_vracanja/) still restores and is upgraded,
  so a future SQLCipher or package upgrade that cannot open old backups fails here, not in a hospital.
All data is made up: case numbers 10000/26…, patient IDs PROBA-…, no names.
"""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import storage  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DRILL = ROOT / "tools" / "ci" / "proba_vracanja.py"
OLD = Path(__file__).resolve().parent / "data" / "proba_vracanja"
CASES = 24
# the three tables that differ by design: the row of this backup is written after the copy (backups and its
# sqlite_sequence), and settings (backup lock and folders cleared in the restored copy, R5/R7; last export time)
DIFFER_BY_DESIGN = {"backups", "settings", "sqlite_sequence"}
DRILL_TIMEOUT_S = 300


def _machine(root: Path) -> dict:
    """Environment of a computer of its own: its own ProgramData, AppData, LocalAppData, home and temp."""
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ("APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "SINOPTIK_DB", "SINOPTIK_INI")}
    for name in ("programdata", "appdata", "localappdata", "home", "temp"):
        (root / name).mkdir(parents=True, exist_ok=True)
    env.update(PROGRAMDATA=str(root / "programdata"), APPDATA=str(root / "appdata"),
               LOCALAPPDATA=str(root / "localappdata"), HOME=str(root / "home"), USERPROFILE=str(root / "home"),
               TEMP=str(root / "temp"), TMP=str(root / "temp"), TMPDIR=str(root / "temp"),
               QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    env.pop("PYTHONPATH", None)
    return env


def _drill(zip_path: Path, code: str, root: Path, *extra, tries: int = 1) -> subprocess.CompletedProcess:
    """The drill on a clean machine under `root`; `code` is typed `tries` times (the drill asks up to three)."""
    return subprocess.run([sys.executable, str(DRILL), str(zip_path), "--folder", str(root / "proba"),
                           "--program", str(ROOT), *map(str, extra)],
                          input=(code + "\n") * tries, env=_machine(root / "racunar"), cwd=str(root),
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=DRILL_TIMEOUT_S)


def _open(path: Path, key: bytes | None):
    return storage.connect(path, key, readonly=True)


def _fingerprints(conn) -> dict:
    """{table: (rows, sha256 of every row in rowid order)} of every ordinary table."""
    out = {}
    for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND sql NOT LIKE "
                             "'CREATE VIRTUAL%' ORDER BY name").fetchall():
        h, n = hashlib.sha256(), 0
        try:
            rows = conn.execute(f'SELECT * FROM "{t}" ORDER BY rowid').fetchall()
        except Exception:                                    # noqa: BLE001 - WITHOUT ROWID
            rows = conn.execute(f'SELECT * FROM "{t}" ORDER BY 1').fetchall()
        for row in rows:
            h.update(repr(tuple(row)).encode())
            n += 1
        out[t] = (n, h.hexdigest())
    return out


def _signed(conn) -> dict:
    return {str(r[0]): hashlib.sha256((r[1] or "").encode()).hexdigest()
            for r in conn.execute("SELECT id, report_text FROM cases WHERE status='final' ORDER BY id")}


def _restored(base: Path) -> Path:
    found = sorted((base / "proba").glob("proba_*/baza/sinoptik.db"))
    assert len(found) == 1, found
    return found[0]


def _make_cases(db, protocols, users, start, count, phase):
    """Made-up cases: most signed, some with an addendum, one amended, some lab orders; the rest drafts."""
    from sinoptik import photo_store
    names = sorted(protocols)
    paths = [users.get(f"patolog{i}") for i in (1, 2)]
    for i in range(start, start + count):
        p = protocols[names[(i * 7) % len(names)]]
        u = paths[i % 2]
        number = f"{10000 + i}/26"
        meta = {"case_number": number, "patient_id": f"PROBA-{700000 + i}", "pathologist": u.display}
        text = p.render_text({}, {}) + f"\nKomentar ({phase}) slučaj {i}: izmišljen tekst za probu.\n"
        cid = db.save(None, meta, p, {}, text, user=u)
        if i % 4 != 3:                                       # three of four signed
            db.save(cid, meta, p, {}, text + "Zaključak: potpisano.\n", status="final", user=u,
                    expected_rev=db.rev(cid))
            if i % 5 == 0:
                db.add_addendum(cid, f"Dodatak uz slučaj {i}: dodatno bojenje urađeno.", u, signature=u.display)
            elif i % 11 == 1:                                # amended: version 1 archived, version 2 signed
                db.amend(cid, u, "Ispravka greške u kucanju")
                db.save(cid, meta, p, {}, text + "Zaključak: potpisano (izmenjeno).\n", status="final", user=u,
                        expected_rev=db.rev(cid))
        if i % 6 == 2:
            svc = db.lab.services("histo")[0]["id"]
            db.lab.create(case_number=number, service_id=svc, user=u, case_id=cid, patient_id=meta["patient_id"],
                          organ="proba", pathologist=u.display, block="A1")
        if i % 7 == 4:
            photo_store.start(db.conn, "MAKRO-PC", number, "teh1")


@pytest.fixture(scope="module")
def nightly(tmp_path_factory):
    """The server of a department: an encrypted database with made-up cases, its key on the server, server = da,
    a backup folder; then the real nightly run `main.py --backup` makes the backup zip."""
    from sinoptik import bugreport, serverdb
    from sinoptik.backup import BackupManager
    from sinoptik.db import CaseDB
    from sinoptik.engine import load_all
    base = tmp_path_factory.mktemp("server")
    env = _machine(base / "racunar")
    dbdir, bakdir = base / "baza", base / "kopije"
    protocols = load_all(ROOT / "protocols")
    with pytest.MonkeyPatch.context() as mp:
        for name in ("PROGRAMDATA", "APPDATA", "LOCALAPPDATA"):
            mp.setenv(name, env[name])
        db = CaseDB(dbdir / "sinoptik.db", protocols)
        users = db.users
        admin = users.create("admin", "Administrator Proba", "admin", "Lozinka-1234!", must_change=False)
        for i in (1, 2):
            users.create(f"patolog{i}", f"Patolog Proba {i}", "pathologist", "Lozinka-1234!", must_change=False)
        users.create("teh1", "Tehnicar Proba", "technician", "Lozinka-1234!", must_change=False, lab="histo")
        _make_cases(db, protocols, users, 0, CASES // 2, "pre šifrovanja")
        bugreport.add(db.conn, what="Proba: dugme ne reaguje", user=admin, shot=bytes(range(256)) * 40,
                      log="izmišljen log")
        key = storage.new_key()                              # encrypted in place, as „Podešavanje servera…” does
        serverdb.relocate(db, db.path, key)
        db.conn.close()
        cfg = storage.Config(dbdir / "sinoptik.db", encrypted=True, server=True)
        storage.write_key(storage.default_key_path(cfg), key)
        storage.save_config(cfg)
        db = CaseDB(cfg.db_path, protocols, key=key, create=False)
        _make_cases(db, protocols, db.users, CASES // 2, CASES - CASES // 2, "posle šifrovanja")
        BackupManager(db).set_folder(bakdir)
        cases = db.count()
        db.conn.close()
    run = subprocess.run([sys.executable, str(ROOT / "main.py"), "--backup"], env=env, cwd=str(base),
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=DRILL_TIMEOUT_S)
    zips = sorted(bakdir.rglob("*.zip"))
    assert run.returncode == 0 and len(zips) == 1, (run.returncode, zips, run.stdout, run.stderr)
    return {"base": base, "zip": zips[0], "db": cfg.db_path, "key": key, "code": storage.recovery_code(key),
            "cases": cases}


def test_the_nightly_backup_restores_on_a_clean_machine_row_for_row(nightly, tmp_path):
    r = _drill(nightly["zip"], nightly["code"], tmp_path, "--ocekivano", nightly["cases"], "--zadrzi")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "REZULTAT: PROŠLO" in r.stdout and "[ GREŠKA]" not in r.stdout, r.stdout
    assert "Nedeljni izvoz u kopiji" in r.stdout, r.stdout     # the weekly export inside the zip was compared too
    restored = _restored(tmp_path)
    o, n = _open(nightly["db"], nightly["key"]), _open(restored, nightly["key"])
    try:
        fo, fn = _fingerprints(o), _fingerprints(n)
        assert set(fo) == set(fn)
        differ = {t for t in fo if fo[t] != fn[t]}
        assert differ <= DIFFER_BY_DESIGN, sorted(differ)
        assert fo["cases"][0] == nightly["cases"] == CASES
        signed = _signed(o)
        assert signed and _signed(n) == signed
        assert n.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert storage.cipher_problems(n) == []
    finally:
        o.close()
        n.close()
    # the drill wrote nothing into the clean machine's own settings: no key, no sinoptik.ini there
    assert not list((tmp_path / "racunar" / "programdata").rglob("*")), "the drill wrote into ProgramData"
    shutil.rmtree(restored.parent, ignore_errors=True)       # it holds every case


def test_the_drill_deletes_the_restored_copy_by_default(nightly, tmp_path):
    r = _drill(nightly["zip"], nightly["code"], tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not list((tmp_path / "proba").rglob("sinoptik.db"))
    reports = list((tmp_path / "proba").rglob("izvestaj_probe.txt"))
    assert len(reports) == 1 and "PROŠLO" in reports[0].read_text(encoding="utf-8")


def test_a_code_of_another_key_is_told_as_a_wrong_code(nightly, tmp_path):
    r = _drill(nightly["zip"], storage.recovery_code(storage.new_key()), tmp_path)
    assert r.returncode == 1, r.stdout + r.stderr
    said = r.stdout.lower()
    assert "ne odgovara" in said and "oštećena" not in said, r.stdout


def test_a_damaged_database_in_an_intact_zip_is_told_as_damaged_not_as_a_wrong_code(nightly, tmp_path):
    """R2: the right code and a page of the database spoiled inside a zip whose CRC is right."""
    with zipfile.ZipFile(nightly["zip"]) as z:
        members = {i.filename: z.read(i.filename) for i in z.infolist()}
    raw = bytearray(members["sinoptik.db"])
    assert len(raw) > 30 * 4096
    for i in range(20 * 4096 + 100, 20 * 4096 + 400):
        raw[i] ^= 0x5A
    members["sinoptik.db"] = bytes(raw)
    bad = tmp_path / "ostecena.zip"
    with zipfile.ZipFile(bad, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    r = _drill(bad, nightly["code"], tmp_path)
    assert r.returncode == 1, r.stdout + r.stderr
    said = r.stdout.lower()                                  # the program's own words since v0.159.0, or the drill's
    assert "oštećena" in said and "ne odgovara" not in said, r.stdout


def test_a_mistyped_code_is_refused_three_times(nightly, tmp_path):
    code = nightly["code"]
    wrong = code[:-1] + ("A" if code[-1] != "A" else "B")        # one character copied wrongly from the paper
    r = _drill(nightly["zip"], wrong, tmp_path, tries=3)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "nije prihvaćen ni posle tri pokušaja" in r.stdout, r.stdout


def test_a_cut_zip_is_told_as_damaged(nightly, tmp_path):
    data = nightly["zip"].read_bytes()
    cut = tmp_path / "presecena.zip"
    cut.write_bytes(data[: len(data) // 2])
    r = _drill(cut, nightly["code"], tmp_path)
    assert r.returncode == 1 and "oštećena" in r.stdout.lower(), r.stdout + r.stderr


def test_a_frozen_backup_of_v0_42_1_still_restores_and_is_upgraded(tmp_path):
    """A backup made by v0.42.1 (schema 9) with its own code: restored and brought to this version's schema, every
    signed report the same as the old program left it (otisak_v0.42.1.json)."""
    print_ = json.loads((OLD / "otisak_v0.42.1.json").read_text(encoding="utf-8"))
    code = (OLD / "kod_v0.42.1.txt").read_text(encoding="utf-8").strip()
    r = _drill(OLD / "kopija_v0.42.1.zip", code, tmp_path, "--ocekivano", print_["cases"], "--zadrzi")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "REZULTAT: PROŠLO" in r.stdout and f"nadograđena sa šeme {print_['schema']}" in r.stdout, r.stdout
    restored = _restored(tmp_path)
    c = _open(restored, storage.parse_recovery_code(code))
    try:
        assert _signed(c) == print_["signed"]
        assert c.execute("SELECT count(*) FROM audit").fetchone()[0] == print_["audit"]
        assert c.execute("SELECT count(*) FROM addenda").fetchone()[0] == print_["addenda"]
    finally:
        c.close()
    shutil.rmtree(restored.parent, ignore_errors=True)


def test_the_frozen_backup_is_kept_whole():
    """The frozen backup must stay byte for byte (a changed file would no longer prove anything about old copies)."""
    data = (OLD / "kopija_v0.42.1.zip").read_bytes()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert z.testzip() is None and "sinoptik.db" in z.namelist()
    assert hashlib.sha256(data).hexdigest() == (OLD / "kopija_v0.42.1.zip.sha256").read_text().split()[0]


def test_the_windows_build_runs_the_drill_with_the_zips_own_program_before_the_release():
    wf = (ROOT / ".github" / "workflows" / "windows.yml").read_text(encoding="utf-8")
    step = wf.index("build/portable/BRPIS/python/python.exe tools/ci/proba_vracanja.py")
    assert wf.index("tools\\portable\\smoke_test.py") < step < wf.index("gh release upload")
    assert "--program build/portable/BRPIS" in wf[step:step + 400] and "kod_v0.42.1.txt" in wf[step:step + 400]
