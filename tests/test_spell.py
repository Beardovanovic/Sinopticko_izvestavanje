"""P16 offline spell check: the core (word rules, our own lists, the department's list in the database, the checker
with its background loading, background lookups and the time limit of suggestions), the real dictionaries (sr-Latn
and en_US read by spylls), the window part (wavy underline only after the engine answered in its own thread, the
right-click menu, the two switches, „Rečnik odeljenja…”) and the hooks in the reporting window."""
import os
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import spell as S  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture()
def db(protocols, tmp_path):
    d = CaseDB(tmp_path / "c.db", protocols)
    d.users.create("admin", "Ana Admin", "admin", "lozinka-1234", title="dr", must_change=False)
    d.users.create("pat", "Petar Patolog", "pathologist", "lozinka-1234", title="dr", must_change=False)
    return d


class FakeDict:
    """A dictionary of a few words; records the thread of each lookup."""

    def __init__(self, good, suggestions=None, slow=0.0):
        self.good, self.suggestions, self.slow = set(good), suggestions or {}, slow
        self.threads = []

    def lookup(self, word):
        self.threads.append(threading.get_ident())
        return word in self.good

    def suggest(self, word):
        if self.slow:
            time.sleep(self.slow)
        return iter(self.suggestions.get(word, []))


def _checker(*dicts, protocols=None):
    it = iter(dicts)
    c = S.Checker(loader=lambda name: next(it, None), dictionaries=tuple(f"d{i}" for i in range(len(dicts))))
    c.start(protocols or {})
    assert c.wait(10)
    return c


# ---------------------------------------------------------------- word rules and our own lists
def test_what_is_never_flagged():
    found = [w for _, _, w in S.words("Tumor pT2 N0, HER2 3+, ER 90 %, CK7 i pTNM; Ki-67 je 20. "
                                      "Ćelije su atipične, d’Amico, McKee, x, тумор.")]
    assert found == ["Tumor", "je", "Ćelije", "su", "atipične"]
    assert S.checkable("karcinom") and not S.checkable("HER") and not S.checkable("a")
    text = "Karcinom dojke"
    assert [(s, n) for s, n, _ in S.words(text)] == [(0, 8), (9, 5)]


def test_own_lists_templates_medical_and_dictation(protocols, tmp_path):
    words = S.template_words(protocols)
    assert {"histološki", "invazivni", "margine"} & words and len(words) > 1000
    medical = S.file_words(S.DATA_DIR / S.MEDICAL_FILE)
    assert {"adenocarcinoma", "lamina", "propria"} <= medical
    f = tmp_path / "l.txt"
    f.write_text("# komentar\nmukoza, submukoza  # i ovo je komentar\n\n", encoding="utf-8")
    assert S.file_words(f) == {"mukoza", "submukoza"}
    assert S.file_words(tmp_path / "nema.txt") == set()
    assert S.dictation_words()                                    # dictation terms (diktiranje_recnik.txt is optional)


# ---------------------------------------------------------------- the department's list
def test_department_list_without_a_new_schema_number(db, tmp_path):
    assert SCHEMA_VERSION == 22
    conn = db.conn
    user = db.users.get("pat") if hasattr(db.users, "get") else None
    assert S.add_word(conn, "Mukoepidermoidni", user) is True
    assert S.add_word(conn, "mukoepidermoidni") is False          # one entry, whatever the case
    with pytest.raises(ValueError):
        S.add_word(conn, "dve reči")
    stamp = S.dept_stamp(conn)
    added, skipped = S.import_words(conn, ["Reč", "submukoza", "submukoza", "", "nije reč!?x y", 12], user)
    assert (added, skipped) == (2, 2)                              # „12” is a word to the list (digits are skipped)
    assert S.dept_stamp(conn) != stamp
    path = tmp_path / "r.xlsx"
    S.to_xlsx(path, conn)
    assert S.read_xlsx(path)[0] == "Reč"
    assert "Mukoepidermoidni" in S.read_xlsx(path)
    stamp = S.dept_stamp(conn)
    assert S.remove_words(conn, ["submukoza"]) == 1
    assert S.dept_stamp(conn) != stamp                             # a removal changes the stamp too
    rows = S.dept_words(conn)
    assert [r["folded"] for r in rows] == ["12", "mukoepidermoidni"]
    assert rows[1]["source"] == "rečnik" and rows[0]["source"] == "uvoz"


def test_master_switch_is_on_until_turned_off(db):
    assert S.enabled(db.conn)
    S.set_enabled(db.conn, False)
    assert not S.enabled(db.conn)
    S.set_enabled(db.conn, True)
    assert S.enabled(db.conn)


# ---------------------------------------------------------------- the checker
def test_checker_answers_none_until_loaded_then_uses_every_list(db):
    gate = threading.Event()

    def loader(name):
        gate.wait(10)
        return FakeDict({"tumor", "je"})
    c = S.Checker(loader=loader, dictionaries=("sr",))
    c.start({})
    assert c.known("tumor") is None and not c.ready             # still loading: nothing is underlined
    assert c.known("HER") is True                               # never flagged, no dictionary needed
    gate.set()
    assert c.wait(10) and c.active and c.load_seconds is not None
    assert c.known("tumor") is True and c.known("Tumor") is True  # the start of a sentence
    assert c.known("karcinmo") is False
    assert c.misspelled("Tumor je karcinmo.") == [(9, 8, "karcinmo")]
    S.add_word(db.conn, "karcinmo")
    assert c.refresh_department(db.conn) and not c.refresh_department(db.conn)   # reread only when it changed
    assert c.known("karcinmo") is True and c.known("Karcinmo") is True
    c.ignore("Polipp")
    assert c.known("polipp") is True
    c.learned("Novareč")
    assert c.cached("novareč") is True


def test_a_broken_or_missing_dictionary(db):
    def loader(name):
        if name == "bad":
            raise ValueError("pokvaren")
        return FakeDict({"dobro"}) if name == "good" else None
    c = S.Checker(loader=loader, dictionaries=("bad", "good", "none"))
    c.start({})
    assert c.wait(10) and c.active and len(c.dicts) == 1 and "pokvaren" in c.error
    empty = _checker(None)
    assert empty.ready and not empty.active                     # without a dictionary nothing would be right
    assert empty.suggest("x") == []


def test_lookups_of_new_words_run_in_the_background():
    d = FakeDict({"tumor"})
    c = _checker(d)
    done = threading.Event()
    c.on_checked = done.set
    assert c.cached("tumorr") is None
    c.request(["tumor", "tumorr", "tumorr"])
    assert done.wait(10)
    assert c.cached("tumorr") is False and c.cached("tumor") is True and c.pending() == 0
    assert threading.get_ident() not in d.threads               # never in the calling (window) thread


def test_suggestions_keep_the_time_limit():
    c = _checker(FakeDict({"karcinom"}, {"karcinmo": ["karcinom", "karcinom", "karcinomi"]}))
    assert c.suggest("karcinmo") == ["karcinom", "karcinomi"]
    slow = _checker(FakeDict(set(), {"x": ["y"]}, slow=1.0))
    t = time.perf_counter()
    assert slow.suggest("x", timeout=0.2) == []
    assert slow.suggest("x", timeout=0.2) == []                 # the slow one is still running: no second wait
    assert time.perf_counter() - t < 0.9
    time.sleep(1.0)
    assert slow.suggest("x", timeout=2) == ["y"]


def test_quick_suggestions_from_our_own_lists_come_first(db):
    assert S.distance("karcinmo", "karcinom") == 1                # a transposition is one edit
    assert S.distance("polip", "polipi") == 1 and S.distance("abc", "xyzw") == 3
    c = _checker(FakeDict(set()))
    c.own |= {"mukoepidermoidni", "karcinom"}
    S.add_word(db.conn, "submukoza")
    c.refresh_department(db.conn)
    assert c.quick_suggest("submukzoa") == ["submukoza"]
    assert c.quick_suggest("Karcinmo")[0] == "Karcinom"            # the capital of the word it replaces
    assert c.quick_suggest("qqqqqqqq") == []
    got = []
    done = threading.Event()
    c.dicts = [FakeDict(set(), {"x": ["y", "z"]})]
    c.suggest_async("x", lambda found: (got.extend(found), done.set()))
    assert done.wait(10) and got == ["y", "z"]


# ---------------------------------------------------------------- the real dictionaries (spylls)
@pytest.fixture(scope="module")
def real(protocols):
    c = S.Checker()
    c.start(protocols)
    assert c.wait(180)
    return c


def test_real_dictionaries_serbian_english_latin(real):
    assert real.error is None and len(real.dicts) == 2, real.error
    text = ("Tumor je invazivni karcinom dojke, nespecifičnog tipa, sa limfovaskularnom invazijom. Margine su "
            "slobodne. Lamina propria is infiltrated by adenocarcinoma with necrosis.")
    assert real.misspelled(text) == []
    bad = real.misspelled("Nalaz odgovra karcinmo, the tumuor is large.")
    assert [w for _, _, w in bad] == ["odgovra", "karcinmo", "tumuor"]
    t = time.perf_counter()
    suggestions = real.suggest("karcinmo", timeout=S.SUGGEST_SECONDS * 4)
    assert time.perf_counter() - t < S.SUGGEST_SECONDS * 4 + 1
    assert suggestions == [] or "karcinom" in suggestions       # a slow runner may hit the limit: then none


def test_dictionary_files_and_their_licences():
    for stem in S.DICTIONARIES:
        for ext in (".aff", ".dic"):
            assert (S.DATA_DIR / f"{stem}{ext}").stat().st_size > 1000
    import sys
    sys.path.insert(0, str(ROOT / "tools" / "portable"))
    import licence_paketa as L
    names = {k.name: k for k in L.KOMPONENTE}
    sr = next(k for n, k in names.items() if "sr-Latn" in n)
    en = next(k for n, k in names.items() if "en_US" in n)
    assert "MPL-2.0" in sr.licence and "MPL-2.0.txt" in sr.files
    assert "Mozilla Public License Version 2.0" in (L.TEXTS / "MPL-2.0.txt").read_text(encoding="utf-8")
    readme = (S.DATA_DIR / "README_sr.txt").read_text(encoding="utf-8")
    assert "Milutin Smiljanic" in readme and "MPL version 2 or later" in readme   # the author's choice of three
    assert "SCOWL" in (L.TEXTS / en.files[0]).read_text(encoding="utf-8")
    assert sr.where and en.where and "sinoptik" in sr.where
    sp = next(k for n, k in names.items() if n.startswith("spylls 0.1.7"))
    assert "MPL-2.0" in sp.licence and sp.files == ("MPL-2.0.txt",) and "vendor" in sp.where
    vendor = ROOT / "sinoptik" / "vendor"
    assert (vendor / "spylls" / "LICENSE").read_bytes() == (L.TEXTS / "MPL-2.0.txt").read_bytes()
    assert "spylls 0.1.7" in (vendor / "README.txt").read_text(encoding="utf-8")
    assert not (vendor / "spylls" / "hunspell" / "data" / "en").exists() and not (vendor / "tests").exists()
    for req in (ROOT / "requirements.txt", ROOT / "tools" / "portable" / "requirements.txt"):
        assert "spylls" not in req.read_text(encoding="utf-8")   # its wheel brings a package named „tests”


# ---------------------------------------------------------------- the windows
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _wait(qapp, cond, timeout=20):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def _underlined(edit) -> list[str]:
    from PySide6.QtGui import QTextCharFormat
    out = []
    block = edit.document().firstBlock()
    while block.isValid():
        for r in block.layout().formats():
            if r.format.underlineStyle() == QTextCharFormat.SpellCheckUnderline:
                out.append(block.text()[r.start:r.start + r.length])
        block = block.next()
    return out


@pytest.fixture()
def ui(qapp, monkeypatch, tmp_path, db):
    from PySide6.QtCore import QSettings
    from sinoptik.ui import spell as U
    d = FakeDict({"tumor", "je", "veliki", "karcinom", "the", "is"}, {"karcinmo": ["karcinom"]})
    c = _checker(d)
    monkeypatch.setattr(S, "_CHECKER", c)
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    monkeypatch.setattr(U, "_state", {"master": True, "pc": True, "user": True, "db": db, "user_obj": None,
                                      "settings": settings, "protocols": {}})
    return U, c, d


def test_underline_comes_after_the_background_answer(ui, qapp):
    from PySide6.QtWidgets import QPlainTextEdit
    U, c, d = ui
    edit = QPlainTextEdit()
    U.attach(edit)
    edit.setPlainText("Tumor je karcinmo.\nThe tumor is veliki.")
    changed = []
    edit.textChanged.connect(lambda: changed.append(1))
    qapp.processEvents()
    assert _underlined(edit) == []                              # typing never waits for the engine
    assert _wait(qapp, lambda: _underlined(edit) == ["karcinmo"])
    U.rehighlight_all()
    assert changed == []                    # underlining is not a text change (it would mark the case unsaved)
    assert threading.get_ident() not in d.threads
    edit.setReadOnly(True)                                       # a signed report shown read only: nothing
    edit.document().setPlainText("karcinmo")
    qapp.processEvents()
    assert _underlined(edit) == []


def test_context_menu_suggestions_add_and_ignore(ui, qapp, db):
    from PySide6.QtWidgets import QPlainTextEdit
    U, c, d = ui
    edit = QPlainTextEdit()
    edit.resize(400, 200)
    U.attach(edit)
    edit.setPlainText("Tumor je karcinmo i kvrzlj.")
    assert _wait(qapp, lambda: _underlined(edit) == ["karcinmo", "kvrzlj"])

    def pos_of(word):
        from PySide6.QtGui import QTextCursor
        cur = QTextCursor(edit.document())
        cur.setPosition(edit.toPlainText().index(word) + 2)
        return edit.cursorRect(cur).center()
    t = time.perf_counter()
    menu = U.build_menu(edit, pos_of("karcinmo"))
    assert time.perf_counter() - t < 1                           # opens at once, never waits for the engine
    assert [a.text() for a in menu.actions()][:3] == [U.SEARCHING, U.ADD_ACTION, U.IGNORE_ACTION]
    assert _wait(qapp, lambda: U.SEARCHING not in [a.text() for a in menu.actions()])
    texts = [a.text() for a in menu.actions()]
    assert texts[:3] == ["karcinom", U.ADD_ACTION, U.IGNORE_ACTION]   # filled in when it came
    assert texts[-1] == U.USER_ACTION
    menu.actions()[0].trigger()                                  # the suggestion replaces the word
    assert edit.toPlainText() == "Tumor je karcinom i kvrzlj."
    menu = U.build_menu(edit, pos_of("kvrzlj"))
    assert _wait(qapp, lambda: U.SEARCHING not in [a.text() for a in menu.actions()])
    assert [a.text() for a in menu.actions()][:3] == [U.NO_SUGGESTIONS, U.ADD_ACTION, U.IGNORE_ACTION]
    next(a for a in menu.actions() if a.text() == U.ADD_ACTION).trigger()
    assert [r["word"] for r in S.dept_words(db.conn)] == ["kvrzlj"]
    assert _wait(qapp, lambda: _underlined(edit) == [])
    edit.setPlainText("Tumor je zzzreč.")
    assert _wait(qapp, lambda: _underlined(edit) == ["zzzreč"])
    menu = U.build_menu(edit, pos_of("zzzreč"))
    next(a for a in menu.actions() if a.text() == U.IGNORE_ACTION).trigger()
    assert _underlined(edit) == [] and S.dept_words(db.conn)[0]["word"] == "kvrzlj"   # ignored, not added
    menu = U.build_menu(edit, pos_of("Tumor"))                   # a right word: only the usual menu + the switch
    assert U.ADD_ACTION not in [a.text() for a in menu.actions()]


def test_slow_engine_suggestions_give_up_after_the_limit(ui, qapp, monkeypatch):
    from PySide6.QtWidgets import QPlainTextEdit
    U, c, d = ui
    monkeypatch.setattr(U, "SUGGEST_WAIT_MS", 200)
    c.dicts = [FakeDict({"tumor"}, {"zxqvw": ["zxqvv"]}, slow=1.5)]
    c.own.add("zxqvy")
    edit = QPlainTextEdit()
    U.attach(edit)
    edit.setPlainText("zxqvw")
    assert _wait(qapp, lambda: _underlined(edit) == ["zxqvw"])
    menu = U.build_menu(edit, edit.cursorRect().center())
    texts = [a.text() for a in menu.actions()]
    assert texts[:2] == ["zxqvy", U.SEARCHING]                  # the quick one at once, the engine's later
    assert _wait(qapp, lambda: U.SEARCHING not in [a.text() for a in menu.actions()], timeout=1.2)
    assert [a.text() for a in menu.actions()][:2] == ["zxqvy", U.ADD_ACTION]   # no wait past the limit
    time.sleep(1.6)
    qapp.processEvents()
    assert [a.text() for a in menu.actions()][:2] == ["zxqvy", U.ADD_ACTION]   # a late answer changes nothing


def test_user_switch_and_master_switch(ui, qapp, db):
    from PySide6.QtWidgets import QPlainTextEdit
    U, c, d = ui
    edit = QPlainTextEdit()
    U.attach(edit)
    edit.setPlainText("Tumor je karcinmo.")
    assert _wait(qapp, lambda: _underlined(edit) == ["karcinmo"])
    U.set_user_on(False)
    assert _underlined(edit) == [] and U._state["settings"].value(U._user_key()) == "0"
    assert not U.user_on()
    U.set_user_on(True)
    assert _underlined(edit) == ["karcinmo"]
    S.set_enabled(db.conn, False)                                # the Administrator, on another PC
    U.refresh(db)
    assert _underlined(edit) == [] and not U.is_on()
    menu = U.build_menu(edit, edit.rect().center())
    assert U.USER_ACTION not in [a.text() for a in menu.actions()]   # the master switch wins
    S.set_enabled(db.conn, True)
    U.refresh(db)
    assert _underlined(edit) == ["karcinmo"]
    S.add_word(db.conn, "karcinmo")                              # added on another PC: seen at the next refresh
    U.refresh(db)
    assert _underlined(edit) == []


def test_dictionaries_load_only_when_a_checked_field_gets_the_cursor(qapp, monkeypatch, tmp_path, db):
    from PySide6.QtCore import QEvent, QSettings
    from PySide6.QtGui import QFocusEvent
    from PySide6.QtWidgets import QApplication, QPlainTextEdit
    from sinoptik.ui import spell as U
    c = S.Checker(loader=lambda name: FakeDict({"tumor"}), dictionaries=("sr",))
    monkeypatch.setattr(S, "_CHECKER", c)
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    monkeypatch.setattr(U, "_state", {"master": True, "pc": True, "user": True, "db": db, "user_obj": None,
                                      "settings": settings, "protocols": {}})
    edit = QPlainTextEdit()
    U.attach(edit)
    edit.setPlainText("tumor")
    qapp.processEvents()
    assert c._thread is None                                     # attached and shown: nothing loads yet
    U.set_pc_on(False)                                           # a weak PC
    assert not U.pc_on() and settings.value(U.PC_KEY) == "0"
    QApplication.sendEvent(edit, QFocusEvent(QEvent.FocusIn))
    assert c._thread is None
    U.set_pc_on(True)
    QApplication.sendEvent(edit, QFocusEvent(QEvent.FocusIn))
    assert c._thread is not None and c.wait(10)


def test_administrator_window(ui, qapp, db, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    U, c, d = ui
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    for w in ("mukoza", "polipp", "submukoza"):
        S.add_word(db.conn, w)
    dlg = U.DictionaryDialog(db)
    assert dlg.table.rowCount() == 3 and dlg.count.text() == "Ukupno: 3"
    assert "učitani" in dlg.status.text()
    dlg.search.setText("muko")
    assert dlg.table.rowCount() == 2
    dlg.search.setText("")
    dlg.table.selectRow(1)
    dlg.remove(confirm=False)
    assert [r["word"] for r in S.dept_words(db.conn)] == ["mukoza", "submukoza"] and "polipp" not in c.dept
    path = tmp_path / "r.xlsx"
    dlg.export_xlsx(str(path))
    S.remove_words(db.conn, ["mukoza", "submukoza"])
    dlg.import_xlsx(str(path))
    assert dlg.table.rowCount() == 2
    dlg.master.setChecked(False)
    assert not S.enabled(db.conn) and not U.is_on()
    dlg.master.setChecked(True)
    assert S.enabled(db.conn)
    dlg.pc.setChecked(False)
    assert not U.pc_on() and not U.is_on()
    dlg.pc.setChecked(True)
    assert U.is_on()
    dlg.close()


def test_reporting_window_hooks(qapp, protocols, db, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication, QPlainTextEdit
    import sinoptik.ui.main_window as MW
    from sinoptik.ui import spell as U
    c = S.Checker(loader=lambda name: FakeDict({"tumor"}), dictionaries=("sr",))
    monkeypatch.setattr(S, "_CHECKER", c)
    monkeypatch.setattr(U, "_state", dict(U._state))
    user = db.users.authenticate("admin", "lozinka-1234") if hasattr(db.users, "authenticate") else None
    w = MW.MainWindow(protocols, db, user)
    try:
        assert hasattr(w.f_frozen_text, "_spell")
        settings_texts = [a.text() for a in w.settings_menu.actions()]
        assert U.ADMIN_ACTION in settings_texts
        if user is not None:
            assert w.spell_action.text() == U.USER_ACTION and w.spell_action.isChecked()
        assert not c.ready and c._thread is None                # never loads during the start-up of the window
        w.f_protocol.setCurrentIndex(w.f_protocol.findData("breast_invasive_res"))
        w._protocol_changed(0)
        edits = [e for e in w.form.findChildren(QPlainTextEdit)]
        assert edits and all(hasattr(e, "_spell") for e in edits)   # long free text only: no option list
        w.dirty = False
        U.rehighlight_all()
        assert not w.dirty                                           # redoing the underline changes nothing
    finally:
        w.dirty = False
        w.close()
        for f in w.findChildren(MW._ActivityFilter):
            QApplication.instance().removeEventFilter(f)


def test_theme_token_in_both_looks():
    from sinoptik.ui import theme
    assert theme.TOKENS[theme.LIGHT]["spell"] != theme.TOKENS[theme.DARK]["spell"]
