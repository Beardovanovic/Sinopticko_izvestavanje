"""v0.51: dictation learns each user's voice (Bojan, 27 Nov 2026). Capture (FLAC, encrypted, random names), labels
from the signed text and from „Treniraj naš model”, a stable per-user test set, learning without training (words for
the prompt, corrections), the per-user model packages between the strong machine and the dictation PCs, and the
windows: „Reprodukuj” next to „Diktiraj”, the training window, the Administrator's „Učenje diktata…”."""
import os
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import dictation as d  # noqa: E402
from sinoptik import dictation_learn as L  # noqa: E402
from sinoptik import dictation_models as M  # noqa: E402
from sinoptik.auth import ui_visible  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SIGNED = ("Preparat fiksiran u formalinu, dimenzija 25 × 6 × 4 cm. Na preseku tumor sivobele boje, čvrste "
          "konzistencije. Izolovano 14 limfnih čvorova.")
RAW = "Preparat fiksiran u formalinu dimenzija 25 puta 6 puta 4 cm. Na preseku tumor sivobele boje čvrste konzistencije."
SEGS = [[0.0, 4.0, "Preparat fiksiran u formalinu dimenzija 25 puta 6 puta 4 cm."],
        [4.0, 8.0, "Na preseku tumor sivobele boje čvrste konzistencije."]]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "local_dir", lambda: tmp_path / "lokalno")
    d.set_user_context(None)
    yield
    d.set_user_context(None)


@pytest.fixture
def db(tmp_path, protocols):
    return CaseDB(tmp_path / "srv" / "sinoptik.db", protocols)


def _users(db):
    def mk(name, role, **kw):
        return db.users.create(name, name.title(), role, "lozinka-1234", must_change=False, **kw)
    return {"admin": mk("admin", "admin"), "pat": mk("pat", "pathologist"), "pat2": mk("pat2", "pathologist"),
            "rez": mk("rez", "resident"), "teh": mk("teh", "technician", lab="histo")}


def _audio(seconds=8.0):
    t = np.linspace(0, seconds, int(seconds * L.SAMPLE_RATE), dtype="float32")
    return (0.2 * np.sin(2 * np.pi * 220 * t)).astype("float32")


def _clip(db, user="pat", case_id=None, raw=RAW, segs=SEGS, seconds=8.0):
    return L.save_clip(db, user, "gross_description", _audio(seconds), raw, raw, segs, "whisper-large-v3", case_id)


def _case(db, protocols, user, text=SIGNED, status="final", number="100/26"):
    p = protocols["nt_colon_bx"]
    return db.save(None, {"case_number": number, "patient_id": "P1", "pathologist": ""}, p,
                   {"gross_description": text}, "x", status, user=user)


# ---------------------------------------------------------------- schema, capture, encryption
def test_schema_14_has_the_learning_tables(db):
    assert SCHEMA_VERSION == 14
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"dictation_clips", "dictation_rounds", "dictation_models", "dictation_words", "dictation_subs"} <= names


def test_clip_is_flac_encrypted_with_a_random_name(db):
    cid = _clip(db)
    c = L.clip(db.conn, cid)
    files = list((db.path.parent / L.AUDIO_DIR).rglob("*.snd"))
    assert len(files) == 1 and files[0].stem == c.token and len(c.token) == 32
    blob = files[0].read_bytes()
    assert blob.startswith(L.FILE_MAGIC) and b"fLaC" not in blob          # nothing readable without the key
    audio = L.load_audio(db, c)
    assert abs(len(audio) - 8 * L.SAMPLE_RATE) < 10 and np.abs(audio - _audio()).max() < 1e-3
    assert c.seconds == pytest.approx(8.0) and c.raw_text == RAW and c.segments[0][0] == 0.0
    # FLAC of speech-like audio: far smaller than 16-bit PCM (256 kbit/s)
    assert len(L.encode_flac(_audio())) < 8 * L.SAMPLE_RATE * 2


def test_another_key_cannot_read_the_audio(db):
    cid = _clip(db)
    c = L.clip(db.conn, cid)
    blob = L.clip_path(L.audio_dir(db), c.token).read_bytes()
    with pytest.raises(Exception):
        L.decrypt(b"x" * 32, blob, c.token)


def test_recording_off_keeps_nothing(db):
    L.set_recording(db.conn, False)
    assert _clip(db) is None
    assert db.conn.execute("SELECT COUNT(*) FROM dictation_clips").fetchone()[0] == 0
    assert not L.notice_needed(db.conn, "pat")


def test_unreachable_server_folder_waits_on_this_pc(db, tmp_path):
    (tmp_path / "zauzeto").write_text("fajl, ne folder")          # the server folder cannot be written
    L.set_folders(db, str(tmp_path / "zauzeto" / "diktati"), None)
    cid = _clip(db)
    assert L.clip(db.conn, cid).audio == "local"
    L.set_folders(db, None, None)
    assert L.flush_local(db) == 1 and L.clip(db.conn, cid).audio == "ok"
    assert L.load_audio(db, L.clip(db.conn, cid)) is not None


# ---------------------------------------------------------------- labels and the test set
def test_signing_labels_the_clips_of_the_case(db, protocols):
    u = _users(db)
    cid = _case(db, protocols, u["pat"], status="draft")
    clip_id = _clip(db, case_id=cid)
    assert L.clip(db.conn, clip_id).role is None                         # not signed yet: no label
    db.save(cid, {"case_number": "100/26", "patient_id": "P1", "pathologist": ""}, protocols["nt_colon_bx"],
            {"gross_description": SIGNED}, "x", "final", user=u["pat"])
    c = L.clip(db.conn, clip_id)
    assert c.signed_text == SIGNED and c.role == "test"                  # first 15 minutes go to the test set
    ref, kind = L.reference(c)
    assert kind == "signed" and "Izolovano" not in ref                    # only the dictated part of the field


def test_attach_links_clips_made_before_the_first_save(db, protocols):
    u = _users(db)
    clip_id = _clip(db)
    cid = _case(db, protocols, u["pat"], status="draft")
    L.attach(db.conn, [clip_id], cid)
    assert L.clip(db.conn, clip_id).case_id == cid


def test_test_set_is_stable_and_capped(db, monkeypatch):
    monkeypatch.setattr(L, "TEST_START_SECONDS", 20)
    monkeypatch.setattr(L, "TEST_MAX_SECONDS", 60)
    roles = []
    for _ in range(12):
        cid = _clip(db)
        L.save_exact(db.conn, cid, RAW, "pat")
        roles.append(L.clip(db.conn, cid).role)
    s = L.seconds_by_role(db.conn, "pat")
    assert s["test"] <= 60 and roles[:3] == ["test", "test", "test"] and "train" in roles
    before = [L.clip(db.conn, i).role for i in range(1, 13)]
    L.save_exact(db.conn, 1, RAW + " ispravka", "pat")                     # a new label never moves a clip
    assert [L.clip(db.conn, i).role for i in range(1, 13)] == before


def test_exact_text_only_for_the_own_clip(db):
    cid = _clip(db, user="pat")
    with pytest.raises(PermissionError):
        L.save_exact(db.conn, cid, "tekst", "pat2")
    with pytest.raises(ValueError):
        L.save_exact(db.conn, cid, "  ", "pat")


def test_passages_keep_only_segments_that_match(db):
    raw = "Preparat fiksiran u formalinu dimenzija 25 puta 6 puta 4 cm. Ovo nije u izveštaju uopšte nikako."
    segs = [SEGS[0], [4.0, 8.0, "Ovo nije u izveštaju uopšte nikako."]]
    c = L.clip(db.conn, _clip(db, raw=raw, segs=segs))
    c.signed_text = SIGNED
    ps = L.passages(c)
    assert len(ps) == 1 and ps[0].end == 4.0 and ps[0].text.startswith("Preparat fiksiran u formalinu, dimenzija 25 ×")
    c.exact_text = "Preparat fiksiran u formalinu, dimenzija 25 × 6 × 4 cm. Ovo nije u izveštaju uopšte nikako."
    ps = L.passages(c)
    assert len(ps) == 1 and (ps[0].start, ps[0].end) == (0.0, 8.0)        # exact: both segments, merged


# ---------------------------------------------------------------- learning without training
def test_corrections_are_learned_per_user_and_applied(db):
    for _ in range(3):
        cid = _clip(db, raw="Mezorektum očuvan, seroza glatka.", segs=[])
        L.save_exact(db.conn, cid, "Mezorektum očuvan, subseroza glatka.", "pat")
    f = L.fixes(db.conn, "pat")
    assert [(x["wrong"], x["right"]) for x in f] == [("seroza", "subseroza")]
    assert L.fixes(db.conn, "pat2") == []                                 # never from someone else's dictations
    assert L.apply_fixes("Seroza glatka, seroza.", f) == "Subseroza glatka, subseroza."
    L.set_fix_enabled(db.conn, "pat", "seroza", False)
    assert L.fixes(db.conn, "pat") == [] and L.fixes(db.conn, "pat", include_off=True)[0]["enabled"] is False


def test_a_word_that_is_usually_right_is_not_corrected(db):
    for exact in ("seroza glatka", "seroza glatka", "seroza glatka", "subseroza glatka", "subseroza glatka",
                  "subseroza glatka"):
        L.save_exact(db.conn, _clip(db, raw="seroza glatka", segs=[]), exact, "pat")
    assert L.fixes(db.conn, "pat") == []                                  # 3 of 6: not 80 %


def test_signed_words_go_into_the_users_prompt(db):
    for _ in range(3):
        L.save_exact(db.conn, _clip(db, raw="tumor u mezorektumu", segs=[]), "tumor u mezorektumu, anastomoza", "pat")
    ctx = L.user_context(db.conn, "pat")
    assert "anastomoza" in ctx.terms and "mezorektumu" in ctx.terms
    d.set_user_context(ctx)
    assert "anastomoza" in d.load_prompt(Path("/nema")) and len(d.load_prompt(Path("/nema"))) <= d.PROMPT_MAX_CHARS + 2


def test_session_keeps_whispers_raw_text_and_shows_the_corrected(db):
    d.set_user_context(L.UserContext("pat", (), ({"wrong": "seroza", "right": "subseroza"},)))

    class FakeModels:
        ready = __import__("threading").Event()
        error = None

        def transcribe_segments(self, audio, prompt):
            return "seroza glatka", [[0.0, 1.0, "seroza glatka"]]
    FakeModels.ready.set()
    out = []
    s = d.Session(FakeModels(), lambda t: None, out.append, out.append, prompt="")
    s._chunks = [_audio(1.0)]
    s._final()
    assert out == ["subseroza glatka"] and s.raw_text == "seroza glatka" and s.segments
    assert s.final_audio is not None


# ---------------------------------------------------------------- schedule and warnings
def test_round_is_due_on_the_interval_or_by_hand(db):
    assert L.interval_days(db.conn) == 14
    assert not L.due(db.conn)                                            # nothing to train yet
    db.set_setting(L.S_LAST, (datetime.now() - timedelta(days=3)).isoformat(timespec="seconds"))
    assert not L.due(db.conn)
    L.set_interval(db.conn, 1)
    assert L.due(db.conn)
    L.set_interval(db.conn, 14)
    L.request_round(db.conn, "admin")
    assert L.due(db.conn) and L.requested(db.conn).endswith("|admin")
    with pytest.raises(ValueError):
        L.set_interval(db.conn, 5)


def test_admin_sees_how_much_audio_waits_when_training_is_late(db):
    cid = _clip(db)
    L.save_exact(db.conn, cid, RAW, "pat")
    assert L.overdue_warning(db.conn) is None or L.clip(db.conn, cid).role == "test"
    _clip(db)                                                            # unsigned: waits
    db.set_setting(L.S_LAST, (datetime.now() - timedelta(days=20)).isoformat(timespec="seconds"))
    w = L.overdue_warning(db.conn)
    assert w and "kasni" in w and " h snimaka" in w
    row = {r["username"]: r for r in L.waiting(db.conn)}["pat"]
    assert row["waiting_h"] > 0 and row["stored_mb"] > 0 and row["version"] is None


def test_discarded_case_takes_its_audio_with_it(db):
    cid = _clip(db)
    path = L.clip_path(L.audio_dir(db), L.clip(db.conn, cid).token)
    assert path.is_file() and L.discard(db, [cid]) == 1 and not path.exists()
    assert L.clip(db.conn, cid) is None


def test_delete_audio_never_touches_the_test_set(db):
    a, b = _clip(db), _clip(db)
    db.conn.execute("UPDATE dictation_clips SET role='test' WHERE id=?", (a,))
    db.conn.execute("UPDATE dictation_clips SET role='train' WHERE id=?", (b,))
    assert L.delete_audio(db, [a, b]) == 1
    assert L.clip(db.conn, a).audio == "ok" and L.clip(db.conn, b).audio == "deleted"
    assert L.clip(db.conn, b).raw_text == RAW                             # the text pair stays


# ---------------------------------------------------------------- packages: strong machine -> dictation PCs
def _model(tmp_path, tag="a"):
    src = tmp_path / f"ct2-{tag}"
    src.mkdir()
    (src / "model.bin").write_bytes(b"weights-" + tag.encode())
    (src / "config.json").write_text("{}")
    ad = tmp_path / f"adapter-{tag}"
    ad.mkdir()
    (ad / "adapter_model.safetensors").write_bytes(b"lora")
    return src, ad


def test_package_reaches_the_dictation_pc_and_rolls_back(tmp_path):
    root = tmp_path / "diktat_modeli"
    for v, tag in ((1, "a"), (2, "b")):
        M.write_package(root, "pat", v, *_model(tmp_path, tag), info={"wer": 0.1 * v})
        M.adopt(root, "pat", v)
    assert M.current(root, "pat") == {**M.current(root, "pat"), "version": 2, "previous": 1}
    assert M.needs_copy(root, "pat")
    path, msg = M.sync(root, "pat")
    assert path and (path / "model.bin").read_bytes() == b"weights-b" and "v2" in msg
    assert not (path.parent / "adapter").exists()                         # the adapter stays on the server
    assert not M.needs_copy(root, "pat") and M.local_model("pat") == path
    assert M.sync(root, "pat2") == (None, "")                             # the base model for a new user
    M.rollback(root, "pat")
    path, _ = M.sync(root, "pat")
    assert (path / "model.bin").read_bytes() == b"weights-a"
    with pytest.raises(M.PackageError):
        M.rollback(root, "pat")                                           # only one step back


def test_old_versions_are_removed_but_the_previous_is_kept(tmp_path):
    root = tmp_path / "m"
    for v in (1, 2, 3):
        M.write_package(root, "pat", v, *_model(tmp_path, str(v)))
        M.adopt(root, "pat", v)
    assert sorted(p.name for p in (root / "pat").glob("v*")) == ["v0002", "v0003"]
    assert M.next_version(root, "pat") == 4


def test_a_damaged_package_is_refused(tmp_path):
    root = tmp_path / "m"
    M.write_package(root, "pat", 1, *_model(tmp_path))
    M.adopt(root, "pat", 1)
    (M.version_dir(root, "pat", 1) / "model" / "model.bin").write_bytes(b"broken")
    path, msg = M.sync(root, "pat")
    assert path is None and "nije preuzet" in msg


def test_usb_export_and_import(tmp_path):
    root = tmp_path / "m"
    M.write_package(root, "pat", 1, *_model(tmp_path))
    M.adopt(root, "pat", 1)
    f = M.export_package(root, "pat", tmp_path / "usb" / "pat")
    assert f.suffix == M.PACKAGE_EXT
    m = M.import_package(f)
    assert m["username"] == "pat" and (M.local_model("pat") / "model.bin").read_bytes() == b"weights-a"
    assert M.sync(None, "pat")[0] == M.local_model("pat")                 # no server folder: the imported copy


def test_db_record_of_adopted_models(db, tmp_path):
    root = tmp_path / "m"
    for v in (1, 2):
        M.write_package(root, "pat", v, *_model(tmp_path, str(v)), info={"wer": 0.2 / v})
        M.adopt(root, "pat", v)
        M.record_adopted(db.conn, "pat", v, M.verify(M.version_dir(root, "pat", v)))
    st = dict(db.conn.execute("SELECT version, status FROM dictation_models WHERE username='pat'").fetchall())
    assert st == {1: "previous", 2: "current"}
    M.record_rollback(db.conn, "pat", M.rollback(root, "pat"))
    st = dict(db.conn.execute("SELECT version, status FROM dictation_models WHERE username='pat'").fetchall())
    assert st == {1: "current", 2: "retired"}


def test_dictation_uses_the_users_own_model(tmp_path):
    m = d.Models(root=tmp_path / "nema")
    own = tmp_path / "own"
    own.mkdir()
    (own / "model.bin").write_bytes(b"x")
    m.use_user_model(own, "lični model (pat)")
    assert m.final_path() == own and m.model_label() == "lični model (pat)"
    m.use_user_model(None)
    assert m.final_path() is None


# ---------------------------------------------------------------- windows
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_reprodukuj_is_right_of_diktiraj_and_plays_the_last_dictation(qapp, monkeypatch):
    from PySide6.QtWidgets import QPlainTextEdit
    from sinoptik.ui.dictation import DictationBar
    monkeypatch.setattr(DictationBar, "AUDIO_PROVIDER", None)
    played = []
    monkeypatch.setattr(d, "play", lambda a, rate=16000: played.append(len(a)) or 1.0)
    monkeypatch.setattr(d, "playing", lambda: True)
    monkeypatch.setattr(d, "stop_playback", lambda: played.append("stop"))
    bar = DictationBar(QPlainTextEdit(), status=d.Status(False, "nema modela"))
    lay = bar.layout()
    idx = [lay.indexOf(w) for w in (bar.button, bar.play_btn)]
    assert idx[1] == idx[0] + 1 and bar.play_btn.text() == "▶ Reprodukuj"
    assert not bar.play_btn.isEnabled()                                  # nothing dictated yet
    bar.last_audio = _audio(2.0)
    bar._sync_play()
    assert bar.play_btn.isEnabled()
    bar.toggle_play()
    assert played == [32000] and bar.play_btn.text() == "⏹ Zaustavi"
    bar.toggle_play()
    assert played[-1] == "stop" and bar.play_btn.text() == "▶ Reprodukuj"


def test_final_pass_is_handed_over_for_learning(qapp):
    from PySide6.QtWidgets import QPlainTextEdit
    from sinoptik.ui.dictation import DictationBar
    bar = DictationBar(QPlainTextEdit(), status=d.Status(False, "x"))
    got = []
    bar.captured.connect(got.append)

    class S:
        final_audio, raw_text, segments = _audio(1.0), "seroza", [[0, 1, "seroza"]]
    bar.session = S()
    bar._on_final("subseroza")
    assert got and got[0]["raw"] == "seroza" and got[0]["shown"] == "subseroza" and bar.last_audio is not None


def test_training_window_plays_and_saves_the_exact_text(qapp, db, monkeypatch):
    from sinoptik.ui.dictation_learning import TrainDialog
    u = _users(db)
    cid = _clip(db)
    _clip(db, user="pat2")
    played = []
    monkeypatch.setattr(d, "play", lambda a, rate=16000: played.append(len(a)) or 1.0)
    monkeypatch.setattr(d, "playing", lambda: True)
    monkeypatch.setattr(d, "stop_playback", lambda: None)
    dlg = TrainDialog(db, u["pat"])
    assert dlg.list.count() == 1                                         # only the user's own recordings
    assert dlg.play_btn.text() == "▶ Reprodukuj"
    dlg.toggle_play()
    assert played and dlg.play_btn.text() == "⏹ Zaustavi"
    dlg.edit.setPlainText("Tačno izgovoreno.")
    dlg.save()
    assert L.clip(db.conn, cid).exact_text == "Tačno izgovoreno." and dlg.list.count() == 0
    dlg.close()


def test_learning_settings_are_for_the_administrator_only(db):
    u = _users(db)
    assert ui_visible(u["admin"], "dictation_learning")
    assert not any(ui_visible(u[r], "dictation_learning") for r in ("pat", "rez", "teh"))
    assert all(ui_visible(u[r], "dictation_train") for r in ("admin", "pat", "rez", "teh"))


def test_settings_dialog_saves_and_requests_a_round(qapp, db, monkeypatch):
    from sinoptik.ui.dictation_learning import SettingsDialog
    u = _users(db)
    _clip(db)
    dlg = SettingsDialog(db, u["admin"])
    assert dlg.users.rowCount() == 1 and dlg.users.item(0, 0).text() == "pat"
    dlg.record.setChecked(False)
    dlg.interval.setCurrentIndex(dlg.interval.findData(7))
    dlg.save()
    assert not L.recording_enabled(db.conn) and L.interval_days(db.conn) == 7
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    dlg2 = SettingsDialog(db, u["admin"])
    dlg2.request()
    assert L.requested(db.conn).endswith("|admin")


def test_main_window_keeps_the_dictation_and_links_it_to_the_case(qapp, db, protocols, tmp_path, monkeypatch):
    import time
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    u = _users(db)
    w = MainWindow(protocols, db, u["pat"])
    w.settings = QSettings(str(tmp_path / "w.ini"), QSettings.IniFormat)
    try:
        assert not w.a_dict_learning.isVisible()
        w.form.dictationCaptured.emit("gross_description", {"audio": _audio(2.0), "raw": RAW, "shown": RAW,
                                                             "segments": SEGS, "model": "osnovni"})
        for _ in range(100):
            QApplication.processEvents()
            if db.conn.execute("SELECT COUNT(*) FROM dictation_clips").fetchone()[0]:
                break
            time.sleep(0.05)
        clip_id = db.conn.execute("SELECT id FROM dictation_clips").fetchone()[0]
        assert w._dict_pending == [clip_id] and not L.notice_needed(db.conn, "pat")
        w.f_case.setText("200/26")
        w.answers["gross_description"] = SIGNED
        assert w.save("draft")
        assert L.clip(db.conn, clip_id).case_id == w.case_id and w._dict_pending == []
        assert L.load_audio(db, L.clip(db.conn, clip_id)) is not None
        assert len(w.form.dictation_bars()) <= 1
    finally:
        w.dirty = False
        w.close()
        for f in w.findChildren(_ActivityFilter):
            qapp.removeEventFilter(f)


def test_admin_window_has_the_learning_settings(qapp, db, protocols, tmp_path):
    from PySide6.QtCore import QSettings
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    u = _users(db)
    w = MainWindow(protocols, db, u["admin"])
    w.settings = QSettings(str(tmp_path / "a.ini"), QSettings.IniFormat)
    try:
        assert w.a_dict_learning.isVisible() and w.a_dict_learning in w.settings_menu.actions()
    finally:
        w.dirty = False
        w.close()
        for f in w.findChildren(_ActivityFilter):
            qapp.removeEventFilter(f)
