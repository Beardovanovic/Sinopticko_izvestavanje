"""Organ check of grossing photos, part 2: the check after each indexing pass and the warnings in „Predlozi” and on
the case's photo tab. Embeddings come from a stand-in for the ONNX model (synthetic vectors), so every test runs
without the 88 MB file and none is skipped."""
import json
import os
import sqlite3
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import organ_check as OC
from sinoptik import photo_store as S
from sinoptik import photos as P
from sinoptik.photos import CaseKey

GROUPS = OC.load_groups()
BREAST = next(p for p, g in GROUPS.by_protocol.items() if g == "dojka")
COLON = next(p for p, g in GROUPS.by_protocol.items() if g == "kolon")
NOW = time.time()


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def db(tmp_path):
    from sinoptik.db import CaseDB
    return CaseDB(tmp_path / "server" / "sinoptik.db")


def _case(db, number: str, protocol: str) -> int:
    n, y = number.split("/")
    now = datetime.now().isoformat(timespec="seconds")
    with db.conn:
        cid = db.conn.execute(
            "INSERT INTO cases (case_number, protocol_id, protocol_version, answers, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?)", (number, protocol, "1", "{}", now, now)).lastrowid
        db.conn.execute("INSERT INTO case_nums (case_id, year, num) VALUES (?,?,?)", (cid, 2000 + int(y), int(n)))
    return cid


def _clusters(spec: dict, seed: int = 0, spread: float = 0.8):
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


X, Y, C = _clusters({"dojka": (60, 3), "kolon": (60, 3), OC.OTHER: (30, 2)})
MODEL, RESULTS = OC.evaluate(X, Y, C, GROUPS)
LOOKS = {g: X[[i for i, v in enumerate(Y) if v == g][0]] for g in ("dojka", "kolon")}


def _classifier(db):
    payload = OC.payload_of(MODEL, RESULTS, {"created_at": "2026-12-02T18:00:00", "photos": len(Y)})
    assert set(payload["enabled"]) == {"dojka", "kolon"}
    OC.write_classifier(OC.classifier_path(db), payload)
    return payload


class Stand:
    """Stand-in for organ_check.Embedder: a photo whose name says 'kolon' or 'dojka' looks like that organ."""

    def __init__(self):
        self.calls = 0

    def embed_files(self, paths):
        self.calls += len(paths)
        out = []
        for p in paths:
            name = Path(p).name
            out.append(LOOKS["kolon"] if "kolon" in name else LOOKS["dojka"] if "dojka" in name else None)
        return out


def _index(path: Path, rows: list[dict]):
    conn = sqlite3.connect(str(path))
    conn.executescript(P.PHOTO_SCHEMA)
    P.add_v59_columns(conn)
    for r in rows:
        r = {"size": 100, "mtime": 1.0, "keys": "", "guess": 0, "state": "ok", "status": "filed", "source": "ime",
             "filed": None, "suggest": None, "capture": NOW - 3600, "burst": 0, **r}
        conn.execute("INSERT INTO photo_file (rel, size, mtime, keys, guess, state, status, source, filed, suggest, "
                     "capture, burst) VALUES (:rel, :size, :mtime, :keys, :guess, :state, :status, :source, :filed, "
                     ":suggest, :capture, :burst)", r)
    conn.commit()
    return conn


def _cols(conn) -> dict:
    return {rel: (w, why) for rel, w, why in conn.execute("SELECT rel, organ_warn, organ_reason FROM photo_file")}


ROWS = [
    {"rel": "1-26/1-26_1_01_kolon.jpg", "filed": "1/2026"},            # breast case, looks like colon: warned
    {"rel": "1-26/1-26_1_02_dojka.jpg", "filed": "1/2026"},            # breast case, looks like breast
    {"rel": "3-26/3-26_1_01_kolon.jpg", "filed": "3/2026"},            # colon case, looks like colon
    {"rel": "kamera/IMG_9_kolon.jpg", "status": "predlog", "suggest": "1/2026", "source": "vreme", "burst": 4},
    {"rel": "1-26/1-26_1_03_kolon.jpg", "filed": "1/2026"},            # a person decided: never checked
    {"rel": "1-26/1-26_1_04_kolon.mp4", "filed": "1/2026"},            # a video
    {"rel": "1-26/1-26_1_05_kolon.jpg", "filed": "1/2026", "capture": NOW - 50 * 86400},   # too old
    {"rel": "5-26/5-26_1_01_kolon.jpg", "filed": "5/2026"},            # a case not in the database
    {"rel": "kamera/IMG_8_kolon.jpg", "status": "none"},               # no case at all
]


def test_warning_text_is_serbian_and_names_the_look_alike():
    assert OC.warning_text(GROUPS, "dojka", "kolon") == \
        "Ne liči na fotografiju dojke, proveriti (više liči na: debelo crevo i rektum)"
    assert OC.warning_text(GROUPS, "jetra", OC.OTHER) == "Ne liči na fotografiju jetre, proveriti"


def test_switch_is_on_until_the_administrator_turns_it_off(db):
    assert OC.warnings_enabled(db.conn)
    OC.set_warnings_enabled(db.conn, False)
    assert not OC.warnings_enabled(db.conn) and db.setting(OC.ENABLED_KEY) == "0"
    OC.set_warnings_enabled(db.conn, True)
    assert OC.warnings_enabled(db.conn)


def test_check_warns_only_filed_or_offered_photos_of_switched_on_groups(db, tmp_path):
    _case(db, "1/26", BREAST)
    _case(db, "3/26", COLON)
    _classifier(db)
    conn = _index(tmp_path / "fotografije.db", ROWS)
    S.decide(db.conn, ["1-26/1-26_1_03_kolon.jpg"], S.CONFIRMED, "1/26", "dr")
    stand, cache = Stand(), OC.EmbeddingCache(tmp_path / "organi.db")
    decided = S.decisions(db.conn)
    res = OC.check_index(conn, db.conn, db.path, None, str(tmp_path / "foto"), decided, now=NOW,
                         embedder_factory=lambda: stand, cache=cache, state=OC._CheckState())
    assert (res.off, res.checked, res.warned, res.embedded, res.waiting) == ("", 4, 2, 4, 0)
    cols = _cols(conn)
    warn = "Ne liči na fotografiju dojke, proveriti (više liči na: debelo crevo i rektum)"
    assert cols["1-26/1-26_1_01_kolon.jpg"] == (1, warn)
    assert cols["kamera/IMG_9_kolon.jpg"] == (1, warn)
    assert cols["1-26/1-26_1_02_dojka.jpg"] == (0, None) and cols["3-26/3-26_1_01_kolon.jpg"] == (0, None)
    for rel in ("1-26/1-26_1_03_kolon.jpg", "1-26/1-26_1_04_kolon.mp4", "1-26/1-26_1_05_kolon.jpg",
                "5-26/5-26_1_01_kolon.jpg", "kamera/IMG_8_kolon.jpg"):
        assert cols[rel] == (None, None), rel
    # the list for „Predlozi”: one settings row, photo paths and case numbers only (no names, no patient data)
    doc = json.loads(db.setting(OC.WARN_KEY))
    assert [r["rel"] for r in doc["rows"]] == ["1-26/1-26_1_01_kolon.jpg", "kamera/IMG_9_kolon.jpg"]
    assert {k for r in doc["rows"] for k in r} == {"rel", "taken", "status", "case", "own", "best", "reason", "burst"}
    shown = OC.warnings(db.conn, NOW)
    assert [(w["rel"], w["status"], w["filed"], w["suggest"]) for w in shown] == [
        ("1-26/1-26_1_01_kolon.jpg", OC.WARN_STATUS, "1/2026", ""),
        ("kamera/IMG_9_kolon.jpg", "predlog", "", "1/2026")]
    assert shown[0]["organ"] == warn and shown[1]["burst"] == 4
    # the next pass takes the vectors from the cache: nothing is embedded again, the list is not rewritten
    again = OC.check_index(conn, db.conn, db.path, None, str(tmp_path / "foto"), decided, now=NOW,
                           embedder_factory=lambda: stand, cache=cache, state=OC._CheckState())
    assert (again.embedded, again.warned, stand.calls) == (0, 2, 4)
    assert not OC.publish_warnings(db.conn, None, [r for r in doc["rows"]])
    cache.close()
    conn.close()


def test_a_decision_on_another_pc_ends_the_warning_and_is_never_undone(db, tmp_path):
    _case(db, "1/26", BREAST)
    _classifier(db)
    conn = _index(tmp_path / "fotografije.db", ROWS[:1])
    cache, state = OC.EmbeddingCache(tmp_path / "organi.db"), OC._CheckState()
    run = lambda: OC.check_index(conn, db.conn, db.path, None, str(tmp_path), S.decisions(db.conn), now=NOW,
                                 embedder_factory=Stand, cache=cache, state=state)
    assert run().warned == 1 and len(OC.warnings(db.conn, NOW)) == 1
    # Potvrdi slučaj at the Makroskop: hidden at once, before the indexing PC's next pass
    S.decide(db.conn, ["1-26/1-26_1_01_kolon.jpg"], S.CONFIRMED, "1/26", "dr")
    assert OC.warnings(db.conn, NOW) == []
    res = run()                                   # the indexing PC's pass: the decided photo is not checked
    assert res.checked == 0 and _cols(conn)["1-26/1-26_1_01_kolon.jpg"] == (None, None)
    assert db.setting(OC.WARN_KEY) == ""
    assert S.decisions(db.conn) == {"1-26/1-26_1_01_kolon.jpg": ("confirmed", (CaseKey(1, 2026),))}
    cache.close()
    conn.close()


def test_check_is_off_without_switch_classifier_or_groups_and_clears_old_warnings(db, tmp_path):
    _case(db, "1/26", BREAST)
    payload = _classifier(db)
    conn = _index(tmp_path / "fotografije.db", ROWS[:1])
    cache = OC.EmbeddingCache(tmp_path / "organi.db")

    def run(**kw):
        return OC.check_index(conn, db.conn, db.path, 7, str(tmp_path), {}, now=NOW, embedder_factory=Stand,
                              cache=cache, state=OC._CheckState(), **kw)
    assert run().warned == 1 and json.loads(db.setting(OC.warn_key(7)))["rows"][0]["rel"] == "7:1-26/1-26_1_01_kolon.jpg"
    OC.set_warnings_enabled(db.conn, False)
    assert OC.warnings(db.conn, NOW) == []                     # off: nothing shown, at once, on every PC
    assert run().off == "isključena"
    assert _cols(conn)["1-26/1-26_1_01_kolon.jpg"] == (None, None) and db.setting(OC.warn_key(7)) == ""
    OC.set_warnings_enabled(db.conn, True)
    again = run(budget=0.0)                                      # cached from the first run: no time needed
    assert (again.embedded, again.waiting, again.warned) == (0, 0, 1)
    payload["enabled"] = []
    OC.write_classifier(OC.classifier_path(db), payload)
    assert run().off == "nijedna grupa nije uključena"
    OC.classifier_path(db).unlink()
    assert run().off == "nema klasifikatora"
    cache.close()
    conn.close()


def test_without_the_onnx_file_the_check_is_silently_off(db, tmp_path, monkeypatch):
    _case(db, "1/26", BREAST)
    _classifier(db)
    conn = _index(tmp_path / "fotografije.db", ROWS[:1])
    monkeypatch.setattr(OC, "model_ready", lambda *a, **k: (False, "nema"))
    res = OC.check_index(conn, db.conn, db.path, None, str(tmp_path), {}, now=NOW, state=OC._CheckState())
    assert res.off == "nema modela na ovom računaru" and res.checked == 0
    conn.close()


def test_time_budget_leaves_the_rest_for_the_next_pass(db, tmp_path):
    _case(db, "1/26", BREAST)
    _classifier(db)
    rows = [{"rel": f"1-26/1-26_1_{i:02d}_kolon.jpg", "filed": "1/2026", "capture": NOW - 3600 - i}
            for i in range(1, 21)]
    conn = _index(tmp_path / "fotografije.db", rows)
    cache, stand = OC.EmbeddingCache(tmp_path / "organi.db"), Stand()
    res = OC.check_index(conn, db.conn, db.path, None, str(tmp_path), {}, now=NOW, budget=0.0,
                         embedder_factory=lambda: stand, cache=cache, state=OC._CheckState())
    assert (res.embedded, res.checked, res.waiting, stand.calls) == (0, 0, 20, 0)
    stop = iter([False, False, True])
    res = OC.check_index(conn, db.conn, db.path, None, str(tmp_path), {}, now=NOW, stop=lambda: next(stop),
                         embedder_factory=lambda: stand, cache=cache, state=OC._CheckState())
    assert res.embedded == 2 * OC.BATCH and res.waiting == 20 - 2 * OC.BATCH and res.warned == 2 * OC.BATCH
    res = OC.check_index(conn, db.conn, db.path, None, str(tmp_path), {}, now=NOW,
                         embedder_factory=lambda: stand, cache=cache, state=OC._CheckState())
    assert (res.embedded, res.checked, res.warned, res.waiting) == (20 - 2 * OC.BATCH, 20, 20, 0)
    cache.close()
    conn.close()


# ---------------------------------------------------------------- the whole way: index pass, photo tab, Predlozi
def _jpeg(path: Path):
    from PySide6.QtGui import QColor, QImage
    path.parent.mkdir(parents=True, exist_ok=True)
    img = QImage(320, 240, QImage.Format_RGB32)
    img.fill(QColor(150, 90, 80))
    assert img.save(str(path), "JPG", 90)
    return path


def test_indexing_pass_warns_and_both_places_show_it(qapp, db, tmp_path):
    from sinoptik.ui import theme
    from sinoptik.ui.photo_suggestions import SuggestionsWidget, describe
    from sinoptik.ui.photos import PhotoPanel
    _case(db, "1/26", BREAST)
    _classifier(db)
    root = tmp_path / "Makroskopija"
    _jpeg(root / "1-26" / "1-26_1_01_kolon.jpg")
    _jpeg(root / "1-26" / "1-26_1_02_dojka.jpg")
    P.use_shared_db(db)
    P.FolderIndex.organ_embedder = Stand
    try:
        P.FolderIndex._by_root.clear()
        idx = P.FolderIndex.for_root(root)
        idx.build()
        assert idx.organ_info is not None and (idx.organ_info.checked, idx.organ_info.warned) == (2, 1)
        warn = "Ne liči na fotografiju dojke, proveriti (više liči na: debelo crevo i rektum)"
        folder, photos = P.find_photos(root, "1/26")
        assert {p.path.name: p.organ for p in photos} == {"1-26_1_01_kolon.jpg": warn, "1-26_1_02_dojka.jpg": ""}
        # the case's „Fotografije” tab: red, with the warning under the photo
        panel = PhotoPanel()
        panel.root, panel.case_number = str(root), "1/26"
        panel._on_listed(panel._token, folder, [(p, "") for p in photos])
        texts = {panel.view.item(i).text(): panel.view.item(i) for i in range(panel.view.count())}
        red = [t for t in texts if warn in t]
        assert len(red) == 1 and texts[red[0]].data(theme.TONE_ROLE) == "alarm"
        assert all(texts[t].data(theme.TONE_ROLE) is None for t in texts if t not in red)
        assert "1 ne liči na organ ovog slučaja" in panel.head.text()
        # „Predlozi”: a row of its own, red; Potvrdi slučaj keeps the photo in its case and ends the warning
        w = SuggestionsWidget(str(root), db)
        assert [r["rel"] for r in w.rows] == ["1-26/1-26_1_01_kolon.jpg"]
        assert describe(w.rows[0]).startswith("PROVERITI ORGAN – sada pod 1/26") and warn in w.list.item(0).text()
        assert w.list.item(0).data(theme.TONE_ROLE) == "alarm"
        assert "ne liči na organ svog slučaja" in w.head.text()
        w.list.item(0).setSelected(True)
        assert w.b_ok.isEnabled() and w.b_ok.text() == "Potvrdi slučaj"
        assert SuggestionsWidget(str(root), db, target="1/26").rows == []          # „Dodaj ovom slučaju”
        S.set_required(db.conn, True)
        assert SuggestionsWidget(str(root), db, duty=True).rows == []              # the duty does not count it
        S.set_required(db.conn, False)
        w.confirm()
        assert w.list.count() == 0
        assert S.decisions(db.conn) == {"1-26/1-26_1_01_kolon.jpg": ("confirmed", (CaseKey(1, 2026),))}
        idx.reload()
        assert all(p.organ == "" for p in P.find_photos(root, "1/26")[1])         # never moved, warning gone
        assert len(P.find_photos(root, "1/26")[1]) == 2
        idx.build()
        assert idx.organ_info.checked == 1 and idx.organ_info.warned == 0
    finally:
        P.FolderIndex.organ_embedder = None
        P.use_shared_db(None)
        P.FolderIndex._by_root.clear()


def test_index_copy_carries_the_warning_to_other_pcs(db, tmp_path):
    """photo_file goes to every PC as the published index copy; the two new columns are part of it."""
    from sinoptik import indexshare
    conn = _index(tmp_path / "fotografije.db", ROWS[:1])
    before = indexshare.content_hash(conn, indexshare.PHOTOS)
    with conn:
        conn.execute("UPDATE photo_file SET organ_warn = 1, organ_reason = 'x'")
    assert indexshare.content_hash(conn, indexshare.PHOTOS) != before
    conn.close()


def test_window_has_the_switch_and_says_warnings_are_shown(qapp, db):
    from sinoptik.ui.organ_check import INTRO, OrganCheckDialog
    admin = db.users.create("admin", "Admin", "admin", "lozinka-1234", must_change=False)
    assert "još ne prikazuje" not in INTRO and "Predlozima fotografija" in INTRO
    dlg = OrganCheckDialog(db, admin)
    assert dlg.warn_box.isChecked()
    dlg.warn_box.setChecked(False)
    assert not OC.warnings_enabled(db.conn) and "isključena" in dlg.state.text()
    dlg.warn_box.setChecked(True)
    assert OC.warnings_enabled(db.conn)
    dlg.close()


def test_new_columns_are_added_to_an_older_index_file(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "staro.db"))
    conn.executescript(P.PHOTO_SCHEMA)
    have = {r[1] for r in conn.execute("PRAGMA table_info(photo_file)")}
    assert "organ_warn" not in have
    P.add_v59_columns(conn)
    have = {r[1] for r in conn.execute("PRAGMA table_info(photo_file)")}
    assert {"organ_warn", "organ_reason"} <= have
    conn.close()
