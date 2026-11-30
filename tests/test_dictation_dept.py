"""v0.59 (schema 17): the department dictation model („Model odeljenja”), without torch.

Bojan, 29 Nov 2026: new residents need a general department model until the system learns their voice. The
department model is trained on the pooled corrected dictation of all users; a user dictates on the personal model
only if it tested better than the department model on the user's own test set, else on the department model, else
on the stock model. Personal models stay trained on the user's own audio only (on the stock base). A train clip's
audio is deleted only after both rounds used it; test audio is never trained on. Each user's share of the pool is
capped (max(2 h, median), pool 40 h). Everything is Administrator only."""
import json
import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import dictation_learn as dl  # noqa: E402
from sinoptik import dictation_models as dm  # noqa: E402
from sinoptik import dictation_train as dt  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402

TEXTS = ["Primljen isečak debelog creva dužine 25 cm sa tumorom",          # 9 words
         "Na preseku tumor sivobele boje veličine 3 x 2 cm",               # 10
         "Udaljen 4 cm od distalne resekcione margine",                    # 7
         "Izolovano 14 limfnih čvorova levo",
         "Serozna površina glatka i sjajna bez perforacije"]
D = dm.DEPARTMENT


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "local_dir", lambda: tmp_path / "lokalno")
    monkeypatch.setattr(dl, "TEST_MIN_SECONDS", 15)
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "programdata"))
    monkeypatch.setattr(dt.storage, "hostname", lambda: "JAKI-PC")


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "srv" / "sinoptik.db")
    yield d
    d.conn.close()


def _clip(db, user, role, text, seconds=6.0, exact=True):
    rng = np.random.default_rng(len(text) + seconds.__hash__() % 7)
    audio = (0.1 * rng.standard_normal(int(seconds * dl.SAMPLE_RATE))).astype("float32")
    cid = dl.save_clip(db, user, "gross_description", audio, text, text, [[0.0, seconds, text]])
    if exact:
        dl.save_exact(db.conn, cid, text, user)
    else:
        with db.conn:
            db.conn.execute("UPDATE dictation_clips SET signed_text=? WHERE id=?", (text, cid))
    with db.conn:
        db.conn.execute("UPDATE dictation_clips SET role=? WHERE id=?", (role, cid))
    return cid


def _user(db, user="pat", test=3, train=2):
    return {"test": [_clip(db, user, "test", TEXTS[i % len(TEXTS)]) for i in range(test)],
            "train": [_clip(db, user, "train", TEXTS[(i + 2) % len(TEXTS)]) for i in range(train)]}


QUALITY = {
    "stock": lambda t: " ".join(t.split()[:-1]),                             # drops the last word
    "perfect": lambda t: t,
    "empty": lambda t: "",
    "some": lambda t: " ".join(t.split()[:-1]) if len(t.split()) % 2 == 0 else t,   # between stock and perfect
}


class FakeTrainer:
    """The stock base drops the last word; an adapter writes text of the quality train() gave it (stored in the
    adapter folder, so packages keep it). qualities: per train() call, in order (department first)."""

    def __init__(self, work, qualities=("perfect",), fail_dept=False):
        self.work, self.qualities, self.fail_dept = Path(work), list(qualities), fail_dept
        self.plan = None
        self.heartbeat = None
        self.calls = []
        self.trained = []
        self.previous = None
        self.n = 0

    def prepare(self, base, previous_adapter, device_plan):
        self.calls.append("prepare")
        self.previous, self.plan = previous_adapter, device_plan

    @staticmethod
    def _quality(adapter):
        return (Path(adapter) / "kvalitet").read_text(encoding="utf-8") if adapter else "stock"

    def _run(self, quality, examples):
        pairs = list(examples)
        assert all(isinstance(a, np.ndarray) and a.dtype == np.float32 and len(a) for a, _ in pairs)
        return [QUALITY[quality](t) for _, t in pairs]

    def transcribe(self, adapter_dir, examples):
        self.calls.append("transcribe_new" if adapter_dir else "transcribe_old")
        return self._run(self._quality(adapter_dir or self.previous), examples)

    def transcribe_saved(self, adapter_dir, examples):
        self.calls.append(f"saved:{self._quality(adapter_dir)}")
        return self._run(self._quality(adapter_dir), examples)

    def train(self, examples):
        texts = [t for _, t in examples]
        self.trained.append(texts)
        self.calls.append("train")
        if self.fail_dept and len(self.trained) == 1:
            raise RuntimeError("CUDA error: device-side assert")
        self.n += 1
        out = self.work / f"adapter_{self.n}"
        out.mkdir(parents=True, exist_ok=True)
        (out / "adapter_config.json").write_text(json.dumps({"r": 32}), encoding="utf-8")
        q = self.qualities.pop(0) if len(self.qualities) > 1 else self.qualities[0]
        (out / "kvalitet").write_text(q, encoding="utf-8")
        return out

    def export(self, adapter_dir, out_dir):
        self.calls.append("export")
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "model.bin").write_bytes(b"ct2")
        (out_dir / "config.json").write_text("{}", encoding="utf-8")
        return out_dir

    def close(self):
        pass


def _run(db, tmp_path, made=None, settings=None, **opts):
    made = made if made is not None else []

    def factory(work):
        t = FakeTrainer(work, **opts)
        made.append(t)
        return t
    rc = dt.run(db, factory, base=tmp_path / "osnova", probe=lambda: [], log=lambda _l: None,
                settings=settings or dt.Settings())
    return rc, made


def _rounds(db):
    cur = db.conn.execute("SELECT * FROM dictation_rounds ORDER BY id")
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def _audio(db, cid):
    c = dl.clip(db.conn, cid)
    return c.audio, dl.clip_path(dl.audio_dir(db), c.token).is_file()


# ---------------------------------------------------------------- schema
def test_schema_17_adds_the_department_column(db, tmp_path):
    assert SCHEMA_VERSION >= 17 and db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert "dept_round_id" in {r[1] for r in db.conn.execute("PRAGMA table_info(dictation_clips)")}
    assert dl.department_enabled(db.conn)                      # on by default
    old = CaseDB(tmp_path / "old" / "sinoptik.db")             # a v0.51 table without the column gets it
    with old.conn:
        old.conn.execute("DROP TABLE dictation_clips")
        old.conn.executescript(dl.SCHEMA.replace(",\n    dept_round_id INTEGER", ""))
    assert "dept_round_id" not in {r[1] for r in old.conn.execute("PRAGMA table_info(dictation_clips)")}
    dl.create(old.conn)
    assert "dept_round_id" in {r[1] for r in old.conn.execute("PRAGMA table_info(dictation_clips)")}
    old.conn.close()


# ---------------------------------------------------------------- choice of the model
def test_choose_rule():
    P, DE, B = dm.PERSONAL, dm.DEPT, dm.BASE
    assert dm.choose(None, None, True, None) == B
    assert dm.choose(None, 2, True, None) == DE                 # a new user: the department model from day one
    assert dm.choose(None, 2, False, None) == B                 # switched off
    assert dm.choose(3, None, True, None) == P                  # no department model yet
    assert dm.choose(3, 2, False, None) == P
    better = {"personal": 0.05, "dept": 0.10, "personal_version": 3, "dept_version": 2}
    assert dm.choose(3, 2, True, better) == P
    assert dm.choose(3, 2, True, {**better, "personal": 0.12}) == DE       # department tested better
    assert dm.choose(3, 2, True, {**better, "personal": 0.10}) == DE       # a tie: not better
    assert dm.choose(4, 2, True, better) == DE                  # compared with another personal version
    assert dm.choose(3, 5, True, better) == DE                  # …or another department version
    assert dm.choose(3, 2, True, None) == DE                    # never compared
    assert dm.label(P, 3) == "lični model v3" and dm.label(DE, 2) == "model odeljenja v2"
    assert dm.safe_name(D) == "@odeljenje" and dm.safe_name("@odeljenje ") != "@odeljenje"


# ---------------------------------------------------------------- pool and cap
def test_pool_caps():
    h = 3600
    caps = dt.pool_caps({"a": 30 * h, "b": 3 * h, "c": 1 * h})
    assert caps == {"a": 3 * h, "b": 3 * h, "c": 1 * h}         # median 3 h: the heavy dictator gives 3 h
    caps = dt.pool_caps({"a": 30 * h, "b": 0.5 * h})
    assert caps["a"] == pytest.approx(15.25 * h) and caps["b"] == 0.5 * h   # median of two
    caps = dt.pool_caps({"a": 1 * h, "b": 1.5 * h})
    assert caps == {"a": 1 * h, "b": 1.5 * h}                   # below the 2 h floor everybody gives all
    caps = dt.pool_caps({u: 30 * h for u in "abcdef"}, 40 * h)  # pool cap: equal shares of 40 h
    assert all(v == pytest.approx(40 * h / 6) for v in caps.values())
    caps = dt.pool_caps({"a": 30 * h, "b": 20 * h, "c": 2 * h}, 12 * h)
    assert caps["c"] == 2 * h and caps["a"] == caps["b"] == pytest.approx(5 * h)    # water-filling
    assert sum(caps.values()) == pytest.approx(12 * h)
    assert dt.pool_caps({"a": 0.0}) == {"a": 0.0}


def test_heavy_dictator_is_capped_and_capped_clips_count_as_seen(db, tmp_path, monkeypatch):
    monkeypatch.setattr(dt, "DEPT_FLOOR_SECONDS", 12)
    heavy = _user(db, "heavy", test=3, train=0)
    heavy["train"] = [_clip(db, "heavy", "train", TEXTS[i % 5], exact=i < 2) for i in range(10)]   # 60 s
    light = _user(db, "light", test=3, train=2)                                               # 12 s
    dp = dt.plan_department(db, dt.Settings(), ["heavy", "light"])
    assert dp.hours["heavy"] == pytest.approx((60, 36, 36)) and dp.hours["light"] == pytest.approx((12, 12, 12))
    taken = {it.clip.id for it in dp.train}
    assert set(heavy["train"][:2]) <= taken                      # typed exact text first
    assert not taken & set(heavy["test"] + light["test"])        # test audio is never in the pool
    assert sorted(dp.seen) == sorted(heavy["train"] + light["train"])
    assert dp.train_seconds == pytest.approx(48)
    rc, (t,) = _run(db, tmp_path)
    assert rc == 0 and len(t.trained[0]) == 8                    # the department round: 6 + 2 clips
    assert all(dl.clip(db.conn, c).dept_round_id for c in heavy["train"] + light["train"])
    assert all(dl.clip(db.conn, c).dept_round_id is None for c in heavy["test"] + light["test"])


# ---------------------------------------------------------------- a whole cycle
def test_cycle_trains_department_then_personal_and_deletes_after_both(db, tmp_path):
    a, b = _user(db, "pat"), _user(db, "pat2")
    rc, (t,) = _run(db, tmp_path, qualities=("perfect",))
    assert rc == 0
    # department round, the two personal rounds, then the comparison (stock reused from the first round)
    assert t.calls[:5] == ["prepare", "transcribe_old", "train", "transcribe_new", "export"]
    assert t.calls.count("train") == 3 and t.calls[-1].startswith("saved:")
    assert sorted(t.trained[0]) == sorted([TEXTS[2], TEXTS[3]] * 2)       # the pool of both users
    rounds = {r["username"]: r for r in _rounds(db)}
    assert rounds[D]["status"] == "adopted" and rounds[D]["version"] == 1
    assert rounds[D]["wer_after"] == 0 < rounds[D]["wer_before"]
    assert rounds["pat"]["status"] == rounds["pat2"]["status"] == "adopted"
    root = dl.model_dir(db)
    assert dm.current(root, D)["version"] == 1 and (root / "@odeljenje" / "v0001" / "adapter").is_dir()
    m = dm.verify(dm.version_dir(root, D, 1))
    assert m["username"] == D and m["users"] == 2 and m["wer"] == 0
    assert [tuple(x) for x in db.conn.execute("SELECT version, status FROM dictation_models WHERE username=?",
                                              (D,))] == [(1, "current")]
    for c in a["train"] + b["train"]:
        clip = dl.clip(db.conn, c)
        assert clip.round_id and clip.dept_round_id == rounds[D]["id"]
        assert _audio(db, c) == ("deleted", False)
    assert all(_audio(db, c) == ("ok", True) for c in a["test"] + b["test"])
    ev = dl.dept_eval(db.conn)
    assert ev["dept_version"] == 1 and ev["dept_status"] == "adopted"
    row = ev["users"]["pat"]
    assert row["stock"] > 0 and row["dept"] == 0 and row["personal"] == 0 and row["personal_version"] == 1
    assert row["choice"] == dm.DEPT                              # personal is not better than the department model
    assert dm.choose_for(db.conn, root, "pat") == (dm.DEPT, 1)
    assert dm.choose_for(db.conn, root, "novi") == (dm.DEPT, 1)  # a new resident starts on it


def test_personal_model_better_than_department_is_chosen(db, tmp_path):
    _user(db, "pat")
    rc, _made = _run(db, tmp_path, qualities=("some", "perfect"))
    assert rc == 0
    row = dl.dept_eval(db.conn)["users"]["pat"]
    assert row["personal"] == 0 < row["dept"] < row["stock"]
    root = dl.model_dir(db)
    assert dm.choose_for(db.conn, root, "pat") == (dm.PERSONAL, 1)
    dl.set_department(db.conn, False)                            # switched off: the personal model anyway
    assert dm.choose_for(db.conn, root, "pat") == (dm.PERSONAL, 1)
    assert dm.choose_for(db.conn, root, "novi") == (dm.BASE, None)


def test_worse_department_model_keeps_the_previous_one(db, tmp_path):
    _user(db, "pat")
    _run(db, tmp_path, qualities=("perfect",))
    first = [r for r in _rounds(db) if r["username"] == D][0]
    _clip(db, "pat", "train", TEXTS[4])
    rc, (t,) = _run(db, tmp_path, qualities=("empty", "perfect"))
    assert rc == 0 and t.previous is None                        # (personal round prepared last)
    dept = [r for r in _rounds(db) if r["username"] == D]
    assert [r["status"] for r in dept] == ["adopted", "kept"] and first["version"] == 1
    assert dm.current(dl.model_dir(db), D)["version"] == 1
    ev = dl.dept_eval(db.conn)["users"]["pat"]
    assert ev["dept"] == 0 and ev["dept_new"] > 0 and ev["dept_version"] == 1
    assert t.trained[0] == [TEXTS[4]]                            # department: only what it had not used


def test_first_department_model_must_beat_stock(db, tmp_path):
    a = _user(db, "pat")
    rc, _made = _run(db, tmp_path, qualities=("empty", "perfect"))
    assert rc == 0
    (dept,) = [r for r in _rounds(db) if r["username"] == D]
    assert dept["status"] == "kept" and "osnovni model" in dept["message"]
    assert dm.current(dl.model_dir(db), D) == {}
    assert all(_audio(db, c) == ("deleted", False) for c in a["train"])   # the round finished: seen by both
    assert dm.choose_for(db.conn, dl.model_dir(db), "pat") == (dm.PERSONAL, 1)
    assert dm.choose_for(db.conn, dl.model_dir(db), "novi") == (dm.BASE, None)


def test_failed_department_round_keeps_audio_until_it_succeeds(db, tmp_path):
    a = _user(db, "pat")
    rc, (t,) = _run(db, tmp_path, fail_dept=True)
    assert rc == 1                                               # a failure is reported…
    st = {r["username"]: r["status"] for r in _rounds(db)}
    assert st == {D: "failed", "pat": "adopted"}                 # …and the personal round still ran
    for c in a["train"]:
        clip = dl.clip(db.conn, c)
        assert clip.round_id and clip.dept_round_id is None and _audio(db, c) == ("ok", True)
    assert dl._setting(db.conn, dl.S_LAST) is None
    rc, (t,) = _run(db, tmp_path)                                # next run: the department uses it, then it goes
    assert rc == 0 and sorted(t.trained[0]) == sorted([TEXTS[2], TEXTS[3]]) and len(t.trained) == 1
    assert all(_audio(db, c) == ("deleted", False) for c in a["train"])
    assert all(_audio(db, c) == ("ok", True) for c in a["test"])


def test_short_test_set_still_feeds_the_department(db, tmp_path):
    _user(db, "pat")
    new = _user(db, "novi", test=1, train=2)                     # a new resident: too little test audio
    rc, (t,) = _run(db, tmp_path)
    assert rc == 0
    st = {r["username"]: r["status"] for r in _rounds(db)}
    assert st[D] == "adopted" and st["novi"] == "skipped" and st["pat"] == "adopted"
    assert len(t.trained[0]) == 4                                # pooled: pat's and novi's train clips
    for c in new["train"]:                                       # seen by the department, waits for the personal
        clip = dl.clip(db.conn, c)
        assert clip.dept_round_id and clip.round_id is None and _audio(db, c) == ("ok", True)
    assert dm.choose_for(db.conn, dl.model_dir(db), "novi") == (dm.DEPT, 1)


def test_no_user_with_a_test_set_skips_the_department(db, tmp_path):
    a = _user(db, "novi", test=1, train=2)
    rc, made = _run(db, tmp_path)
    assert rc == 0 and made == []
    st = {r["username"]: r for r in _rounds(db)}
    assert st[D]["status"] == "skipped" and "test snimaka" in st[D]["message"]
    assert all(dl.clip(db.conn, c).dept_round_id is None and _audio(db, c) == ("ok", True) for c in a["train"])


def test_switched_off_department_is_not_trained(db, tmp_path):
    a = _user(db, "pat")
    dl.set_department(db.conn, False)
    rc, (t,) = _run(db, tmp_path)
    assert rc == 0 and len(t.trained) == 1 and not any(c.startswith("saved:") for c in t.calls)
    assert [r["username"] for r in _rounds(db)] == ["pat"]
    assert all(_audio(db, c) == ("deleted", False) for c in a["train"])   # as in v0.51


def test_one_user_run_leaves_the_department_and_keeps_its_audio(db, tmp_path):
    a = _user(db, "pat")
    made = []
    rc = dt.run(db, lambda w: made.append(FakeTrainer(w)) or made[-1], base=tmp_path / "osnova", user="pat",
                probe=lambda: [], log=lambda _l: None)
    assert rc == 0 and len(made[0].trained) == 1 and [r["username"] for r in _rounds(db)] == ["pat"]
    assert all(_audio(db, c) == ("ok", True) for c in a["train"])   # waits for the department round


def test_dry_run_reports_the_department(db, tmp_path, monkeypatch):
    monkeypatch.setattr(dt, "DEPT_FLOOR_SECONDS", 6)
    _user(db, "pat", train=3)
    lines = []
    rc = dt.run(db, lambda w: pytest.fail("no trainer"), base=tmp_path / "osnova", dry=True, probe=lambda: [],
                log=lines.append)
    assert rc == 0 and _rounds(db) == []
    assert any(line.startswith("Model odeljenja: sada nema") for line in lines)
    assert any("pat: ima" in line and "granica" in line for line in lines)


def test_settings_from_ini(tmp_path):
    ini = tmp_path / "sinoptik.ini"
    ini.write_text("[obuka]\nodeljenje_sati = 20\nodeljenje_test_sati = 0,5\n", encoding="utf-8")
    s = dt.load_settings(ini)
    assert (s.dept_hours, s.dept_test_hours) == (20.0, 0.5)
    assert (dt.Settings().dept_hours, dt.Settings().dept_test_hours) == (40.0, 1.0)


# ---------------------------------------------------------------- distribution
def test_department_package_syncs_and_travels_by_usb(db, tmp_path):
    _user(db, "pat")
    _run(db, tmp_path)
    root = dl.model_dir(db)
    path, msg = dm.sync(root, D)
    assert path and (path / "model.bin").is_file() and msg == "model odeljenja v1"
    assert dm.local_model(D) == path
    # a PC that cannot reach the server folder: the local copy decides
    assert dm.choose_for(db.conn, tmp_path / "nema", "novi") == (dm.DEPT, 1)
    out = dm.export_package(root, D, tmp_path / "usb" / "odeljenje")
    import shutil
    shutil.rmtree(dm.local_root())
    m = dm.import_package(out)
    assert m["username"] == D and dm.local_model(D)
    with pytest.raises(dm.PackageError, match="Model odeljenja još ne postoji"):
        dm.export_package(tmp_path / "prazno", D, tmp_path / "x")
    # the deleted test clips are unaffected; rollback works on the department too
    with pytest.raises(dm.PackageError):
        dm.rollback(root, D)


def test_notice_mentions_the_department_model():
    assert "model odeljenja" in dl.NOTICE and "samo za VAŠ" not in dl.NOTICE


# ---------------------------------------------------------------- the Administrator's window and the sign-in
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_settings_dialog_shows_the_comparison_and_the_switch(qapp, db, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui.dictation_learning import DEPT_NOTE, SettingsDialog
    admin = db.users.create("admin", "Admin", "admin", "lozinka-1234", must_change=False)
    _user(db, "pat")
    _user(db, "pat2")
    _run(db, tmp_path, qualities=("some", "perfect", "empty"))   # department "some"; pat perfect; pat2 not adopted
    dlg = SettingsDialog(db, admin)
    assert dlg.dept_on.isChecked() and "svih korisnika" in DEPT_NOTE and "model odeljenja" in DEPT_NOTE
    assert "Važi model odeljenja v1" in dlg.dept_state.text()
    rows = {dlg.compare.item(i, 0).text(): [dlg.compare.item(i, j).text() for j in range(6)]
            for i in range(dlg.compare.rowCount())}
    assert rows["pat"][5] == "lični" and rows["pat2"][5] == "odeljenja" and rows["pat2"][4] == "–"
    assert rows["pat"][2].endswith("%") and rows["pat"][4] == "0.0%"
    shown = [dlg.rounds.item(i, 1).text() for i in range(dlg.rounds.rowCount())]
    assert "Model odeljenja" in shown and D not in shown
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    dlg.rollback_dept()                                          # no previous version: a warning, nothing changes
    assert dm.current(dl.model_dir(db), D)["version"] == 1
    dlg.dept_on.setChecked(False)
    dlg.save()
    assert not dl.department_enabled(db.conn)
    dlg2 = SettingsDialog(db, admin)
    assert "Isključen" in dlg2.dept_state.text()
    for d in (dlg, dlg2):
        d.close()
        d.deleteLater()


def test_sign_in_of_a_new_user_loads_the_department_model(qapp, db, tmp_path, monkeypatch):
    import time
    from PySide6.QtWidgets import QApplication
    from sinoptik import dictation
    from sinoptik.ui import dictation_learning as UL
    _user(db, "pat")
    _run(db, tmp_path)
    used = []

    class Models:
        def use_user_model(self, path, label=""):
            used.append((path, label))
    monkeypatch.setattr(dictation, "shared_models", lambda: Models())

    from PySide6.QtWidgets import QWidget

    class Win(QWidget):
        def statusBar(self):
            class Bar:
                def showMessage(self, *a):
                    used.append(("status", a[0]))
            return Bar()
    w = Win()
    w.db, w.form = db, None
    w.user = db.users.create("novi", "Novi Rezident", "resident", "lozinka-1234", must_change=False)
    UL.on_login(w)
    for _ in range(100):
        QApplication.processEvents()
        if any(u[0] == "status" for u in used):
            break
        time.sleep(0.05)
    assert used[0] == (None, "")                                 # nothing on this PC yet: the base model at once
    assert used[-1] == ("status", "Diktiranje: model odeljenja v1.")
    path, label = used[-2]
    assert path == dm.local_model(D) and (path / "model.bin").is_file() and label == "model odeljenja"
    w.close()
    w.deleteLater()
