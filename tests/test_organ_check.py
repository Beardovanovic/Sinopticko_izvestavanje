"""Organ check of grossing photos, part 1 (v0.67.0): groups, split, classifier, honesty rules, the file, training
and the Administrator's window. Embeddings are synthetic; the real DINOv2 file is used only when it is on the PC."""
import json
import os
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from sinoptik import organ_check as OC
from sinoptik import photos, workplace
from sinoptik.auth import ui_visible

ROOT = Path(__file__).resolve().parents[1]
GROUPS = OC.load_groups()


@pytest.fixture
def db(tmp_path):
    from sinoptik.db import CaseDB
    return CaseDB(tmp_path / "server" / "sinoptik.db")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _case(db, number: str, protocol: str, et_stage=None, et_case=None) -> int:
    n, y = number.split("/")
    now = datetime.now().isoformat(timespec="seconds")
    with db.conn:
        cid = db.conn.execute(
            "INSERT INTO cases (case_number, protocol_id, protocol_version, answers, created_at, updated_at, "
            "et_stage, et_case) VALUES (?,?,?,?,?,?,?,?)",
            (number, protocol, "1", "{}", now, now, et_stage, et_case)).lastrowid
        db.conn.execute("INSERT INTO case_nums (case_id, year, num) VALUES (?,?,?)", (cid, 2000 + int(y), int(n)))
    return cid


def _index(path: Path, rows: list[dict]) -> Path:
    conn = sqlite3.connect(str(path))
    conn.executescript(photos.PHOTO_SCHEMA)
    photos.add_v59_columns(conn)
    for r in rows:
        r = {"size": 100, "mtime": 1.0, "keys": "", "guess": 0, "state": "ok", "status": "filed", "source": "ime",
             "filed": None, **r}
        conn.execute("INSERT INTO photo_file (rel, size, mtime, keys, guess, state, status, source, filed) "
                     "VALUES (:rel, :size, :mtime, :keys, :guess, :state, :status, :source, :filed)", r)
    conn.commit()
    conn.close()
    return path


def _clusters(spec: dict, seed: int = 0, spread: float = 0.8):
    """spec: group -> (cases, photos per case). Separable clusters of 384-number vectors."""
    rng = np.random.default_rng(seed)
    centre = {g: rng.normal(size=OC.EMBED_DIM) for g in spec}
    X, y, c = [], [], []
    for g, (n_cases, per) in spec.items():
        for i in range(n_cases):
            cc = centre[g] + rng.normal(scale=0.5, size=OC.EMBED_DIM)
            for _ in range(per):
                X.append(cc + rng.normal(scale=spread, size=OC.EMBED_DIM))
                y.append(g)
                c.append(f"{g}-{i}")
    return OC.l2norm(np.array(X)), y, c


def _by_key(results):
    return {r.key: r for r in results}


# ---------------------------------------------------------------- groups
def test_every_protocol_is_in_one_group_or_left_out():
    ids = [json.loads(p.read_text(encoding="utf-8"))["id"] for p in sorted((ROOT / "protocols").glob("*.json"))]
    data = json.loads(OC.GROUPS_FILE.read_text(encoding="utf-8"))
    named = [p for g in data["groups"] for p in g["protocols"]] + data["other"]["protocols"] + data["left_out"]
    assert len(named) == len(set(named)), "a protocol is named twice"
    assert set(ids) == set(named), (set(ids) - set(named), set(named) - set(ids))
    assert len(GROUPS.order) == 18 and OC.OTHER not in GROUPS.order


def test_groups_of_protocols():
    assert GROUPS.of("breast_invasive_res") == "dojka" and GROUPS.of("colorectal_res") == "kolon"
    assert GROUPS.of("kidney_wilms") == "bubreg" and GROUPS.of("gist") == OC.OTHER
    for left in ("breast_invasive_bx", "colorectal_bmk", "autopsy_adult", "heme_lymphoid_bx_res", "prostate_turp",
                 "nt_lymph_node", "nt_endometrium", "bladder_bx_turbt"):
        assert GROUPS.of(left) is None, left
    assert GROUPS.of("protokol_koji_ne_postoji") is None and GROUPS.of(None) is None
    assert GROUPS.label("pankreas") == "pankreas / Whipple" and GROUPS.genitive["dojka"] == "dojke"


# ---------------------------------------------------------------- split and the rule
def test_held_out_is_by_case_fixed_and_about_a_fifth():
    cases = [f"c{i}" for i in range(5000)]
    first = [OC.held_out(c) for c in cases]
    assert first == [OC.held_out(c) for c in cases]                 # same every time (seed, not Python's hash)
    assert 0.18 < sum(first) / len(first) < 0.22
    assert [OC.held_out(c, seed=7) for c in cases] != first


def test_warning_rule_needs_both_thresholds():
    assert OC.warns({"dojka": 0.01, "kolon": 0.95, OC.OTHER: 0.04}, "dojka") == (True, "kolon")
    assert OC.warns({"dojka": 0.03, "kolon": 0.95, OC.OTHER: 0.02}, "dojka")[0] is False
    assert OC.warns({"dojka": 0.01, "kolon": 0.85, OC.OTHER: 0.14}, "dojka")[0] is False
    assert OC.warns({"dojka": 0.01, "kolon": 0.95}, OC.OTHER)[0] is False         # „ostalo” is never checked
    assert OC.warns({"dojka": 0.01, "kolon": 0.99}, "jetra")[0] is False          # a group the model does not know
    P = np.array([[0.01, 0.95, 0.04], [0.5, 0.5, 0.0], [0.95, 0.01, 0.04]])
    assert OC.warn_mask(P, 0).tolist() == [True, False, False]


# ---------------------------------------------------------------- honesty rules on synthetic embeddings
def test_groups_with_enough_clear_photos_are_switched_on_and_small_ones_stay_off():
    X, y, c = _clusters({"dojka": (80, 4), "kolon": (120, 4), "materica": (60, 3), "jetra": (30, 3),
                         OC.OTHER: (60, 2)})
    model, results = OC.evaluate(X, y, c, GROUPS)
    r = _by_key(results)
    assert [x.key for x in results] == list(GROUPS.order) + [OC.OTHER]
    for g in ("dojka", "kolon", "materica"):
        assert r[g].enabled and r[g].false_alarm <= OC.MAX_FALSE_ALARM and r[g].catch >= OC.MIN_CATCH, r[g]
        assert r[g].accuracy > 0.95
    assert r["dojka"].cases == 80 and r["dojka"].photos == 320 and 0 < r["dojka"].test_cases < 80
    assert not r["jetra"].enabled and r["jetra"].why == OC.WHY_FEW            # 30 cases, 90 photos
    assert not r["pluca"].enabled and r["pluca"].photos == 0 and r["pluca"].why == OC.WHY_FEW
    assert not r[OC.OTHER].enabled and r[OC.OTHER].why == OC.WHY_OTHER
    assert set(model.classes) == {"dojka", "kolon", "materica", "jetra", OC.OTHER}


def test_fifty_cases_but_too_few_photos_stays_off():
    X, y, c = _clusters({"dojka": (60, 2), "kolon": (80, 3)})         # 120 photos of breast < 150
    r = _by_key(OC.evaluate(X, y, c, GROUPS)[1])
    assert r["dojka"].why == OC.WHY_FEW and r["kolon"].enabled


def test_groups_that_look_alike_are_not_switched_on():
    rng = np.random.default_rng(3)
    X, y, c = [], [], []
    centre = rng.normal(size=OC.EMBED_DIM)
    for g in ("dojka", "kolon"):                                    # the same look: nothing to tell them apart
        for i in range(80):
            for _ in range(3):
                X.append(centre + rng.normal(size=OC.EMBED_DIM))
                y.append(g)
                c.append(f"{g}-{i}")
    r = _by_key(OC.evaluate(OC.l2norm(np.array(X)), y, c, GROUPS)[1])
    assert not r["dojka"].enabled and not r["kolon"].enabled
    assert r["dojka"].why in (OC.WHY_ALARMS, OC.WHY_CATCH)


def test_false_alarms_on_held_out_cases_switch_a_group_off():
    """Breast photos of the held-out cases look like colon: the check would warn about real breast photos."""
    rng = np.random.default_rng(5)
    centre = {g: rng.normal(size=OC.EMBED_DIM) * 1.0 for g in ("dojka", "kolon", "materica")}
    X, y, c = [], [], []
    for g, n in (("dojka", 90), ("kolon", 90), ("materica", 90)):
        for i in range(n):
            case = f"{g}-{i}"
            look = "kolon" if g == "dojka" and OC.held_out(case) else g
            for _ in range(3):
                X.append(centre[look] + rng.normal(scale=0.5, size=OC.EMBED_DIM))
                y.append(g)
                c.append(case)
    r = _by_key(OC.evaluate(OC.l2norm(np.array(X)), y, c, GROUPS)[1])
    assert r["dojka"].false_alarm > OC.MAX_FALSE_ALARM and r["dojka"].why == OC.WHY_ALARMS
    assert not r["dojka"].enabled and r["materica"].enabled


def test_one_group_only_trains_nothing():
    X, y, c = _clusters({"dojka": (80, 3)})
    model, results = OC.evaluate(X, y, c, GROUPS)
    assert model is None and not any(r.enabled for r in results)


# ---------------------------------------------------------------- the classifier file
def _payload():
    X, y, c = _clusters({"dojka": (60, 3), "kolon": (60, 3), OC.OTHER: (30, 2)})
    model, results = OC.evaluate(X, y, c, GROUPS)
    return OC.payload_of(model, results, {"created_at": "2026-12-02T16:00:00", "photos": len(y)}), model, X


def test_classifier_file_checks_itself(db, tmp_path):
    payload, model, X = _payload()
    target = OC.classifier_path(db)
    assert target == Path(db.path).resolve().parent / "modeli" / "organi" / "organi.json"
    OC.write_classifier(target, payload)
    back = OC.read_classifier(target)
    assert back == payload and OC.current(db) == payload
    again = OC.load_model(back)
    assert np.allclose(again.proba(X[:5]), model.proba(X[:5]), atol=1e-4)
    assert set(back["enabled"]) == {"dojka", "kolon"} and back["rules"]["max_false_alarm"] == 0.02
    assert OC.results_of(back)[0].key == "dojka"
    doc = json.loads(target.read_text(encoding="utf-8"))
    doc["payload"]["enabled"].append("pluca")                       # changed by hand
    target.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(OC.OrganCheckError, match="oštećen"):
        OC.read_classifier(target)
    assert OC.current(db) is None                                   # a damaged file: the check is off


def test_classifier_of_another_image_model_is_refused(tmp_path):
    payload, _, _ = _payload()
    payload["model"]["sha256"] = "0" * 64
    OC.write_classifier(tmp_path / "x.json", payload)
    with pytest.raises(OC.OrganCheckError, match="drugim modelom"):
        OC.read_classifier(tmp_path / "x.json")
    (tmp_path / "y.json").write_text('{"nesto": 1}', encoding="utf-8")
    with pytest.raises(OC.OrganCheckError):
        OC.read_classifier(tmp_path / "y.json")


def test_usb_import_and_copy(db, tmp_path):
    payload, _, _ = _payload()
    usb = tmp_path / "usb" / "organi.json"
    OC.write_classifier(usb, payload)
    assert OC.current(db) is None
    OC.import_classifier(db, usb)
    assert OC.current(db) == payload
    out = OC.export_copy(db, tmp_path / "kopija.json")
    assert OC.read_classifier(out) == payload


# ---------------------------------------------------------------- the training data
def _archive(db, tmp_path):
    """Cases, an index file with photos of every kind, and a person's decisions."""
    _case(db, "100/26", "breast_invasive_res")
    _case(db, "101/26", "colorectal_res")
    _case(db, "102/26", "breast_invasive_bx")                      # a biopsy: left out
    et = _case(db, "103/26", "breast_invasive_res", et_stage="finding")
    reg = _case(db, "104/26", "colorectal_res", et_case=et)        # the ex tempore case's regular case is colon
    _case(db, "105/26", "breast_invasive_res", et_stage="gross")   # ex tempore without a regular case
    _case(db, "106/26", "gist")
    rows = [
        {"rel": "2026/100-26/100-26_1_01.jpg", "keys": "100/2026", "filed": "100/2026"},
        {"rel": "2026/100-26/100-26_1_02.jpg", "keys": "100/2026", "filed": "100/2026", "source": "kod"},
        {"rel": "2026/101-26/a.jpg", "keys": "101/2026", "filed": "101/2026", "source": "aktivan"},
        {"rel": "2026/101-26/b.jpg", "keys": "101/2026", "filed": "101/2026", "source": "ocr"},      # not trusted
        {"rel": "2026/101-26/c.mp4", "keys": "101/2026", "filed": "101/2026"},                       # video
        {"rel": "2026/101-26/d.jpg", "keys": "101/2026", "filed": "101/2026", "state": "missing"},
        {"rel": "2026/102-26/a.jpg", "keys": "102/2026", "filed": "102/2026"},                       # biopsy
        {"rel": "2026/103-26/a.jpg", "keys": "103/2026", "filed": "103/2026"},                       # ex tempore
        {"rel": "2026/105-26/a.jpg", "keys": "105/2026", "filed": "105/2026"},                       # ET alone
        {"rel": "2026/106-26/a.jpg", "keys": "106/2026", "filed": "106/2026"},                       # ostalo
        {"rel": "2026/999-26/a.jpg", "keys": "999/2026", "filed": "999/2026"},                       # not in the DB
        {"rel": "2026/100-26/g.jpg", "keys": "100/2026", "filed": "100/2026", "guess": 1},          # year guessed
        {"rel": "bez/x.jpg", "status": "predlog", "source": "vreme"},                                 # a suggestion
        {"rel": "bez/y.jpg", "status": "none", "source": None},                                       # confirmed below
        {"rel": "bez/z.jpg", "keys": "100/2026", "filed": "100/2026"},                                # rejected below
    ]
    idx = _index(tmp_path / "fotografije-1.db", rows)
    from sinoptik.photo_assign import case_keys
    decisions = {"1:bez/y.jpg": ("confirmed", case_keys("101/26")), "1:bez/z.jpg": ("rejected", ())}
    return [(1, str(tmp_path / "foto"), idx)], decisions, reg


def test_collect_uses_only_photos_whose_case_is_known(db, tmp_path):
    folders, decisions, reg = _archive(db, tmp_path)
    col = OC.collect(db.conn, folders + [(2, "X:/drugi", None)], GROUPS, decisions)
    got = {s.key: (s.group, s.case) for s in col.samples}
    assert got == {
        "1:2026/100-26/100-26_1_01.jpg": ("dojka", got["1:2026/100-26/100-26_1_01.jpg"][1]),
        "1:2026/100-26/100-26_1_02.jpg": ("dojka", got["1:2026/100-26/100-26_1_01.jpg"][1]),
        "1:2026/101-26/a.jpg": ("kolon", got["1:2026/101-26/a.jpg"][1]),
        "1:2026/103-26/a.jpg": ("kolon", f"c{reg}"),                # through its regular case, as that case
        "1:2026/106-26/a.jpg": (OC.OTHER, got["1:2026/106-26/a.jpg"][1]),
        "1:bez/y.jpg": ("kolon", got["1:2026/101-26/a.jpg"][1]),     # a person's confirmation
    }
    assert col.skipped == {"bez sigurnog slučaja": 2, "izostavljen protokol": 2, "slučaj nije u bazi": 1,
                           "godina iz datuma": 1, "odbačena": 1}
    assert col.folders == 1 and col.missing_index == ["X:/drugi"]
    s = next(x for x in col.samples if x.key == "1:2026/101-26/a.jpg")
    assert s.path == os.path.join(str(tmp_path / "foto"), "2026", "101-26", "a.jpg")


def test_collect_reads_an_index_file_older_than_v063(db, tmp_path):
    _case(db, "100/26", "breast_invasive_res")
    p = tmp_path / "old.db"
    conn = sqlite3.connect(str(p))
    conn.executescript(photos.PHOTO_SCHEMA)                         # no status/source/filed columns
    conn.execute("INSERT INTO photo_file (rel, size, mtime, keys, guess, state) VALUES "
                 "('a.jpg', 1, 1.0, '100/2026', 0, 'ok'), ('b.jpg', 1, 1.0, '', 0, 'none')")
    conn.commit()
    conn.close()
    col = OC.collect(db.conn, [(None, str(tmp_path), p)], GROUPS)
    assert [(s.key, s.group) for s in col.samples] == [("a.jpg", "dojka")]


# ---------------------------------------------------------------- one training, end to end
class FakeEmbedder:
    """A vector per photo from the group its folder name says, so the classes are clear."""

    def __init__(self, centres):
        self.centres, self.calls = centres, 0
        self.rng = np.random.default_rng(11)

    def embed_files(self, paths):
        self.calls += len(paths)
        out = []
        for p in paths:
            g = Path(p).parent.name.split("_")[0]
            if g == "necitljiva":
                out.append(None)
                continue
            out.append(OC.l2norm(self.centres[g] + self.rng.normal(scale=0.6, size=OC.EMBED_DIM)))
        return out


def _big_archive(db, tmp_path):
    rows, n = [], 1
    for g, proto, cases in (("dojka", "breast_invasive_res", 70), ("kolon", "colorectal_res", 70),
                            ("ostalo", "soft_tissue", 20)):
        for _ in range(cases):
            _case(db, f"{n}/26", proto)
            for j in range(3):
                rows.append({"rel": f"{g}_{n}/{j}.jpg", "keys": f"{n}/2026", "filed": f"{n}/2026"})
            n += 1
    _case(db, f"{n}/26", "breast_invasive_res")
    rows.append({"rel": f"necitljiva_{n}/x.jpg", "keys": f"{n}/2026", "filed": f"{n}/2026"})
    return [(1, str(tmp_path / "foto"), _index(tmp_path / "f.db", rows))]


def test_training_exports_the_checked_classifier_and_caches_embeddings(db, tmp_path):
    folders = _big_archive(db, tmp_path)
    rng = np.random.default_rng(1)
    emb = FakeEmbedder({g: rng.normal(size=OC.EMBED_DIM) for g in ("dojka", "kolon", "ostalo")})
    cache = OC.EmbeddingCache(tmp_path / "organi.db")
    steps = []

    class Admin:
        username = "admin"
    out = OC.train(db, embedder=emb, cache=cache, folders=folders, progress=lambda *a: steps.append(a),
                   user=Admin())
    assert out.photos == 480 and out.embedded == 480 and out.unreadable == 1
    assert out.collected.skipped["ne može se pročitati"] == 1
    r = _by_key(out.results)
    assert r["dojka"].enabled and r["kolon"].enabled and not r["jetra"].enabled
    assert out.exported == OC.classifier_path(db) and OC.current(db)["enabled"] == ["dojka", "kolon"]
    assert OC.current(db)["by"] == "admin" and OC.current(db)["photos"] == 480
    assert steps[-1][2].startswith("Učim") and cache.count() == 480
    before = emb.calls
    again = OC.train(db, embedder=emb, cache=cache, folders=folders)
    assert again.embedded == 0 and emb.calls - before == 1        # only the unreadable photo is tried again
    assert again.payload["W"] == out.payload["W"]                    # same data, same classifier
    cache.close()


def test_training_can_be_stopped(db, tmp_path):
    folders = _big_archive(db, tmp_path)
    emb = FakeEmbedder({g: np.ones(OC.EMBED_DIM) for g in ("dojka", "kolon", "ostalo")})
    with pytest.raises(OC.OrganCheckError, match="prekinuta"):
        OC.train(db, embedder=emb, cache=OC.EmbeddingCache(tmp_path / "c.db"), folders=folders, stop=lambda: True)
    assert OC.current(db) is None


def test_embedding_cache_forgets_a_changed_photo(tmp_path):
    c = OC.EmbeddingCache(tmp_path / "c.db")
    v = OC.l2norm(np.arange(OC.EMBED_DIM, dtype=float))
    c.put_many([("1:a.jpg", 10, 5.0, v)])
    assert np.allclose(c.get("1:a.jpg", 10, 5.0), v)
    assert c.get("1:a.jpg", 11, 5.0) is None and c.get("1:a.jpg", 10, 6.0) is None and c.get("x", 1, 1) is None
    c.close()


# ---------------------------------------------------------------- the image model
def test_preprocess_and_missing_model(tmp_path):
    from PIL import Image
    x = OC.preprocess(Image.new("RGB", (900, 600), (200, 100, 50)))
    assert x.shape == (3, 224, 224) and x.dtype == np.float32
    assert abs(float(x[0, 0, 0]) - (200 / 255 - 0.485) / 0.229) < 1e-4
    assert OC.preprocess(Image.new("L", (100, 400))).shape == (3, 224, 224)       # small and grey
    ok, why = OC.model_ready(tmp_path)
    assert not ok and "Preuzmi model za proveru organa" in why
    (tmp_path / "organi").mkdir()
    (tmp_path / "organi" / OC.MODEL_FILE).write_bytes(b"x" * 10)
    assert not OC.model_ready(tmp_path)[0]
    assert OC.open_image(tmp_path / "nema.jpg") is None and OC.open_image(tmp_path / "a.heic") is None


def test_embedder_takes_the_cls_token_and_skips_unreadable_photos(tmp_path, monkeypatch):
    """No test is skipped in CI, so the session is a stand-in shaped like DINOv2's (last_hidden_state only);
    on a PC that has the real file it is checked as well."""
    from PIL import Image
    p = tmp_path / "a.jpg"
    Image.new("RGB", (1200, 800), (180, 80, 70)).save(p)
    if OC.model_path().is_file():
        real = OC.Embedder().embed_files([p, tmp_path / "nema.jpg"])
        assert real[0].shape == (OC.EMBED_DIM,) and abs(float(np.linalg.norm(real[0])) - 1) < 1e-4
        assert real[1] is None
    import onnxruntime as ort
    seen = {}

    class Session:
        def __init__(self, path, opts=None, providers=None):
            seen["path"] = path

        def get_inputs(self):
            class I:
                name = "pixel_values"
            return [I()]

        def run(self, _names, feed):
            x = feed["pixel_values"]
            seen["shape"] = x.shape
            out = np.zeros((x.shape[0], 257, OC.EMBED_DIM), dtype=np.float32)
            out[:, 0, 0] = 3.0                                     # the CLS token
            out[:, 1:, 1] = 9.0                                    # patch tokens must not count
            return [out]
    monkeypatch.setattr(ort, "InferenceSession", Session)
    v = OC.Embedder(tmp_path / "m.onnx").embed_files([p, tmp_path / "nema.jpg", p])
    assert seen["shape"] == (2, 3, 224, 224) and seen["path"] == str(tmp_path / "m.onnx")
    assert v[1] is None and np.allclose(v[0], np.eye(OC.EMBED_DIM)[0]) and np.allclose(v[2], v[0])


def test_download_tool_points_at_the_pinned_file(tmp_path, monkeypatch):
    tools = ROOT / "tools" / "portable"
    sys.path.insert(0, str(tools))
    try:
        import preuzmi_model_organa as pm
    finally:
        sys.path.remove(str(tools))
    assert pm.URL == ("https://huggingface.co/onnx-community/dinov2-small/resolve/"
                      f"{OC.MODEL_REVISION}/onnx/model.onnx")
    import io

    class R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(pm.urllib.request, "urlopen", lambda url, timeout=60: R(b"not the model"))
    with pytest.raises(SystemExit, match="Kontrolni zbir"):
        pm.download(pm.URL, tmp_path / OC.MODEL_FILE)
    assert not (tmp_path / OC.MODEL_FILE).exists() and not list(tmp_path.iterdir())
    names = (ROOT / "tools" / "portable" / "build_portable.py").read_text(encoding="utf-8")
    assert "Preuzmi model za proveru organa.bat" in names and "preuzmi_model_organa.py" in names


# ---------------------------------------------------------------- the window
def _users(db):
    def mk(name, role, **kw):
        return db.users.create(name, name.title(), role, "lozinka-1234", must_change=False, **kw)
    return {"admin": mk("admin", "admin"), "pat": mk("pat", "pathologist"), "teh": mk("teh", "technician",
                                                                                     lab="histo")}


def test_only_the_administrator_sees_the_organ_check(db):
    u = _users(db)
    assert ui_visible(u["admin"], "organ_check")
    assert not ui_visible(u["pat"], "organ_check") and not ui_visible(u["teh"], "organ_check")


def test_window_shows_every_group_and_trains_only_on_the_strong_pc(qapp, db, monkeypatch):
    from sinoptik.ui.organ_check import OrganCheckDialog
    u = _users(db)
    dlg = OrganCheckDialog(db, u["admin"])
    assert dlg.table.rowCount() == 19 and dlg.table.item(18, 0).text() == "ostalo"
    assert "nije rađena" in dlg.last.text()
    assert not dlg.train_btn.isEnabled() and "Jakom računaru" in dlg.here.text()
    assert not dlg.export_btn.isEnabled()
    dlg.close()
    workplace.set_current(workplace.STRONG)
    monkeypatch.setattr(OC, "model_ready", lambda *a, **k: (False, "Nema modela za proveru organa (x)."))
    dlg = OrganCheckDialog(db, u["admin"])
    assert not dlg.train_btn.isEnabled() and "Nema modela" in dlg.here.text()
    dlg.close()
    monkeypatch.setattr(OC, "model_ready", lambda *a, **k: (True, "DINOv2-small"))
    dlg = OrganCheckDialog(db, u["admin"])
    assert dlg.train_btn.isEnabled() and dlg.here.text() == ""
    dlg.close()


def test_window_runs_a_training_and_shows_the_table(qapp, db, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from sinoptik.ui.organ_check import OrganCheckDialog
    u = _users(db)
    workplace.set_current(workplace.STRONG)
    monkeypatch.setattr(OC, "model_ready", lambda *a, **k: (True, "DINOv2-small"))
    payload, model, _ = _payload()
    seen = {}

    def trainer(view, progress, stop, user):
        seen["thread_db"] = view.conn is not db.conn and view.path == db.path
        progress(3, 6, "Fotografije: 3 od 6")
        OC.write_classifier(OC.classifier_path(db), payload)
        return OC.Training(OC.results_of(payload), payload, 6, 6, 0, 1.0, OC.Collected(),
                           OC.classifier_path(db))
    dlg = OrganCheckDialog(db, u["admin"], trainer=trainer)
    dlg.start()
    deadline = time.time() + 10
    while dlg._thread is not None and time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert seen["thread_db"]
    assert "Obuka je završena" in dlg.state.text() and "uključeno grupa: 2" in dlg.state.text()
    texts = {dlg.table.item(i, 0).text(): [dlg.table.item(i, j).text() for j in range(8)]
             for i in range(dlg.table.rowCount())}
    assert texts["dojka"][6] == "da" and texts["pluća"][6] == "ne" and texts["pluća"][7] == OC.WHY_FEW
    assert texts["ostalo"][6] == "" and texts["ostalo"][7] == OC.WHY_OTHER
    assert "Poslednja obuka: 02.12.2026. 16:00" in dlg.last.text() and dlg.export_btn.isEnabled()
    assert dlg.train_btn.isEnabled()
    dlg.close()


def test_window_reports_a_failed_training(qapp, db, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from sinoptik.ui.organ_check import OrganCheckDialog
    u = _users(db)

    def trainer(view, progress, stop, user):
        raise OC.OrganCheckError("Obuka je prekinuta.")
    dlg = OrganCheckDialog(db, u["admin"], trainer=trainer)
    dlg.start()
    deadline = time.time() + 10
    while dlg._thread is not None and time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert dlg.state.text() == "Obuka je prekinuta." and not dlg.stop_btn.isEnabled()
    dlg.close()
