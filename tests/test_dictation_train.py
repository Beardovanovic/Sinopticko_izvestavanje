"""v0.51: training round of the per-user dictation models (sinoptik/dictation_train.py), without torch.

Bojan, 27 Nov 2026: learning is separate per user; the fixed test set (role 'test') is never trained on and never
deleted; other audio is deleted only after its round finished; a round every 14 days or on the Administrator's
request; unattended on a strong PC whose GPU is not known in advance (the device plan is measured at run time).
A FakeTrainer stands in for HFTrainer: its 'old state' makes errors, its new adapter is better (or worse)."""
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import dictation_learn as dl  # noqa: E402
from sinoptik import dictation_models as dm  # noqa: E402
from sinoptik import dictation_train as dt  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

TEXTS = ["Primljen isečak debelog creva dužine 25 cm sa tumorom",
         "Na preseku tumor sivobele boje veličine 3 x 2 cm",
         "Udaljen 4 cm od distalne resekcione margine",
         "Izolovano 14 limfnih čvorova levo",
         "Serozna površina glatka i sjajna bez perforacije"]
GB = 1024 ** 3


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "local_dir", lambda: tmp_path / "lokalno")
    monkeypatch.setattr(dl, "TEST_MIN_SECONDS", 15)       # three 6 s test clips are enough in these tests
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "programdata"))
    monkeypatch.setattr(dt.storage, "hostname", lambda: "JAKI-PC")


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "srv" / "sinoptik.db")
    dl.create(d.conn)
    dl.set_department(d.conn, False)       # the v0.51 personal rounds alone; v0.61 department: test_dictation_dept.py
    yield d
    d.conn.close()


def _clip(db, user, role, text, seconds=6.0):
    rng = np.random.default_rng(len(text))
    audio = (0.1 * rng.standard_normal(int(seconds * dl.SAMPLE_RATE))).astype("float32")
    cid = dl.save_clip(db, user, "gross_description", audio, text, text, [[0.0, seconds, text]])
    dl.save_exact(db.conn, cid, text, user)
    with db.conn:
        db.conn.execute("UPDATE dictation_clips SET role=? WHERE id=?", (role, cid))
    return cid


def _user(db, user="pat", test=3, train=2):
    ids = {"test": [_clip(db, user, "test", TEXTS[i % len(TEXTS)]) for i in range(test)],
           "train": [_clip(db, user, "train", TEXTS[(i + 2) % len(TEXTS)]) for i in range(train)]}
    return ids


class FakeTrainer:
    """Old state drops the last word of every passage; the new adapter is perfect (better) or empty (worse)."""

    def __init__(self, work, better=True, fail=False):
        self.work, self.better, self.fail = Path(work), better, fail
        self.plan = None
        self.heartbeat = None
        self.calls = []
        self.previous = None
        self.n = 0

    def prepare(self, base, previous_adapter, device_plan):
        self.calls.append("prepare")
        self.previous, self.plan = previous_adapter, device_plan

    def transcribe(self, adapter_dir, examples):
        self.calls.append("transcribe_new" if adapter_dir else "transcribe_old")
        pairs = list(examples)
        assert all(isinstance(a, np.ndarray) and a.dtype == np.float32 and len(a) for a, _ in pairs)
        if adapter_dir is None:
            return [" ".join(t.split()[:-1]) for _, t in pairs]
        return [t if self.better else "" for _, t in pairs]

    def train(self, examples):
        self.calls.append("train")
        self.trained_on = [t for _, t in examples]
        if self.fail:
            raise RuntimeError("CUDA error: device-side assert")
        self.n += 1
        out = self.work / f"adapter_{self.n}"
        out.mkdir(parents=True, exist_ok=True)
        (out / "adapter_config.json").write_text(json.dumps({"r": 32}), encoding="utf-8")
        (out / "adapter_model.safetensors").write_bytes(b"lora")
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


def _run(db, tmp_path, made=None, **kw):
    made = made if made is not None else []
    opts = {k: kw.pop(k) for k in ("better", "fail") if k in kw}

    def factory(work):
        t = FakeTrainer(work, **opts)
        made.append(t)
        return t
    return dt.run(db, factory, base=tmp_path / "osnova", probe=lambda: [], log=lambda _l: None, **kw), made


def _rounds(db):
    cur = db.conn.execute("SELECT * FROM dictation_rounds ORDER BY id")
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def _audio(db, cid):
    c = dl.clip(db.conn, cid)
    return c.audio, dl.clip_path(dl.audio_dir(db), c.token).is_file()


# ---------------------------------------------------------------- device plan
def test_plan_device_by_free_memory():
    big = dt.plan_device(probe=lambda: [("RTX 4090", 22 * GB, 24 * GB)])
    assert (big.device, big.level, big.fp16, big.batch, big.checkpointing) == ("cuda", 0, True, 4, False)
    mid = dt.plan_device(probe=lambda: [("RTX 3060", 9 * GB, 12 * GB)])
    assert (mid.level, mid.batch, mid.accum, mid.checkpointing) == (1, 1, 8, True)
    small = dt.plan_device(probe=lambda: [("GTX 1660", 5 * GB, 6 * GB)], eight_bit=True)
    assert small.level == 2 and small.load_8bit and small.train_encoder
    frozen = dt.plan_device(probe=lambda: [("GTX 1660", 5 * GB, 6 * GB)], eight_bit=False)
    assert not frozen.load_8bit and not frozen.train_encoder and frozen.checkpointing and frozen.fp16
    cpu = dt.plan_device(probe=lambda: [])
    assert (cpu.device, cpu.fp16, cpu.batch) == ("cpu", False, 1) and "spora" in cpu.describe()
    # the device with the most free memory; the description goes into the round's device text
    two = dt.plan_device(probe=lambda: [("A", 3 * GB, 8 * GB), ("B", 13 * GB, 16 * GB)])
    assert two.index == 1 and two.level == 0 and "CUDA B" in two.describe()
    assert dt.plan_device("cpu", probe=lambda: [("RTX 4090", 22 * GB, 24 * GB)]).device == "cpu"
    with pytest.raises(dt.SetupError):
        dt.plan_device("cuda", probe=lambda: [])
    assert dt.plan_device(probe=lambda: [("X", 20 * GB, 24 * GB)], batch=2).accum == 4


def test_step_down_after_out_of_memory():
    p = dt.plan_device(probe=lambda: [("RTX", 13 * GB, 16 * GB)])
    levels = []
    while p is not None:
        levels.append((p.device, p.level))
        p = dt.step_down(p, eight_bit=False)
    assert levels == [("cuda", 0), ("cuda", 1), ("cuda", 2), ("cpu", 3)]


def test_without_torch_the_real_trainer_reports_missing_packages(tmp_path):
    if not dt.missing_packages():
        pytest.skip("paketi za obuku su instalirani")
    with pytest.raises(dt.MissingPackages) as e:
        dt.HFTrainer(dt.Settings(), tmp_path)
    assert "torch" in str(e.value) and "Pripremi racunar za obuku diktata.bat" in str(e.value)


def test_settings_from_ini(tmp_path):
    ini = tmp_path / "sinoptik.ini"
    ini.write_text("[obuka]\nlora_r = 16\nepohe = 3\nlr = 0,00005\nbatch = 2\nosnova = D:\\\\modeli\\\\x\n",
                   encoding="utf-8")
    s = dt.load_settings(ini)
    assert (s.lora_r, s.epochs, s.lr, s.batch) == (16, 3, 5e-5, 2)
    assert dt.load_settings(tmp_path / "nema.ini").lora_r == 32


# ---------------------------------------------------------------- rounds
def test_small_test_set_is_skipped_and_nothing_deleted(db, tmp_path):
    ids = _user(db, test=1, train=2)
    rc, made = _run(db, tmp_path)
    assert rc == 0 and made == []                            # nothing to train: no trainer is even built
    (r,) = _rounds(db)
    assert r["status"] == "skipped" and r["username"] == "pat" and r["host"] == "JAKI-PC"
    assert "premalo test snimaka" in r["message"] and "Treniraj naš model" in r["message"]
    assert all(_audio(db, c) == ("ok", True) for c in ids["train"] + ids["test"])
    assert dl._setting(db.conn, dl.S_LAST)                    # skipped users are not errors


def test_no_train_audio_no_round(db, tmp_path):
    _user(db, test=3, train=0)
    rc, made = _run(db, tmp_path)
    assert rc == 0 and _rounds(db) == [] and made == []


def test_adopted_writes_package_and_deletes_train_audio(db, tmp_path):
    ids = _user(db)
    rc, (t,) = _run(db, tmp_path)
    assert rc == 0
    assert t.calls == ["prepare", "transcribe_old", "train", "transcribe_new", "export"]
    assert t.previous is None and sorted(t.trained_on) == sorted([TEXTS[2], TEXTS[3]])
    (r,) = _rounds(db)
    assert r["status"] == "adopted" and r["version"] == 1 and r["finished_at"]
    assert r["wer_after"] == 0 < r["wer_before"] and r["plain_after"] == 0 < r["plain_before"]
    assert r["device"].startswith("procesor") and r["train_seconds"] == pytest.approx(12, abs=0.1)
    root = dl.model_dir(db)
    assert dm.current(root, "pat")["version"] == 1
    pkg = dm.version_dir(root, "pat", 1)
    m = dm.verify(pkg)
    assert m["username"] == "pat" and m["wer"] == 0 and m["test_hours"] > 0 and (pkg / "adapter").is_dir()
    assert [tuple(x) for x in db.conn.execute("SELECT version, status FROM dictation_models WHERE username='pat'")] == \
        [(1, "current")]
    for c in ids["train"]:
        assert _audio(db, c) == ("deleted", False)
        assert dl.clip(db.conn, c).round_id == r["id"] and dl.clip(db.conn, c).exact_text   # text pairs stay
    assert all(_audio(db, c) == ("ok", True) for c in ids["test"])
    assert dl._setting(db.conn, dl.S_LAST) and dl._setting(db.conn, dl.S_LOCK) is None


def test_next_round_continues_previous_adapter(db, tmp_path):
    _user(db)
    _run(db, tmp_path)
    _clip(db, "pat", "train", TEXTS[4])
    rc, (t,) = _run(db, tmp_path)
    assert rc == 0 and t.previous == dm.version_dir(dl.model_dir(db), "pat", 1) / "adapter"
    assert t.trained_on == [TEXTS[4]]                         # used clips are not trained on again
    assert dm.current(dl.model_dir(db), "pat")["version"] == 2
    assert [r["status"] for r in _rounds(db)] == ["adopted", "adopted"]


def test_worse_model_is_kept_out_but_round_finished(db, tmp_path):
    ids = _user(db)
    rc, (t,) = _run(db, tmp_path, better=False)
    assert rc == 0 and "export" not in t.calls
    (r,) = _rounds(db)
    assert r["status"] == "kept" and r["version"] is None and r["wer_after"] > r["wer_before"]
    assert dm.current(dl.model_dir(db), "pat") == {}
    assert all(_audio(db, c) == ("deleted", False) for c in ids["train"])
    assert all(_audio(db, c) == ("ok", True) for c in ids["test"])


def test_failed_round_deletes_nothing_and_others_go_on(db, tmp_path):
    a = _user(db, "pat")
    b = _user(db, "pat2")
    calls = []

    def factory(work):
        t = FakeTrainer(work)
        orig = t.train

        def train(examples):                                  # pat fails, pat2 trains
            calls.append(t.previous)
            if any(TEXTS[2] == x for _, x in examples) and len(calls) == 1:
                raise RuntimeError("CUDA error: device-side assert")
            return orig(examples)
        t.train = train
        return t
    rc = dt.run(db, factory, base=tmp_path / "osnova", probe=lambda: [], log=lambda _l: None)
    assert rc == 1
    st = {r["username"]: r for r in _rounds(db)}
    assert st["pat"]["status"] == "failed" and "device-side assert" in st["pat"]["message"]
    assert st["pat"]["wer_before"] is not None and st["pat"]["wer_after"] is None
    assert st["pat2"]["status"] == "adopted"
    assert all(_audio(db, c) == ("ok", True) for c in a["train"] + a["test"])
    assert all(dl.clip(db.conn, c).round_id is None for c in a["train"])
    assert all(_audio(db, c) == ("deleted", False) for c in b["train"])
    assert dl._setting(db.conn, dl.S_LAST) is None            # a failed round: the interval does not restart


def test_lock_prevents_second_run(db, tmp_path):
    _user(db)
    with db.conn:
        dl._set(db.conn, dl.S_LOCK, f"DRUGI-PC|{datetime.now() - timedelta(hours=1):%Y-%m-%dT%H:%M:%S}")
    rc, made = _run(db, tmp_path)
    assert rc == 0 and made == [] and _rounds(db) == []
    assert dl._setting(db.conn, dl.S_LOCK).startswith("DRUGI-PC|")
    with db.conn:                                             # older than 12 h: the run that held it died
        dl._set(db.conn, dl.S_LOCK, f"DRUGI-PC|{datetime.now() - timedelta(hours=13):%Y-%m-%dT%H:%M:%S}")
    rc, made = _run(db, tmp_path)
    assert rc == 0 and len(made) == 1 and _rounds(db)[0]["status"] == "adopted"
    assert dl._setting(db.conn, dl.S_LOCK) is None


def test_acquire_lock_directly(db):
    assert dt.acquire_lock(db.conn, "A") is None
    assert dt.acquire_lock(db.conn, "B").startswith("A|")
    dt.release_lock(db.conn, "B")                             # not B's lock: stays
    assert dl._setting(db.conn, dl.S_LOCK).startswith("A|")
    dt.release_lock(db.conn, "A")
    assert dl._setting(db.conn, dl.S_LOCK) is None


def test_if_due_respects_interval_and_request(db, tmp_path):
    _user(db)
    with db.conn:
        dl._set(db.conn, dl.S_LAST, (datetime.now() - timedelta(days=3)).isoformat(timespec="seconds"))
    rc, made = _run(db, tmp_path, if_due=True)
    assert rc == 0 and made == [] and _rounds(db) == []
    dl.request_round(db.conn, "admin")                       # the Administrator asks: it runs, the request is cleared
    rc, made = _run(db, tmp_path, if_due=True)
    assert rc == 0 and len(made) == 1 and _rounds(db)[0]["status"] == "adopted"
    assert dl.requested(db.conn) is None
    assert not dl.due(db.conn)


def test_request_cleared_even_without_work(db, tmp_path):
    dl.request_round(db.conn, "admin")
    rc, _made = _run(db, tmp_path)
    assert rc == 0 and dl.requested(db.conn) is None


def test_missing_packages_fail_each_user_once(db, tmp_path):
    a = _user(db, "pat")
    _user(db, "pat2")
    _user(db, "pat3", test=1)                                 # too few test clips: skipped, not failed

    def factory(work):
        raise dt.MissingPackages(["torch", "transformers", "peft"])
    rc = dt.run(db, factory, base=tmp_path / "osnova", probe=lambda: [], log=lambda _l: None)
    assert rc == 2
    st = {r["username"]: r for r in _rounds(db)}
    assert st["pat3"]["status"] == "skipped"
    for u in ("pat", "pat2"):
        assert st[u]["status"] == "failed"
        assert st[u]["message"] == ("nedostaju paketi za obuku: torch, transformers, peft – pokrenite "
                                    "'Pripremi racunar za obuku diktata.bat'")
    assert len(_rounds(db)) == 3
    assert all(_audio(db, c) == ("ok", True) for c in a["train"])
    assert dl._setting(db.conn, dl.S_LAST) is None and dl._setting(db.conn, dl.S_LOCK) is None


def test_dry_run_changes_nothing(db, tmp_path):
    ids = _user(db)
    dl.request_round(db.conn, "admin")
    lines = []
    rc = dt.run(db, lambda w: pytest.fail("no trainer in a dry run"), base=tmp_path / "osnova", dry=True,
                probe=lambda: [], log=lines.append)
    assert rc == 0 and _rounds(db) == [] and dl.requested(db.conn)
    assert any(line.startswith("pat: test") and "biće obučen" in line for line in lines)
    assert all(_audio(db, c) == ("ok", True) for c in ids["train"])


def test_only_one_user(db, tmp_path):
    _user(db, "pat")
    b = _user(db, "pat2")
    dl.request_round(db.conn, "admin")
    rc, _made = _run(db, tmp_path, user="pat")
    assert rc == 0 and [r["username"] for r in _rounds(db)] == ["pat"]
    assert all(_audio(db, c) == ("ok", True) for c in b["train"])
    assert dl.requested(db.conn) and dl._setting(db.conn, dl.S_LAST) is None   # the full round is still due


def test_interrupted_round_is_closed(db, tmp_path):
    _user(db)
    with db.conn:
        db.conn.execute("INSERT INTO dictation_rounds (started_at, username, status) VALUES (?,?,?)",
                        ("2026-11-01T22:00:00", "pat", "running"))
    _run(db, tmp_path)
    assert [r["status"] for r in _rounds(db)] == ["failed", "adopted"]


def test_examples_slice_audio_by_passage(db):
    cid = _clip(db, "pat", "train", TEXTS[0], seconds=4.0)
    with db.conn:
        db.conn.execute("UPDATE dictation_clips SET segments=? WHERE id=?",
                        (json.dumps([[0.0, 1.5, "Primljen isečak"], [1.5, 4.0, " ".join(TEXTS[0].split()[2:])]]),
                         cid))
    p = dt.plan_user(db, "pat", dt.Settings())
    ex = dt.Examples(db, p.train)
    assert len(ex) == 1 and ex.texts == [TEXTS[0]]           # neighbouring segments merge into one passage
    audio, text = ex[0]
    assert audio.dtype == np.float32 and len(audio) == 4 * dl.SAMPLE_RATE and text == TEXTS[0]


def test_main_without_database_exits_2(tmp_path, monkeypatch):
    def broken(_config):
        raise dt.storage.StorageError("Baza nije dostupna")
    monkeypatch.setattr(dt, "open_db", broken)
    assert dt.main(["--ako-treba"]) == 2
    assert "GREŠKA: baza nije otvorena" in dt.log_path().read_text(encoding="utf-8")
