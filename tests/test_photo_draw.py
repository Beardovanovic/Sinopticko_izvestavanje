"""P13: drawing on grossing photos (vector shapes per photo in their own table, never burnt into the original; scale
in mm; cassette markers from „Ključ kaseta”; a flattened copy only outside the photo folders; rights as for giving
photos to cases) and the foot pedal (learned key, dictation start/stop, never typed into a field; off by default)."""
import json
import os
import sqlite3
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import live, sources  # noqa: E402
from sinoptik import photo_draw as D  # noqa: E402
from sinoptik.db import SCHEMA_VERSION  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("draw") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    try:
        db.conn.close()
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture
def folder(tmp_path):
    """A photo folder (id 3) with one photo of a case in it."""
    root = tmp_path / "foto"
    (root / "2026" / "1234-26").mkdir(parents=True)
    sources.use([sources.Folder(id=3, kind=sources.PHOTOS, name="Makroskopija", path=str(root))])
    return root


LINE = {"t": "line", "c": "draw_red", "p": [[10, 10], [110, 10]]}


# ---------------------------------------------------------------- the core (no Qt)
def test_tables_without_a_new_schema_number(lab):
    db, _ = lab
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"photo_drawings", "photo_drawings_log"} <= tables
    triggers = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"live_photo_drawings_insert", "live_photo_drawings_update"} <= triggers


def test_photo_key_is_the_key_photo_assign_uses(folder, tmp_path):
    p = folder / "2026" / "1234-26" / "1234-26_1_01.jpg"
    assert D.photo_key(p) == "3:2026/1234-26/1234-26_1_01.jpg" == sources.gkey(3, "2026/1234-26/1234-26_1_01.jpg")
    other = tmp_path / "elsewhere" / "x.jpg"
    assert D.photo_key(other) == str(other)
    assert D.in_photo_folder(p) and not D.in_photo_folder(other)
    assert not D.in_photo_folder(tmp_path / "foto-kopije" / "x.jpg")      # a neighbour with the same start


def test_shapes_are_cleaned():
    shapes = D.clean_shapes([
        {"t": "line", "c": "draw_red", "p": [[1, 2], [3, 4], [5, 6]], "junk": 1},
        {"t": "text", "c": "#ff0000", "p": [[5, 5]], "s": "  tumor   ovde "},
        {"t": "marker", "p": [[1, 1]], "s": ""},                       # no text: dropped
        {"t": "laser", "p": [[1, 1], [2, 2]]},                         # unknown: dropped
        {"t": "rect", "p": [[1, 1]]},                                  # one point: dropped
        {"t": "free", "p": [[0, 0], [1, 1], [2, 3]], "w": 9999},
        {"t": "line", "p": [[float("nan"), 1], [2, 2]]},               # not a number: dropped
    ])
    assert shapes == [
        {"t": "line", "c": "draw_red", "p": [[1.0, 2.0], [3.0, 4.0]]},
        {"t": "text", "c": D.DEFAULT_COLOUR, "p": [[5.0, 5.0]], "s": "tumor ovde"},
        {"t": "free", "c": D.DEFAULT_COLOUR, "p": [[0.0, 0.0], [1.0, 1.0], [2.0, 3.0]], "w": 200.0},
    ]


def test_scale_and_mm():
    ruler = {"t": "ruler", "p": [[0, 0], [300, 400]]}
    assert D.length_px(ruler) == 500
    assert D.length_mm(ruler, None) is None and D.mm_text(None) == "? mm"
    ppm = D.scale_from(500, 25)
    assert ppm == 20 and D.mm_text(D.length_mm(ruler, ppm)) == "25,0 mm"
    assert D.mm_text(123.4) == "123 mm"
    with pytest.raises(D.DrawError, match="prekratka"):
        D.scale_from(2, 10)
    with pytest.raises(D.DrawError, match="između"):
        D.scale_from(500, 0)


def test_cassette_keys_from_the_gross_key():
    text = "A1 – tumor sa najbližom marginom; A2-A4 margine\nB1 limfni čvor; c2 ostalo; tekst bez ključa"
    assert D.cassette_keys(text) == ["A1", "A2", "A3", "A4", "B1", "C2"]
    assert D.cassette_keys("") == []
    shapes = [{"t": "marker", "s": "A1"}]
    assert D.next_marker(shapes, ["A1", "A2"]) == "A2"
    assert D.next_marker([{"t": "marker", "s": "1"}], []) == "2"


def test_save_log_conflict_and_rights(lab, folder):
    db, u = lab
    key = "3:2026/1234-26/1234-26_1_01.jpg"
    rev = D.save(db.conn, u["pat"], key, [LINE], 12.5, "1234/26", "1234-26_1_01.jpg", 999, expected_rev=0)
    rec = D.get(db.conn, key)
    assert rev == 1 and rec["shapes"] == D.clean_shapes([LINE]) and rec["px_per_mm"] == 12.5
    assert rec["by_user"] == "pat" and rec["case_number"] == "1234/26" and rec["file_size"] == 999
    with pytest.raises(D.Conflict, match="Petar"):
        D.save(db.conn, u["his"], key, [], None, expected_rev=0)          # opened before pat saved
    assert D.save(db.conn, u["his"], key, [], None, expected_rev=1) == 2   # a technician may draw
    assert len(D.log(db.conn, key)) == 2
    with pytest.raises(sqlite3.DatabaseError):
        db.conn.execute("DELETE FROM photo_drawings_log")
    db.conn.rollback()
    with pytest.raises(D.DrawError, match="dodeljuje"):
        D.save(db.conn, None if False else _nobody(db), key, [LINE])
    assert D.drawn_keys(db.conn, [key, "x"]) == set()                     # the last save emptied it
    D.save(db.conn, u["admin"], key, [LINE], expected_rev=2)
    assert D.drawn_keys(db.conn, [key, "x"]) == {key}


def _nobody(db):
    """A level that may not give photos to cases (a radiologist)."""
    return db.users.create("rad", "Rada Radiolog", "radiologist", S.PASSWORD, title="dr", must_change=False)


def test_live_counter_moves_on_a_drawing(lab):
    db, u = lab
    before = live.counters(db.conn)[live.PHOTOS]
    D.save(db.conn, u["pat"], "k", [LINE])
    assert live.counters(db.conn)[live.PHOTOS] > before


def test_replaced_file_is_noticed(tmp_path):
    p = tmp_path / "a.jpg"
    p.write_bytes(b"12345")
    assert not D.replaced({"file_size": 5}, p)
    assert D.replaced({"file_size": 6}, p)
    assert not D.replaced(None, p) and not D.replaced({"file_size": None}, p)


# ---------------------------------------------------------------- the window
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ui(qapp, monkeypatch):
    from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox
    said = []
    reply = {"question": QMessageBox.Discard, "save": ("", ""), "text": ("", False), "item": ("", False),
             "double": (0.0, False)}
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: said.append(("information", a[2])))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said.append(("warning", a[2])) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: said.append(("question", a[2])) or reply["question"])
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: reply["save"])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: reply["text"])
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: (said.append(("item", a[3])), reply["item"])[1])
    monkeypatch.setattr(QInputDialog, "getDouble", lambda *a, **k: reply["double"])
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.Rejected)
    return said, reply


def _photo(path: Path, w=800, h=600) -> Path:
    from PySide6.QtGui import QColor, QImage
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(QColor(150, 110, 100))  # paper - a test photo, not a colour of the program
    path.parent.mkdir(parents=True, exist_ok=True)
    assert img.save(str(path))
    return path


def _win(db, user, path, keys=("A1", "A2")):
    from sinoptik.ui import photo_draw as PD
    w = PD.PhotoDrawWindow(db, user, str(path), "1234/26", list(keys))
    assert w.ok
    return w


def test_drawing_tools_undo_redo_move_delete_and_save(lab, ui, folder):
    db, u = lab
    said, reply = ui
    photo = _photo(folder / "2026" / "1234-26" / "1234-26_1_01.jpg")
    original = photo.read_bytes()
    w = _win(db, u["pat"], photo)
    assert w.editable and w.tool_buttons["arrow"].isVisibleTo(w) and w.b_save.isVisibleTo(w)
    w.set_tool("arrow")
    w.finish_stroke({"t": "arrow", "c": "draw_red", "p": [[10, 10], [200, 150]], "w": w.w0})
    w.finish_stroke({"t": "line", "c": "draw_red", "p": [[10, 10], [11, 11]], "w": w.w0})      # too short
    assert [s["t"] for s in w.shapes] == ["arrow"]
    reply["item"] = ("A1", True)
    from PySide6.QtCore import QPointF
    w.place_point("marker", QPointF(300, 300))
    assert said[-1] == ("item", ["A1", "A2"])
    reply["item"] = ("A2", True)
    w.place_point("marker", QPointF(400, 300))
    reply["text"] = ("tumor", True)
    w.place_point("text", QPointF(100, 400))
    assert [s.get("s") for s in w.shapes] == [None, "A1", "A2", "tumor"]
    # a ruler without a scale says „? mm”; the scale is set by drawing over 50 px = 5 mm
    w.finish_stroke({"t": "ruler", "c": "draw_white", "p": [[0, 500], [300, 500]], "w": w.w0})
    reply["double"] = (5.0, True)
    w.finish_stroke({"t": "line", "c": "draw_red", "p": [[0, 0], [50, 0]], "w": w.w0, "scale": True})
    assert w.px_per_mm == 10 and len(w.shapes) == 5
    assert "Razmera: 10,00 px/mm" in w.info.text()
    w.undo()
    assert w.px_per_mm is None
    w.redo()
    assert w.px_per_mm == 10
    # select and move the arrow by (5, 7), then delete the text
    w.set_tool("select")
    w.items[0].setPos(5, 7)
    w.items[0].setSelected(True)
    w.items_moved()
    assert w.shapes[0]["p"] == [[15.0, 17.0], [205.0, 157.0]] and w.selected() == [0]
    for it in w.items:
        it.setSelected(False)
    w.items[3].setSelected(True)
    w.delete_selected()
    assert [s["t"] for s in w.shapes] == ["arrow", "marker", "marker", "ruler"]
    # colour of a selected shape
    w.items[0].setSelected(True)
    w.colour_box.setCurrentIndex(w.colour_box.findData("draw_blue"))
    assert w.shapes[0]["c"] == "draw_blue"
    w.show_box.setChecked(False)
    assert not any(it.isVisible() for it in w.items)
    w.show_box.setChecked(True)
    assert w.dirty() and w.save() and not w.dirty()
    rec = D.get(db.conn, D.photo_key(photo))
    assert len(rec["shapes"]) == 4 and rec["px_per_mm"] == 10 and rec["rev"] == 1
    assert photo.read_bytes() == original                       # the photo file is never written
    # opened again: the drawing is there
    w2 = _win(db, u["imu"], photo)
    assert len(w2.shapes) == 4 and len(w2.items) == 4 and "Petar" in w2.info.text()


def test_conflict_when_another_pc_saved(lab, ui, folder):
    from PySide6.QtWidgets import QMessageBox
    db, u = lab
    said, reply = ui
    photo = _photo(folder / "2026" / "1234-26" / "1234-26_1_02.jpg")
    w = _win(db, u["pat"], photo)
    D.save(db.conn, u["his"], D.photo_key(photo), [LINE], expected_rev=0)       # another PC, meanwhile
    w.add_shape({"t": "rect", "c": "draw_green", "p": [[1, 1], [50, 50]]})
    reply["question"] = QMessageBox.No                                          # load theirs
    assert not w.save()
    assert w.shapes == D.clean_shapes([LINE]) and not w.dirty()
    w.add_shape({"t": "rect", "c": "draw_green", "p": [[1, 1], [50, 50]]})
    D.save(db.conn, u["his"], D.photo_key(photo), [], expected_rev=1)
    reply["question"] = QMessageBox.Yes                                         # replace theirs with mine
    assert w.save()
    assert D.get(db.conn, D.photo_key(photo))["rev"] == 3


def test_read_only_for_a_level_that_may_not_assign_photos(lab, ui, folder):
    db, u = lab
    photo = _photo(folder / "2026" / "1234-26" / "1234-26_1_03.jpg")
    D.save(db.conn, u["pat"], D.photo_key(photo), [LINE])
    w = _win(db, _nobody(db), photo)
    assert not w.editable and len(w.items) == 1
    assert not w.tool_buttons["line"].isVisibleTo(w) and not w.b_save.isVisibleTo(w)
    assert w.b_copy.isVisibleTo(w) and "Samo pregled" in w.info.text()
    w.delete_selected()
    w.undo()
    assert not w.dirty()


def test_flattened_copy_only_outside_the_photo_folders(lab, ui, folder, tmp_path):
    from PySide6.QtGui import QColor, QImage
    db, u = lab
    said, reply = ui
    photo = _photo(folder / "2026" / "1234-26" / "1234-26_1_04.jpg")
    w = _win(db, u["pat"], photo)
    w.add_shape({"t": "line", "c": "draw_white", "p": [[0, 300], [799, 300]], "w": 10})
    w.show_box.setChecked(False)
    reply["save"] = (str(folder / "2026" / "1234-26" / "kopija.png"), "")
    w.save_copy()
    assert said[-1][0] == "warning" and "folder fotografija" in said[-1][1]
    assert not (folder / "2026" / "1234-26" / "kopija.png").exists()
    out = tmp_path / "kopije" / "kopija"
    out.parent.mkdir()
    reply["save"] = (str(out), "")
    w.save_copy()
    copy_ = Path(str(out) + ".jpg")
    assert copy_.is_file() and said[-1][0] == "information"
    img = QImage(str(copy_))
    assert img.size().width() == 800
    assert QColor(img.pixel(400, 300)).lightness() > 200          # the white line is burnt into the copy
    assert QColor(img.pixel(400, 100)).lightness() < 160          # the photo elsewhere
    assert not w.show_box.isChecked() and not any(it.isVisible() for it in w.items)


def test_mouse_draws_a_line_on_the_canvas(lab, ui, folder, qapp):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    db, u = lab
    photo = _photo(folder / "2026" / "1234-26" / "1234-26_1_05.jpg")
    w = _win(db, u["pat"], photo)
    w.resize(1000, 800)
    w.show()
    qapp.processEvents()
    w.set_tool("line")
    vp = w.canvas.viewport()
    a, b = QPoint(100, 100), QPoint(400, 300)
    QTest.mousePress(vp, Qt.LeftButton, Qt.NoModifier, a)
    QTest.mouseMove(vp, b)
    QTest.mouseRelease(vp, Qt.LeftButton, Qt.NoModifier, b)
    assert len(w.shapes) == 1 and w.shapes[0]["t"] == "line" and D.length_px(w.shapes[0]) > 50
    w.done(0)


def test_photo_list_opens_pictures_here_and_videos_in_windows(lab, ui, folder, qapp, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QListWidgetItem, QMainWindow
    import sinoptik.ui.photos as UP
    from sinoptik import opening
    from sinoptik.ui import photo_draw as PD
    db, u = lab
    monkeypatch.setattr(UP, "_OPENED", opening.RecentOpens())
    photo = _photo(folder / "2026" / "1234-26" / "1234-26_1_06.jpg")
    video = folder / "2026" / "1234-26" / "1234-26_1_07.mp4"
    video.write_bytes(b"not a picture")
    win = QMainWindow()
    win.db, win.user = db, u["pat"]
    win.form = type("F", (), {"answers": {"gross_cassettes": "A1 tumor; B1-B2 margine"}})()
    panel = UP.PhotoPanel()
    win.setCentralWidget(panel)
    panel.case_number = "1234/26"
    opened_here, opened_windows = [], []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened_windows.append(url.toLocalFile()) or True)
    real = PD.PhotoDrawWindow

    class Spy(real):
        def exec(self):
            opened_here.append((self.path, self.keys))
            return 0
    monkeypatch.setattr(PD, "PhotoDrawWindow", Spy)
    for p in (photo, video):
        it = QListWidgetItem(p.name)
        it.setData(Qt.UserRole, str(p))
        panel.view.addItem(it)
        panel._open_item(it)
    assert opened_here == [(str(photo), ["A1", "B1", "B2"])]
    assert [Path(x) for x in opened_windows] == [video]          # Qt gives „/” on Windows too
    D.save(db.conn, u["pat"], D.photo_key(photo), [LINE])
    PD.mark_drawn(panel)
    assert panel.view.item(0).text().startswith(PD.DRAWN_MARK) and not panel.view.item(1).text().startswith("✎")


# ---------------------------------------------------------------- foot pedal
@pytest.fixture
def qs(tmp_path):
    from PySide6.QtCore import QSettings
    return QSettings(str(tmp_path / "pedala.ini"), QSettings.IniFormat)


def test_pedal_config_is_off_by_default_and_per_pc(qs):
    from PySide6.QtCore import Qt
    from sinoptik.ui import pedal as PE
    assert PE.config(qs) == (False, None, 0)
    PE.save_config(True, None, 0, qs)
    assert PE.config(qs)[0] is False                    # no key learned: stays off
    PE.save_config(True, int(Qt.Key_F9), 0, qs)
    assert PE.config(qs) == (True, int(Qt.Key_F9), 0)
    assert PE.key_text(int(Qt.Key_F9)) == "F9" and PE.key_text(None) == "nije naučen"
    assert PE.printable(int(Qt.Key_B)) and not PE.printable(int(Qt.Key_F9))
    assert not PE.printable(int(Qt.Key_B), Qt.ControlModifier.value)


class _Bar:
    def __init__(self):
        from PySide6.QtWidgets import QPushButton
        self.button = QPushButton()
        self.state = "idle"
        self.calls = 0

    def toggle(self):
        self.calls += 1
        self.state = "recording" if self.state == "idle" else "idle"
        return True


def test_pedal_key_toggles_dictation_and_never_reaches_a_field(qapp, qs, monkeypatch):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication, QLineEdit, QWidget
    from sinoptik.ui import pedal as PE
    PE.save_config(True, int(Qt.Key_F9), 0, qs)
    f = PE.PedalFilter(qs)
    bar = _Bar()
    win = QWidget()
    win.form = type("F", (), {"dictation_bars": lambda self: [bar]})()
    edit = QLineEdit(win)
    monkeypatch.setattr(QApplication, "activeWindow", staticmethod(lambda: win))
    bar.button.setParent(win)
    win.show()
    qapp.processEvents()
    press = QKeyEvent(QEvent.KeyPress, Qt.Key_F9, Qt.NoModifier)
    assert f.eventFilter(edit, press) is True and bar.calls == 1
    assert f.eventFilter(edit, QKeyEvent(QEvent.KeyRelease, Qt.Key_F9, Qt.NoModifier)) is True
    repeat = QKeyEvent(QEvent.KeyPress, Qt.Key_F9, Qt.NoModifier, "", True)
    assert f.eventFilter(edit, repeat) is True and bar.calls == 1             # held down: no second toggle
    over = QKeyEvent(QEvent.ShortcutOverride, Qt.Key_F9, Qt.NoModifier)
    assert f.eventFilter(edit, over) is True and over.isAccepted()
    assert f.eventFilter(edit, QKeyEvent(QEvent.KeyPress, Qt.Key_F8, Qt.NoModifier)) is False
    assert f.eventFilter(edit, QKeyEvent(QEvent.KeyPress, Qt.Key_F9, Qt.ShiftModifier)) is False
    f.paused = True                                                           # „Nauči taster…” listens
    assert f.eventFilter(edit, press) is False
    f.paused = False
    monkeypatch.setattr(QApplication, "activeWindow", staticmethod(lambda: None))
    assert f.eventFilter(edit, press) is False                                # another program is active
    PE.save_config(False, int(Qt.Key_F9), 0, qs)
    f.reload()
    monkeypatch.setattr(QApplication, "activeWindow", staticmethod(lambda: win))
    assert f.eventFilter(edit, press) is False                                # off
    win.close()


def test_pedal_picks_the_bar_of_the_focused_field(qapp, monkeypatch):
    from PySide6.QtWidgets import QApplication, QPushButton, QWidget
    from sinoptik.ui import pedal as PE
    win = QWidget()
    one, two = QWidget(win), QWidget(win)
    one.dictation, two.dictation = _Bar(), _Bar()
    for w in (one, two):
        w.dictation.button = QPushButton(w)
    win.form = type("F", (), {"dictation_bars": lambda self: [one.dictation, two.dictation]})()
    win.show()
    qapp.processEvents()
    inner = QPushButton(two)
    monkeypatch.setattr(QApplication, "focusWidget", staticmethod(lambda: inner))
    assert PE.dictation_bar(win) is two.dictation
    monkeypatch.setattr(QApplication, "focusWidget", staticmethod(lambda: None))
    assert PE.dictation_bar(win) is one.dictation
    one.dictation.state = "idle"
    two.dictation.state = "recording"
    assert PE.dictation_bar(win) is two.dictation                             # the recording one ends
    assert PE.dictation_bar(QWidget()) is None and PE.act(QWidget()) is False
    win.close()


def test_dictation_bar_toggle_starts_and_ends(qapp):
    from sinoptik import dictation
    from sinoptik.ui.dictation import DictationBar
    from PySide6.QtWidgets import QPlainTextEdit, QWidget

    class Models:
        error = None

        def __init__(self):
            import threading
            self.ready = threading.Event()
            self.ready.set()

        def start(self):
            pass

    class Session:
        def __init__(self, models, live, final, error):
            self.stopped = False

        def start(self):
            pass

        def stop(self):
            self.stopped = True
    host = QWidget()
    edit = QPlainTextEdit(host)
    bar = DictationBar(edit, host, models=Models(), session_factory=Session,
                       status=dictation.Status(True, ""))
    host.show()
    qapp.processEvents()
    assert bar.toggle() and bar.state == "recording" and "Završi" in bar.button.text()
    assert bar.toggle() and bar.state == "finishing" and bar.session.stopped
    assert not bar.toggle()                                                   # still finishing
    bar.button.hide()
    bar.state = "idle"
    assert not bar.toggle()                                                   # hidden on this PC: nothing
    host.close()


def test_pedal_dialog_learns_a_key_and_menu_is_for_who_dictates(lab, qapp, qs, monkeypatch):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QMenu, QWidget
    from sinoptik.ui import pedal as PE
    db, u = lab
    d = PE.PedalDialog(settings=qs)
    assert not d.on.isChecked() and d.key_label.text() == "nije naučen"

    def learn(self):
        self.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))   # Esc = cancel
        return 0
    monkeypatch.setattr(PE.LearnDialog, "exec", learn)
    d.learn_key()
    assert d.key is None

    def learn_b(self):
        self.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Tab, Qt.NoModifier))      # refused, still waits
        assert self.key is None
        self.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_B, Qt.NoModifier, "b"))
        return 1
    monkeypatch.setattr(PE.LearnDialog, "exec", learn_b)
    d.learn_key()
    assert d.key == int(Qt.Key_B) and d.on.isChecked() and d.note.text()      # a letter: warned
    d.accept()
    assert PE.config(qs) == (True, int(Qt.Key_B), 0)
    # the menu entry: whoever dictates; the filter is installed once
    PE.uninstall()
    try:
        for name, shown in (("pat", True), ("his", True), ("rez", True)):
            m, win = QMenu(), QWidget()
            win.user = u[name]
            PE.add_menu(m, win)
            assert (PE.MENU_TEXT in [a.text() for a in m.actions()]) == shown, name
        m, win = QMenu(), QWidget()
        win.user = _nobody(db)
        PE.add_menu(m, win)
        assert PE.MENU_TEXT not in [a.text() for a in m.actions()]
        assert PE._FILTER is not None
    finally:
        PE.uninstall()


def test_saved_json_is_compact_and_utf8(lab):
    db, u = lab
    D.save(db.conn, u["pat"], "k2", [{"t": "text", "p": [[1, 1]], "s": "šav č"}])
    raw = db.conn.execute("SELECT shapes FROM photo_drawings WHERE photo_key='k2'").fetchone()[0]
    assert "šav č" in raw and json.loads(raw)[0]["s"] == "šav č"
