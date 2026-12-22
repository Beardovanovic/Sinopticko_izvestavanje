"""Code review of 22 Dec 2026, fix group 2, third C: dictation guards.

C59  learned corrections never swap a side word, a negation or affirmation, a number, a unit or a grade or stage;
     pairs of that kind learned before are ignored; the user sees the corrections a dictation got and can undo one.
C62  a dictation still recording when its form goes away is stopped and the microphone released; one dictation
     lasts at most 10 minutes.
DA1  a recording not used for training is deleted after 30 days; a clip is marked deleted only when its file is gone.
DA2  the learning hook never blocks signing; one unreadable clip does not fail a training round; two user names
     that differ only in Serbian letters get different model folders; the model libraries stay offline.

Made-up data only (no patient, no real case number)."""
import os
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import dictation as d  # noqa: E402
from sinoptik import dictation_learn as L  # noqa: E402
from sinoptik import dictation_models as M  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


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


def _audio(seconds=2.0):
    t = np.linspace(0, seconds, int(seconds * L.SAMPLE_RATE), dtype="float32")
    return (0.2 * np.sin(2 * np.pi * 220 * t)).astype("float32")


def _signed_clip(db, case_id, raw, signed, user="ana"):
    cid = L.insert_clip(db.conn, L.new_token(), "ok", 1000, user, "gross_description", 20.0, raw, raw, [], "m",
                        case_id)
    with db.conn:
        L.on_signed(db.conn, case_id, {"gross_description": signed})
    return cid


# ---------------------------------------------------------------- C59
SIDE = [("Primljen je levi bubreg sa masnom kapsulom dimenzija 120 puta 60 puta 50 mm",
         "Primljen je desni bubreg sa masnom kapsulom dimenzija 120 puta 60 puta 50 mm"),
        ("Na preseku se vidi tumor u gornjem polu, levi nadbubreg je bez promena",
         "Na preseku se vidi tumor u gornjem polu, desni nadbubreg je bez promena"),
        ("Uz materijal je dostavljen i levi ureter dužine 40 mm", "Uz materijal je dostavljen i desni ureter dužine 40 mm")]
NEG = [("Resekciona margina nije zahvaćena tumorom", "Resekciona margina jeste zahvaćena tumorom"),
       ("Seroza nije zahvaćena", "Seroza jeste zahvaćena"), ("Kapsula nije probijena", "Kapsula jeste probijena")]


def test_c59_side_word_edits_are_never_learned(db):
    """The review's proof (dict_fix_check.py): three signed cases where the pathologist changed „levi” to „desni”
    used to make every later „levi” of that user „desni”."""
    for i, (raw, signed) in enumerate(SIDE, 1):
        _signed_clip(db, i, raw, signed)
    assert L.fixes(db.conn, "ana") == []
    t = "Primljen je levi jajnik sa jajovodom. Levi jajovod je dužine 60 mm."
    assert d.apply_user_fixes(t) == t
    assert not db.conn.execute("SELECT 1 FROM dictation_subs WHERE wrong='levi'").fetchone()


def test_c59_negation_edits_are_never_learned(db):
    for i, (raw, signed) in enumerate(NEG, 10):
        _signed_clip(db, i, raw, signed, "mila")
    assert L.fixes(db.conn, "mila") == []
    assert L.apply_fixes("Margina nije zahvaćena.", L.fixes(db.conn, "mila")) == "Margina nije zahvaćena."


def test_c59_ordinary_misheard_word_is_still_learned(db):
    for i in range(3):
        _signed_clip(db, 30 + i, "Seroza glatka sjajna", "Subseroza glatka sjajna", "vera")
    f = L.fixes(db.conn, "vera")
    assert [(x["wrong"], x["right"]) for x in f] == [("seroza", "subseroza")]


def test_c59_pairs_learned_before_the_rule_are_ignored(db):
    rows = [("levi", "desni"), ("nije", "jeste"), ("ne", "da"), ("bez", "sa"), ("negativan", "pozitivan"),
            ("dva", "tri"), ("cm", "mm"), ("milimetara", "centimetara"), ("ii", "iii"), ("pt2", "pt3"),
            ("gradus", "stadijum"), ("prvi", "drugi"), ("gornji", "donji"), ("prednji", "zadnji"),
            ("seroza", "subseroza")]
    with db.conn:
        for w, r in rows:
            db.conn.execute("INSERT INTO dictation_subs (username, wrong, right, n) VALUES ('stari', ?, ?, 5)", (w, r))
            db.conn.execute("INSERT INTO dictation_words (username, word, seen) VALUES ('stari', ?, 5)", (w,))
    f = L.fixes(db.conn, "stari")
    assert [(x["wrong"], x["right"]) for x in f] == [("seroza", "subseroza")]
    # even a list that still carries an old pair (a PC signed in before the update) never applies it
    old = [{"wrong": w, "right": r} for w, r in rows]
    assert L.apply_fixes("Levi jajnik, margina nije zahvaćena, 2 cm.", old) == "Levi jajnik, margina nije zahvaćena, 2 cm."


@pytest.mark.parametrize("word", ["levi", "Leva", "levo", "desnog", "desno", "gornji", "donjem", "prednja",
                                  "zadnjeg", "nije", "jeste", "ne", "da", "bez", "sa", "negativan", "Pozitivna",
                                  "nisu", "jedan", "cetiri", "četiri", "12", "3,5", "mm", "centimetara", "puta",
                                  "gradus", "G2", "pT3a", "ii", "IV", "stadijum", "prvi", "drugog", "treće"])
def test_c59_protected_words(word):
    assert L.protected(word)


@pytest.mark.parametrize("word", ["seroza", "subseroza", "tumor", "kapsula", "jajnik", "mukozni", "polip",
                                  "sluznica", "masno", "tkivo"])
def test_c59_ordinary_words_are_not_protected(word):
    assert not L.protected(word)


def test_c59_applied_corrections_are_reported_with_positions():
    text, applied = L.apply_fixes_detailed("Seroza glatka, a seroza sjajna.", [{"wrong": "seroza", "right": "subseroza"}])
    assert text == "Subseroza glatka, a subseroza sjajna."
    assert [(a["original"], a["replacement"]) for a in applied] == [("Seroza", "Subseroza"), ("seroza", "subseroza")]
    assert all(text[a["start"]:a["end"]] == a["replacement"] for a in applied)


# ---------------------------------------------------------------- Qt: the bar
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


class FakeModels:
    def __init__(self):
        import threading
        self.ready = threading.Event()
        self.ready.set()
        self.error = None

    def start(self):
        pass


class ManualSession:
    last = None

    def __init__(self, models, on_live, on_final, on_error):
        self.on_live, self.on_final, self.on_error = on_live, on_final, on_error
        self.started = self.stopped = self.cancelled = False
        self.applied_fixes = []
        self.too_long = False
        ManualSession.last = self

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def cancel(self):
        self.cancelled = True


def _bar(qapp, text=""):
    from PySide6.QtWidgets import QPlainTextEdit
    from sinoptik.ui.dictation import DictationBar
    edit = QPlainTextEdit()
    edit.setPlainText(text)
    edit.moveCursor(edit.textCursor().MoveOperation.End)
    return edit, DictationBar(edit, models=FakeModels(), session_factory=ManualSession, status=d.Status(True, "ok"))


def test_c59_bar_shows_corrections_and_undoes_one(qapp):
    edit, bar = _bar(qapp, "Preparat:")
    bar.start()
    s = ManualSession.last
    bar.stop()
    text, s.applied_fixes = L.apply_fixes_detailed("Seroza glatka, seroza sjajna.",
                                                   [{"wrong": "seroza", "right": "subseroza"}])
    s.on_final(text)
    qapp.processEvents()
    assert edit.toPlainText() == "Preparat: Subseroza glatka, subseroza sjajna."
    assert not bar.fixes_btn.isHidden() and bar.fixes_btn.text() == "✎ Ispravke (2)"
    assert len(bar.fixes_btn.menu().actions()) == 2
    # the user types before the corrected words: the correction still follows its word
    c = edit.textCursor()
    c.setPosition(0)
    edit.setTextCursor(c)
    edit.insertPlainText("Makroskopski. ")
    assert bar.undo_fix(bar.applied[1]) is True
    assert edit.toPlainText() == "Makroskopski. Preparat: Subseroza glatka, seroza sjajna."
    assert bar.fixes_btn.text() == "✎ Ispravke (1)"
    # a word the user already changed is left alone
    item = bar.applied[0]
    cur = item["cursor"]
    cur.insertText("Seroza")
    assert bar.undo_fix(item) is False and bar.fixes_btn.isHidden()
    assert "ručno" in bar.label.text()


def test_c59_bar_without_corrections_shows_no_button(qapp):
    edit, bar = _bar(qapp)
    bar.start()
    bar.stop()
    ManualSession.last.on_final("Tumor sivobele boje.")
    qapp.processEvents()
    assert bar.fixes_btn.isHidden() and bar.applied == []


def test_c62_abort_releases_microphone_and_ignores_final(qapp):
    edit, bar = _bar(qapp)
    bar.start()
    s = ManualSession.last
    s.on_live("Delimičan tekst")
    qapp.processEvents()
    bar.abort()
    assert s.cancelled and bar.state == "idle" and not bar.busy() and not edit.isReadOnly()
    s.on_final("Kasni konačni tekst")            # a final pass that was still running writes nothing
    qapp.processEvents()
    assert "Kasni" not in edit.toPlainText()


def test_c62_abort_while_transcribing(qapp):
    edit, bar = _bar(qapp)
    bar.start()
    s = ManualSession.last
    bar.stop()
    assert bar.state == "finishing" and bar.busy()
    bar.abort()
    assert bar.state == "idle" and not bar.busy()
    s.on_final("Kasno")
    qapp.processEvents()
    assert edit.toPlainText() == ""


def test_c62_deleted_bar_releases_the_session(qapp):
    from shiboken6 import delete
    edit, bar = _bar(qapp)
    bar.start()
    s = ManualSession.last
    delete(bar)
    assert s.cancelled
    s.on_final("posle brisanja")                 # no error, nothing written
    qapp.processEvents()


def test_c62_a_form_going_away_stops_its_dictation(qapp):
    """Another case opened: a form with a running dictation is not reused but goes away (form.reusable);
    its bar goes with it and stops the dictation, the microphone is released."""
    from shiboken6 import delete
    from PySide6.QtWidgets import QWidget
    form = QWidget()
    edit, bar = _bar(qapp)
    bar.setParent(form)
    bar.start()
    s = ManualSession.last
    assert bar.busy()
    delete(form)
    assert s.cancelled
    s.on_final("posle zatvaranja")               # no error, nothing written
    qapp.processEvents()


def test_c62_ten_minute_limit(qapp, monkeypatch):
    import time as _t
    edit, bar = _bar(qapp)
    assert d.MAX_SECONDS == 600
    bar.start()
    s = ManualSession.last
    assert bar._limit.isActive()
    bar._started_at = _t.monotonic() - d.MAX_SECONDS - 1
    bar._check_limit()
    assert s.stopped and bar.state == "finishing" and "10 minuta" in bar.label.text()
    assert not bar._limit.isActive()


def test_c62_session_keeps_at_most_ten_minutes_of_audio():
    s = d.Session(FakeModels(), lambda *_: None, lambda *_: None, lambda *_: None, prompt="p")
    s.max_seconds = 1.0
    s._recording.set()
    block = np.zeros((16000 * 3 // 4, 1), dtype="float32")
    for _ in range(3):
        s._callback(block, len(block), None, None)
    assert len(s.audio()) == 16000 and s.too_long


# ---------------------------------------------------------------- DA1
def test_da1_unused_recordings_go_after_30_days(db):
    old = (datetime.now() - timedelta(days=31)).isoformat(timespec="seconds")
    ids = {k: L.save_clip(db, "ana", "gross_description", _audio(), "tekst", case_id=None) for k in ("a", "b", "c", "d")}
    with db.conn:
        db.conn.execute("UPDATE dictation_clips SET created_at=? WHERE id IN (?,?,?)",
                        (old, ids["a"], ids["b"], ids["c"]))
        db.conn.execute("UPDATE dictation_clips SET role='test' WHERE id=?", (ids["b"],))
        db.conn.execute("UPDATE dictation_clips SET role='train' WHERE id=?", (ids["c"],))
    tokens = {k: L.clip(db.conn, v).token for k, v in ids.items()}
    assert L.expire_unused(db) == 2
    state = {k: L.clip(db.conn, v).audio for k, v in ids.items()}
    assert state == {"a": "deleted", "b": "ok", "c": "deleted", "d": "ok"}       # test set and the new one stay
    assert not L.clip_path(L.audio_dir(db), tokens["a"]).exists()
    assert L.clip_path(L.audio_dir(db), tokens["b"]).exists()
    assert "30 dana" in L.NOTICE and "Posle obuke snimak se briše" in L.NOTICE


def test_da1_clip_is_not_marked_deleted_while_its_file_stays(db, monkeypatch):
    cid = L.save_clip(db, "ana", "gross_description", _audio(), "tekst")
    with db.conn:
        db.conn.execute("UPDATE dictation_clips SET role='train' WHERE id=?", (cid,))
    real = Path.unlink

    def locked(self, *a, **kw):
        if self.suffix == ".snd":
            raise PermissionError("u upotrebi")
        return real(self, *a, **kw)
    monkeypatch.setattr(Path, "unlink", locked)
    assert L.delete_audio(db, [cid]) == 0 and L.clip(db.conn, cid).audio == "ok"
    monkeypatch.setattr(Path, "unlink", real)
    assert L.delete_audio(db, [cid]) == 1 and L.clip(db.conn, cid).audio == "deleted"


def test_da1_waiting_copy_of_a_deleted_clip_is_removed_at_sign_in(db, tmp_path):
    cid = L.save_clip(db, "ana", "gross_description", _audio(), "tekst")
    tok = L.clip(db.conn, cid).token
    waiting = L.clip_path(L.local_dir() / L.PENDING_DIR, tok)
    waiting.parent.mkdir(parents=True, exist_ok=True)
    waiting.write_bytes(b"x")
    with db.conn:
        db.conn.execute("UPDATE dictation_clips SET audio='deleted' WHERE id=?", (cid,))
    L.flush_local(db)
    assert not waiting.exists()


# ---------------------------------------------------------------- DA2
def test_da2_learning_error_never_blocks_signing(db, monkeypatch):
    cid = L.insert_clip(db.conn, L.new_token(), "ok", 10, "ana", "gross_description", 5.0, "a", "a", [], "m", 7)

    def boom(*_a, **_k):
        raise RuntimeError("učenje puklo")
    monkeypatch.setattr(L, "_labelled", boom)
    db.conn.execute("BEGIN")
    db.conn.execute("INSERT INTO settings (key, value) VALUES ('proba_potpisa', '1')")
    assert L.on_signed(db.conn, 7, {"gross_description": "Tekst"}) == 0
    db.conn.commit()
    assert db.conn.execute("SELECT value FROM settings WHERE key='proba_potpisa'").fetchone()[0] == "1"
    assert L.clip(db.conn, cid).signed_text is None           # the learning part was rolled back alone


def test_da2_model_folders_of_similar_names_differ():
    assert M.safe_name("mića") != M.safe_name("miša")
    assert M.safe_name("pat") == "pat" and M.safe_name("dr.ana_1") == "dr.ana_1"
    assert M.safe_name(M.DEPARTMENT) == M.DEPARTMENT


def test_da2_unreadable_clip_is_left_out_of_the_round(db, tmp_path):
    from sinoptik import dictation_train as T
    good = L.save_clip(db, "ana", "gross_description", _audio(), "tekst")
    bad = L.save_clip(db, "ana", "gross_description", _audio(), "tekst")
    L.clip_path(L.audio_dir(db), L.clip(db.conn, bad).token).write_bytes(b"SNDA1 pokvaren")
    p = T.UserPlan("ana", test=[T.Item(L.clip(db.conn, good), 0.0, 1.0, "tekst")],
                   train=[T.Item(L.clip(db.conn, bad), 0.0, 1.0, "tekst"), T.Item(L.clip(db.conn, good), 1.0, 2.0, "x")])
    log = []
    assert T.drop_unreadable(db, p, log.append) == [bad]
    assert [it.clip.id for it in p.train] == [good] and L.clip(db.conn, bad).audio == "missing"
    assert any("nije čitljiv" in line for line in log)


def test_da2_model_libraries_stay_offline(monkeypatch):
    for k in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
        monkeypatch.delenv(k, raising=False)
    d.no_internet()
    assert os.environ["HF_HUB_OFFLINE"] == "1" and os.environ["TRANSFORMERS_OFFLINE"] == "1"
