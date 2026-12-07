"""Indeksiranje jednom, na računaru gde su fajlovi (v0.53)."""
import json
import os
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import indexshare as X
from sinoptik import localindex
from sinoptik import photos as P
from sinoptik import slides as S


class Settings:
    """QSettings stand-in (value / setValue / remove)."""

    def __init__(self, **values):
        self.v = dict(values)

    def value(self, key, default=None):
        return self.v.get(key, default)

    def setValue(self, key, value):
        self.v[key] = value

    def remove(self, key):
        self.v.pop(key, None)


@pytest.fixture
def db(tmp_path):
    from sinoptik.db import CaseDB
    return CaseDB(tmp_path / "server" / "sinoptik.db")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _fresh_photo_indexes():
    P.FolderIndex._by_root.clear()
    yield
    P.FolderIndex._by_root.clear()


def _pc(monkeypatch, tmp_path, name):
    """Switches to another computer: its own index folder and host name."""
    monkeypatch.setenv(localindex.ENV, str(tmp_path / f"_indeks_{name}"))
    monkeypatch.setattr(X, "hostname", lambda: name)
    P.FolderIndex._by_root.clear()


def _photos(root: Path, n: int = 3) -> None:
    for i in range(1, n + 1):
        d = root / "2026" / f"{1000 + i}-26"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{1000 + i}-26_1_01.jpg").write_bytes(b"\xff\xd8" + bytes(50))
    (root / "razno").mkdir(exist_ok=True)
    (root / "razno" / "dojka 2002-26.jpg").write_bytes(b"\xff\xd8" + bytes(40))


# ---------------------------------------------------------------- the folder of this very computer
def test_local_path_maps_own_share_only(tmp_path):
    local = tmp_path / "Makroskopija"
    (local / "2026").mkdir(parents=True)
    shares = {"Makroskopija": str(local)}.get
    got = X.local_path(r"\\GROSS-PC\Makroskopija", system="nt", lookup=shares, host="gross-pc")
    assert got == str(local)
    assert X.local_path(r"\\gross-pc.bolnica.local\Makroskopija\2026", system="nt", lookup=shares,
                        host="GROSS-PC") == os.path.join(str(local), "2026")
    assert X.local_path(r"\\OTHER\Makroskopija", system="nt", lookup=shares, host="GROSS-PC") == r"\\OTHER\Makroskopija"
    assert X.local_path(r"\\GROSS-PC\Nema", system="nt", lookup=shares, host="GROSS-PC") == r"\\GROSS-PC\Nema"
    assert X.local_path(r"D:\Makroskopija", system="nt", lookup=shares, host="GROSS-PC") == r"D:\Makroskopija"
    assert X.local_path(r"\\GROSS-PC\Makroskopija", system="posix") == r"\\GROSS-PC\Makroskopija"
    assert X.share_path_from_value(["CSCFlags=0", "MaxUses=4294967295", r"Path=D:\Makroskopija", "Type=0"]) == \
        r"D:\Makroskopija"


# ---------------------------------------------------------------- who indexes
def test_modes_takeover_and_old_behaviour(db, tmp_path, monkeypatch):
    _pc(monkeypatch, tmp_path, "GROSS")
    root = tmp_path / "foto"
    _photos(root)
    db.set_setting(P.SETTING_KEY, str(root))
    here, other = Settings(**{X.PHOTOS.local_key: True}), Settings()
    assert X.mode(db, X.PHOTOS, other, str(root)) == X.OWN                 # nobody publishes yet: as before
    assert X.mode(db, X.PHOTOS, here, str(root)) == X.PUBLISH
    assert X.mode(db, X.PHOTOS, here, None) == X.OWN
    P.FolderIndex.for_root(str(root)).build()
    X.publish(db, X.PHOTOS, str(root))
    assert X.mode(db, X.PHOTOS, other, str(root)) == X.FOLLOW
    assert X.mode(db, X.PHOTOS, other, str(tmp_path / "drugi")) == X.OWN    # this PC looks at another folder
    # the Administrator lets another computer take over for 7 days
    X.set_takeover(db, X.PHOTOS, "PATOLOG-3")
    host, until = X.takeover(db, X.PHOTOS)
    assert host == "PATOLOG-3" and until > datetime.now() + timedelta(days=6)
    assert X.mode(db, X.PHOTOS, here, str(root)) == X.FOLLOW                # the usual PC stops publishing
    assert X.mode(db, X.PHOTOS, other, str(root), host="patolog-3") == X.PUBLISH
    X.set_takeover(db, X.PHOTOS, None)
    assert X.takeover(db, X.PHOTOS) is None and X.mode(db, X.PHOTOS, here, str(root)) == X.PUBLISH
    db.set_setting(X.TAKEOVER_KEY.format("photos"), "PATOLOG-3|2020-01-01T00:00:00")   # ran out
    assert X.takeover(db, X.PHOTOS) is None
    assert X.another_publisher(X.publish_dir(db), X.PHOTOS) is None         # the stamp is this PC's own
    assert X.another_publisher(X.publish_dir(db), X.PHOTOS, host="PATOLOG-3") == "GROSS"


# ---------------------------------------------------------------- photos: publish, copy, never walk
def test_photo_index_published_and_followed_without_walking(db, tmp_path, monkeypatch):
    _pc(monkeypatch, tmp_path, "GROSS")
    root = tmp_path / "foto"
    _photos(root)
    idx = P.FolderIndex.for_root(str(root))
    idx.build()
    stamp = X.publish(db, X.PHOTOS, str(root), {"seconds": 0.1})
    folder = X.publish_dir(db)
    assert stamp["changed"] and stamp["host"] == "GROSS" and stamp["rows"] == 4 and stamp["rules"] == P.NAME_RULES
    assert sorted(p.name for p in folder.iterdir()) == ["fotografije.db", "fotografije.json"]   # no temp files
    assert json.loads((folder / "fotografije.json").read_text())["sha256"] == X.file_sha(folder / "fotografije.db")
    again = X.publish(db, X.PHOTOS, str(root))                               # nothing new: only the stamp
    assert not again["changed"] and again["sha256"] == stamp["sha256"]
    (root / "2026" / "1001-26" / "1001-26_1_02.jpg").write_bytes(b"\xff\xd8" + bytes(60))
    idx.build()
    third = X.publish(db, X.PHOTOS, str(root))
    assert third["changed"] and third["sha256"] != stamp["sha256"] and third["rows"] == 5

    # another computer: never lists the photo folder
    _pc(monkeypatch, tmp_path, "PATOLOG-1")
    fol = X.Follower(X.PHOTOS, folder)
    new = fol.check()
    assert new is not None and new["sha256"] == third["sha256"]
    fol.install(fol.fetch(new), new, root=str(root))
    assert fol.check() is None                                               # until something new is published
    assert X.Follower(X.PHOTOS, folder).check() is None                      # remembered after a restart too

    def no_walk(*a, **k):
        raise AssertionError("the photo folder must not be walked")
    other = P.FolderIndex.for_root(str(root))
    other.passive = True
    monkeypatch.setattr(other, "build", no_walk)
    folders, files = other.lookup(P.CaseKey(1001, 2026))
    assert [f.name for f in folders] == ["1001-26"]
    assert sorted(f.name for f in files) == ["1001-26_1_01.jpg", "1001-26_1_02.jpg"]
    assert [f.name for f in other.lookup(P.CaseKey(2002, 2026))[1]] == ["dojka 2002-26.jpg"]
    _, shown = P.find_photos(str(root), "1001/26")
    assert len(shown) == 2


def test_follower_copy_is_checked(db, tmp_path, monkeypatch):
    _pc(monkeypatch, tmp_path, "GROSS")
    root = tmp_path / "foto"
    _photos(root)
    P.FolderIndex.for_root(str(root)).build()
    stamp = X.publish(db, X.PHOTOS, str(root))
    folder = X.publish_dir(db)
    _pc(monkeypatch, tmp_path, "PATOLOG-1")
    fol = X.Follower(X.PHOTOS, folder)
    with open(folder / "fotografije.db", "ab") as fh:                         # published again meanwhile
        fh.write(b"x")
    with pytest.raises(OSError):
        fol.fetch(fol.check())
    assert not (localindex.index_dir() / "fotografije.db.novi").exists()
    assert fol.have is None and fol.check()["sha256"] == stamp["sha256"]                       # taken next time


# ---------------------------------------------------------------- slides: manual assignments still win
def test_slide_index_published_with_manual_assignments(db, tmp_path, monkeypatch):
    _pc(monkeypatch, tmp_path, "STORAGE")
    names = [f"slide-2026-11-04T07-{m:02d}-00-R1-S1" for m in (6, 12, 15)]
    mine = S.SlideIndex(localindex.connect(localindex.SLIDES), shared=db.conn)
    mine.record_ocr(names[0], "10741/26", "000001", "")
    mine.record_ocr(names[1], "10741/26", "000002", "")
    mine.record_ocr(names[2], None, None, "")
    mine.conn.close()
    stamp = X.publish(db, X.SLIDES, str(tmp_path / "skener"))
    assert stamp["changed"] and stamp["rows"] == 3

    _pc(monkeypatch, tmp_path, "PATOLOG-1")
    theirs = S.SlideIndex(localindex.connect(localindex.SLIDES), shared=db.conn)
    theirs.assign(names[2], "10741/26", "000003", "dr")                       # a person on this PC
    fol = X.Follower(X.SLIDES, X.publish_dir(db))
    new = fol.check()
    theirs.conn.close()
    fol.install(fol.fetch(new), new)
    theirs.reopen(localindex.connect(localindex.SLIDES))
    got = [(s.folder, s.code, s.source) for s in theirs.for_case("10741/26")]
    assert got == [(names[0], "000001", "ocr"), (names[1], "000002", "ocr"), (names[2], "000003", "manual")]
    theirs.conn.close()


# ---------------------------------------------------------------- the indexing loop
def _folders(db):
    """v0.66: the folders the schema 20 migration makes from the one setting of v0.65 (sources.py), in memory."""
    from sinoptik import sources
    with db.conn:
        sources.migrate(db.conn)
    sources.load(db.conn)
    return {k: (sources.current(k) or [None])[0] for k in sources.KINDS}


def test_indexer_loop_photos_and_slides(db, tmp_path, monkeypatch):
    """v0.66: one pass and one published index per source folder, by the folder's own computer only."""
    from sinoptik import sources
    from test_slides import _slide
    _pc(monkeypatch, tmp_path, "GROSS")
    photo_root, slide_root = tmp_path / "foto", tmp_path / "skener"
    _photos(photo_root)
    names = [f"slide-2026-11-04T07-{m:02d}-00-R1-S1" for m in (6, 12)]
    for i, n in enumerate(names):
        _slide(slide_root, n, f"slide {i}")
    db.set_setting(P.SETTING_KEY, str(photo_root))
    db.set_setting(S.SETTING_KEY, str(slide_root))
    answers = {S.read_image(slide_root / n, "LABEL"): ["10741/26", f"00000{i + 1}"] for i, n in enumerate(names)}
    calls = []

    def ocr(jpeg, upside_down=False):
        calls.append(1)
        return answers[jpeg]
    log = []
    ix = X.Indexer(db, Settings(), log=log.append, ocr_engine=ocr, second=str)   # Tesseract agrees (str)
    done = ix.tick(now=1000.0)
    f = {k: sources.current(k)[0] for k in sources.KINDS}       # migrated; this PC upgraded first, so it indexes
    assert f["photos"].indexer == f["slides"].indexer == "GROSS" and f["photos"].main
    ph, sl = f"photos-{f['photos'].id}", f"slides-{f['slides'].id}"
    assert done[ph]["changed"] and done[sl]["changed"] and len(calls) == 2
    assert done[sl]["info"]["ocr"] == 2
    folder = X.publish_dir(db)
    assert {p.name for p in folder.iterdir()} == {f"fotografije-{f['photos'].id}.db",
                                                  f"fotografije-{f['photos'].id}.json",
                                                  f"preparati-{f['slides'].id}.db", f"preparati-{f['slides'].id}.json"}
    assert ix.tick(now=1010.0) == {}                                          # not due yet
    # a request from another PC makes a pass at once; nothing new = nothing published again
    X.request(db, X.REQUEST_KEY.format(ph))
    again = ix.tick(now=1020.0)
    assert set(again) == {ph} and not again[ph]["changed"]
    assert ix.tick(now=1030.0) == {}                                          # each request once
    # an Administrator on another PC asks for every label of that folder to be read again
    X.request(db, f"{X.REREAD_KEY}_{f['slides'].id}")
    ix.tick(now=1040.0)
    assert len(calls) == 4 and any("ponovo" in line for line in log)
    # the open program on this PC cannot index at the same time
    gui = X.IndexLock(X.for_folder(f["photos"]), "program")
    assert not gui.acquire() and gui.holder() == "bez prozora"
    ix.locks[ph].release()
    assert gui.acquire() and ix.tick(now=2000.0).get(ph) is None
    gui.release()
    # a folder that cannot be reached is skipped and keeps its index
    monkeypatch.setattr(sources, "reachable", lambda folder, timeout=3.0, now=None: folder.kind != "photos")
    done = ix.tick(now=2500.0)
    assert done[ph] == sources.UNREACHABLE and any(sources.UNREACHABLE in line for line in log)
    assert X.read_stamp(folder, X.for_folder(f["photos"]))["rows"] == 4
    monkeypatch.undo()
    _pc(monkeypatch, tmp_path, "GROSS")
    # the Administrator gives both folders to another computer: nothing more from this one
    sources.set_indexer(db.conn, f["photos"].id, "STORAGE")
    sources.set_indexer(db.conn, f["slides"].id, "STORAGE")
    assert ix.tick(now=3000.0) == {}
    assert not ix.locks[ph].held and any("STORAGE" in line for line in log)


def test_only_the_folders_computer_publishes(db, tmp_path, monkeypatch):
    """v0.66: no tick on a second PC and no takeover: the computer the Administrator chose for the folder is the
    only one that walks it and publishes; another computer only after the Administrator gives it the folder."""
    from sinoptik import sources
    _pc(monkeypatch, tmp_path, "GROSS")
    root = tmp_path / "foto"
    _photos(root)
    db.set_setting(P.SETTING_KEY, str(root))
    X.Indexer(db, Settings(), log=lambda s: None).tick(now=1.0)
    f = sources.current(sources.PHOTOS)[0]
    slot = f"photos-{f.id}"
    _pc(monkeypatch, tmp_path, "PATOLOG-2")                                   # ticked by mistake on a 2nd PC
    log = []
    done = X.Indexer(db, Settings(**{X.PHOTOS.local_key: True}), log=log.append).tick(now=1.0)
    assert slot not in done and any("GROSS" in line for line in log)
    assert X.read_stamp(X.publish_dir(db), X.for_folder(f))["host"] == "GROSS"
    X.set_takeover(db, X.PHOTOS, "PATOLOG-2")                                 # an old takeover counts no more
    assert slot not in X.Indexer(db, Settings(), log=log.append).tick(now=1.0)
    sources.set_indexer(db.conn, f.id, "PATOLOG-2")                           # the Administrator's choice
    done = X.Indexer(db, Settings(), log=log.append).tick(now=1.0)
    assert done[slot]["host"] == "PATOLOG-2"


def test_indexer_stops_on_stop_file_and_new_version(db, tmp_path, monkeypatch):
    _pc(monkeypatch, tmp_path, "GROSS")
    ix = X.Indexer(db, Settings(), log=lambda s: None)
    monkeypatch.setattr(X.time, "sleep", lambda s: X.stop_file().write_text("stop"))
    assert ix.run(interval=0) == 0 and not X.stop_file().exists()
    monkeypatch.setattr(X, "_outdated", lambda: True)
    assert ix.run(interval=0) == 0


def test_startup_file(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    p = X.install_startup()
    text = p.read_text()
    assert p.parent.name == "Startup" and "--indeksiranje" in text and text.startswith("@echo off")
    X.remove_startup()
    assert not p.exists()


# ---------------------------------------------------------------- the open program
def test_main_window_follows_published_index(qapp, db, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from sinoptik.engine import load_all
    from sinoptik.ui.main_window import MainWindow
    from test_slides import _slide
    _pc(monkeypatch, tmp_path, "GROSS")
    photo_root, slide_root = tmp_path / "foto", tmp_path / "skener"
    _photos(photo_root)
    name = "slide-2026-11-04T07-06-34-R1-S1"
    _slide(slide_root, name, "10741/26\n000001")
    db.set_setting(P.SETTING_KEY, str(photo_root))
    db.set_setting(S.SETTING_KEY, str(slide_root))
    f = _folders(db)
    pub = S.SlideIndex(localindex.connect(localindex.file_name("slides", f["slides"].id)), shared=db.conn,
                       src=f["slides"].id)
    pub.record_ocr(name, "10741/26", "000001", "")
    pub.conn.close()
    P.FolderIndex.for_folder(f["photos"]).build()
    X.publish(db, X.for_folder(f["photos"]), str(photo_root))
    X.publish(db, X.for_folder(f["slides"]), str(slide_root))
    ph, sl = f"photos-{f['photos'].id}", f"slides-{f['slides'].id}"

    _pc(monkeypatch, tmp_path, "PATOLOG-1")
    started = []
    monkeypatch.setattr("sinoptik.ui.main_window.IndexJob", lambda *a, **k: started.append(a))
    w = MainWindow(load_all(Path(__file__).resolve().parents[1] / "protocols"), db)
    w.settings = QSettings(str(tmp_path / "patolog.ini"), QSettings.IniFormat)
    sharing = w.index_sharing
    sharing.timer.stop()
    sharing.tick()
    sharing._pool.waitForDone(10_000)
    qapp.processEvents()
    assert sharing.modes == {ph: X.FOLLOW, sl: X.FOLLOW}
    assert sharing.followers[sl].have and sharing.followers[ph].have
    w.index_slides()
    assert started == []                                                     # labels are not read here
    w.f_case.setText("10741/26")
    w.refresh_photos()
    assert w.slide_panel.view.count() == 1
    assert "GROSS" in w.slide_panel.index_note.text() and not w.slide_panel.index_note.isHidden()
    from sinoptik import sources
    assert P.FolderIndex.for_folder(sources.current("photos")[0]).passive
    w.dirty = False
    sharing.stop()
    w.slide_index.close()
    w.close()


def test_main_window_publishes_and_indexing_window(qapp, db, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from sinoptik import sources
    from sinoptik.engine import load_all
    from sinoptik.ui.indexing import IndexingDialog
    from sinoptik.ui.main_window import MainWindow
    _pc(monkeypatch, tmp_path, "GROSS")
    photo_root = tmp_path / "foto"
    _photos(photo_root)
    db.set_setting(P.SETTING_KEY, str(photo_root))
    w = MainWindow(load_all(Path(__file__).resolve().parents[1] / "protocols"), db)
    w.settings = QSettings(str(tmp_path / "gross.ini"), QSettings.IniFormat)
    f = sources.current(sources.PHOTOS)[0]                  # migrated by the window; this PC upgraded first
    slot = f"photos-{f.id}"
    sharing = w.index_sharing
    sharing.timer.stop()
    sharing.tick()
    sharing._pool.waitForDone(10_000)
    qapp.processEvents()
    assert sharing.modes[slot] == X.PUBLISH and sharing.locks[slot].held
    stamp = X.read_stamp(X.publish_dir(db), X.for_folder(f))
    assert stamp["host"] == "GROSS" and stamp["rows"] == 4 and stamp["info"]["photos"] == 4
    assert "ovaj računar" in w.photo_panel.index_note.text()
    dlg = IndexingDialog(w._photo_root(), w._slide_root(), w.slide_index, w.index_slides, db=db, parent=w,
                         sharing=sharing, can_admin=True)
    info, here = dlg._share["photos"]
    assert "Ovaj računar (GROSS) indeksira folder „Fotografije” za sve računare" in info.text()
    assert here.isHidden()                                   # no tick and no takeover: the Administrator's list
    assert not dlg.h_btn.isHidden()                          # may start without a window
    # the Administrator gives the folder to another computer
    sources.set_indexer(db.conn, f.id, "PATOLOG-2")
    sharing.tick()
    assert sharing.modes[slot] == X.FOLLOW and not sharing.locks[slot].held
    dlg.chosen["photos"] = sources.current(sources.PHOTOS)[0]
    dlg._refresh_share("photos")
    assert "indeksira računar <b>PATOLOG-2</b>" in info.text() and "kasni" not in info.text()
    # PATOLOG-2 has not indexed it for 7 days: the Administrator sees it
    old = (datetime.now() - timedelta(days=8)).isoformat(timespec="seconds")
    p = X.publish_dir(db) / X.for_folder(f).stamp
    st = json.loads(p.read_text())
    st["checked_at"] = st["published_at"] = old
    p.write_text(json.dumps(st))
    sharing.stamps[slot] = None
    dlg._refresh_share("photos")
    assert "indeksiranje kasni (PC PATOLOG-2)" in info.text()
    dlg.done(0)
    w.dirty = False
    sharing.stop()
    sharing._pool.waitForDone(10_000)
    w.slide_index.close() if hasattr(w.slide_index, "close") else w.slide_index.conn.close()
    w.close()


def test_workplace_roles_name_the_only_indexer(db, tmp_path, monkeypatch):
    """With roles (v0.52) only the named computer publishes; a computer without a role follows it and never
    walks the folder, even before the first index is published; without any indexer it is as before."""
    import types
    _pc(monkeypatch, tmp_path, "PATOLOG-1")
    root = tmp_path / "foto"
    _photos(root)
    db.set_setting(P.SETTING_KEY, str(root))
    named = {"photos": None}
    wp = types.SimpleNamespace(photo_indexer=lambda conn: named["photos"], slide_indexer=lambda conn: None,
                               indexes_photos=lambda: True, indexes_slides=lambda: True)   # True = no role
    monkeypatch.setattr(X, "_workplace", lambda: wp)
    ticked = Settings(**{X.PHOTOS.local_key: True})
    assert X.mode(db, X.PHOTOS, Settings(), str(root)) == X.OWN               # nobody named, nothing published
    assert X.mode(db, X.PHOTOS, ticked, str(root)) == X.PUBLISH               # the Administrator's tick
    named["photos"] = "GROSS"
    assert X.mode(db, X.PHOTOS, Settings(), str(root)) == X.FOLLOW            # named, not published yet
    assert X.mode(db, X.PHOTOS, ticked, str(root)) == X.FOLLOW                # a tick never makes a 2nd one
    assert X.mode(db, X.PHOTOS, Settings(), str(root), host="gross") == X.PUBLISH
    assert X.mode(db, X.PHOTOS, Settings(), str(tmp_path / "drugi")) == X.OWN


def test_real_workplace_roles(db, tmp_path, monkeypatch):
    from sinoptik import workplace
    _pc(monkeypatch, tmp_path, "PATOLOG-1")
    root, slides_root = tmp_path / "foto", tmp_path / "skener"
    _photos(root)
    db.set_setting(P.SETTING_KEY, str(root))
    db.set_setting(S.SETTING_KEY, str(slides_root))
    assert X.named_indexer(db, X.PHOTOS) is None and X.mode(db, X.PHOTOS, Settings(), str(root)) == X.OWN
    workplace.set_role(db.conn, "GROSS", workplace.GROSSING)
    workplace.set_role(db.conn, "STORAGE", workplace.STORAGE)
    assert X.named_indexer(db, X.PHOTOS) == "GROSS" and X.named_indexer(db, X.SLIDES) == "STORAGE"
    assert X.mode(db, X.PHOTOS, Settings(**{X.PHOTOS.local_key: True}), str(root)) == X.FOLLOW
    assert X.mode(db, X.SLIDES, Settings(), str(slides_root)) == X.FOLLOW
    assert X.mode(db, X.PHOTOS, Settings(), str(root), host="GROSS") == X.PUBLISH
    assert X.mode(db, X.SLIDES, Settings(), str(slides_root), host="STORAGE") == X.PUBLISH
    assert X.mode(db, X.SLIDES, Settings(), str(slides_root), host="GROSS") == X.FOLLOW


def test_indexer_puts_labels_in_the_queue_and_takes_the_third_reading(db, tmp_path, monkeypatch):
    """v0.60: the indexing PC queues every label; a PC with GLM-OCR reads it; the next pass files by 2 of 3."""
    from test_slides import _slide
    from sinoptik import ocr3
    _pc(monkeypatch, tmp_path, "SKLADISTE")
    slide_root = tmp_path / "skener"
    names = [f"slide-2026-11-04T07-{m:02d}-00-R1-S1" for m in (6, 12)]
    for i, n in enumerate(names):
        _slide(slide_root, n, f"slide {i}")
    db.set_setting(S.SETTING_KEY, str(slide_root))
    a = {S.read_image(slide_root / names[0], "LABEL"): ["000029", "/25 12624"],     # upside down, split number
         S.read_image(slide_root / names[1], "LABEL"): ["555/26", "000001"]}
    b = {"000029": "620000", "/25 12624": "12624/25", "555/26": "555/26", "000001": "000001"}
    glm = {k: v for k, v in zip(a, (["12624/25", "000029"], ["565/26", "000001"]))}
    ix = X.Indexer(db, Settings(), log=lambda s: None,
                   ocr_engine=lambda jpeg, upside_down=False: a[jpeg], second=lambda line: b[str(line)])
    done = ix.tick(now=1000.0)
    from sinoptik import sources
    f = sources.current(sources.SLIDES)[0]
    slot = f"slides-{f.id}"
    info = done[slot]["info"]
    assert info["ocr"] == 1 and info["third_waiting"] == 2                   # 555/26 filed, both wait for GLM
    assert ocr3.counts(db.conn) == {"waiting": 2, "reading": 0}
    # this PC is switched on for the third reading and has the model
    monkeypatch.setattr(ocr3, "installed", lambda root=None: (True, "GLM-OCR (test)"))
    # v0.76: the model also reads each label's black-and-white picture (here it reads the same on it)
    from sinoptik import ocr
    monkeypatch.setattr(ocr, "bw_label_jpeg", lambda jpeg: b"BW" + jpeg)
    monkeypatch.setattr(ocr3.LocalServer, "read_lines",
                        lambda self, jpeg, upside_down=False: glm[jpeg[2:] if jpeg[:2] == b"BW" else jpeg])
    monkeypatch.setattr(ocr3.LocalServer, "stop", lambda self: None)
    ocr3.set_enabled(db.conn, ocr3.hostname(), True)
    ix.tick(now=1001.0)
    end = time.time() + 20
    while ocr3.counts(db.conn)["waiting"] and time.time() < end:
        time.sleep(0.1)
    assert ocr3.counts(db.conn)["waiting"] == 0, (ix.third.state, ix.third.worker and ix.third.worker.last_error)
    assert "čita nalepnice" in ix.third.state
    X.request(db, X.REQUEST_KEY.format(slot))
    info = ix.tick(now=1002.0)[slot]["info"]
    assert info["third_taken"] == 2 and info["third_waiting"] == 0 and info["za_proveru"] == 1
    idx = ix._slide_index(X.for_folder(f))
    assert [s.folder for s in idx.for_case("12624/25")] == [names[0]]        # Tesseract + GLM
    assert [s.folder for s in idx.for_check()] == [names[1]]                 # pair 555/26, GLM 565/26
    ocr3.set_enabled(db.conn, ocr3.hostname(), False)
    ix.tick(now=1003.0)
    assert ix.third.worker is None and not ix.third.lock.held


# ---------------------------------------------------------------- v0.122.4: less traffic when publishing
def _slide_names(*minutes):
    return [f"slide-2026-11-04T07-{m:02d}-00-R1-S1" for m in minutes]


def _add_slides(names, case="10741/26"):
    mine = S.SlideIndex(localindex.connect(localindex.SLIDES))
    for i, n in enumerate(names):
        mine.record_ocr(n, case, f"{i + 1:06d}", "")
    mine.conn.close()


def _age_stamp(db, kind, seconds):
    """The stamp says the index was published `seconds` ago (the clock moved on)."""
    p = X.publish_dir(db) / kind.stamp
    st = json.loads(p.read_text())
    st["published_at"] = (datetime.now() - timedelta(seconds=seconds)).isoformat(timespec="seconds")
    p.write_text(json.dumps(st))


def test_unchanged_index_is_neither_copied_nor_hashed(db, tmp_path, monkeypatch):
    _pc(monkeypatch, tmp_path, "STORAGE")
    _add_slides(_slide_names(6, 12))
    first = X.publish(db, X.SLIDES, str(tmp_path / "skener"))
    assert first["changed"] and first["rows"] == 2
    snaps, hashes = [], []
    real_snapshot, real_sha = X.snapshot, X.file_sha
    monkeypatch.setattr(X, "snapshot", lambda *a, **k: snaps.append(1) or real_snapshot(*a, **k))
    monkeypatch.setattr(X, "file_sha", lambda p: hashes.append(p) or real_sha(p))
    for _ in range(3):                                   # passes that read nothing and touched nothing
        again = X.publish(db, X.SLIDES, str(tmp_path / "skener"), {"read": 0})
        assert not again["changed"] and again["sha256"] == first["sha256"]
    assert snaps == [] and hashes == []
    assert X.read_stamp(X.publish_dir(db), X.SLIDES)["info"] == {"read": 0}    # the stamp still shows the pass
    _add_slides(_slide_names(15))                        # a new slide: copied, hashed once, published
    third = X.publish(db, X.SLIDES, str(tmp_path / "skener"))
    assert third["changed"] and third["rows"] == 3 and len(snaps) == 1
    assert len(hashes) == 1                              # the copy only: the published file is not read back
    assert X.file_sha(X.publish_dir(db) / X.SLIDES.file) == third["sha256"]
    # a write that changes nothing the other computers see: one copy and hash, nothing published
    con = localindex.connect(localindex.SLIDES)
    with con:
        con.execute("UPDATE slide_index SET updated_by = 'x'")
    con.close()
    fourth = X.publish(db, X.SLIDES, str(tmp_path / "skener"))
    assert not fourth["changed"] and len(snaps) == 2
    X.publish(db, X.SLIDES, str(tmp_path / "skener"))
    assert len(snaps) == 2                               # and then not even that
    # the published file went away: published again although the index did not change
    (X.publish_dir(db) / X.SLIDES.file).unlink()
    assert X.publish(db, X.SLIDES, str(tmp_path / "skener"))["changed"]


def test_fingerprint_follows_every_write(tmp_path, monkeypatch):
    monkeypatch.setenv(localindex.ENV, str(tmp_path / "ix"))
    _add_slides(_slide_names(6))
    path = localindex.index_path(localindex.SLIDES)
    one = X.fingerprint(path)
    assert one is not None and X.fingerprint(path) == one
    _add_slides(_slide_names(12))
    assert X.fingerprint(path) != one
    Path(f"{path}-journal").write_bytes(b"")             # a write under way: never taken as unchanged
    assert X.fingerprint(path) is None
    assert X.fingerprint(tmp_path / "nema.db") is None


def test_scan_batch_published_at_most_every_ten_minutes(db, tmp_path, monkeypatch):
    _pc(monkeypatch, tmp_path, "STORAGE")
    root = str(tmp_path / "skener")
    _add_slides(_slide_names(1))
    first = X.publish(db, X.SLIDES, root, {"read": 1}, hold=True)      # the first slide after a quiet time
    assert first["changed"]
    _add_slides(_slide_names(1, 2))                      # the batch goes on
    held = X.publish(db, X.SLIDES, root, {"read": 1}, hold=True)
    assert held["held"] and not held["changed"] and held["sha256"] == first["sha256"]
    assert X.read_stamp(X.publish_dir(db), X.SLIDES)["checked_at"]    # the stamp still says it is alive
    _age_stamp(db, X.SLIDES, X.BATCH_SECONDS + 5)        # ten minutes since the last one: published now
    _add_slides(_slide_names(1, 2, 3))
    ten = X.publish(db, X.SLIDES, root, {"read": 1}, hold=True)
    assert ten["changed"] and ten["rows"] == 3
    _add_slides(_slide_names(1, 2, 3, 4))
    assert X.publish(db, X.SLIDES, root, {"read": 1}, hold=True)["held"]
    over = X.publish(db, X.SLIDES, root, {"read": 0})    # a pass with nothing new: the batch is over
    assert over["changed"] and over["rows"] == 4
    _add_slides(_slide_names(1, 2, 3, 4, 5))
    assert X.publish(db, X.SLIDES, root, {"read": 1}, hold=True, force=True)["changed"]   # force wins


def test_indexer_publishes_a_scan_batch_when_it_is_over(db, tmp_path, monkeypatch):
    """The program without a window: a pass that read new labels keeps them back while it published less than ten
    minutes ago; the next pass that reads nothing publishes them, without anyone doing anything."""
    from sinoptik import sources
    from test_slides import _slide
    _pc(monkeypatch, tmp_path, "STORAGE")
    slide_root = tmp_path / "skener"
    names = _slide_names(6, 12, 15)
    _slide(slide_root, names[0], "slide 0")
    db.set_setting(S.SETTING_KEY, str(slide_root))
    answers = {}

    def ocr(jpeg, upside_down=False):
        return answers[jpeg]

    def scan(i):
        _slide(slide_root, names[i], f"slide {i}")
        answers[S.read_image(slide_root / names[i], "LABEL")] = ["10741/26", f"00000{i + 1}"]
    answers[S.read_image(slide_root / names[0], "LABEL")] = ["10741/26", "000001"]
    ix = X.Indexer(db, Settings(), log=lambda *a: None, ocr_engine=ocr, second=str)
    done = ix.tick(now=1000.0)
    f = sources.current("slides")[0]
    sl, kind = f"slides-{f.id}", X.for_folder(f)
    assert done[sl]["changed"] and done[sl]["rows"] == 1
    scan(1)
    done = ix.tick(now=1000.0 + X.PASS_SECONDS)
    assert done[sl]["held"] and done[sl]["info"]["read"] == 1
    assert X.read_stamp(X.publish_dir(db), kind)["rows"] == 1
    done = ix.tick(now=1000.0 + 2 * X.PASS_SECONDS)                    # nothing new: the batch is over
    assert done[sl]["changed"] and done[sl]["rows"] == 2
    # a pass asked for from another computer is published at once, also with new labels
    scan(2)
    X.request(db, X.REQUEST_KEY.format(sl))
    done = ix.tick(now=1000.0 + 2 * X.PASS_SECONDS + 10)
    assert done[sl]["changed"] and done[sl]["rows"] == 3


def test_broken_published_copy_is_refused_and_published_again(db, tmp_path, monkeypatch):
    """The published copy is no longer read back after the upload: a truncated or damaged published file must be
    refused by every other computer, which keeps its index, and the indexing computer publishes it again."""
    from sinoptik import sources
    from test_slides import _slide
    _pc(monkeypatch, tmp_path, "STORAGE")
    slide_root = tmp_path / "skener"
    names = _slide_names(6, 12)
    _slide(slide_root, names[0], "slide 0")
    db.set_setting(S.SETTING_KEY, str(slide_root))
    answers = {S.read_image(slide_root / names[0], "LABEL"): ["10741/26", "000001"]}
    ix = X.Indexer(db, Settings(), log=lambda *a: None, ocr_engine=lambda j, upside_down=False: answers[j],
                   second=str)
    ix.tick(now=1000.0)
    f = sources.current("slides")[0]
    sl, kind = f"slides-{f.id}", X.for_folder(f)
    folder = X.publish_dir(db)

    _pc(monkeypatch, tmp_path, "PATOLOG-1")
    fol = X.Follower(kind, folder)
    first = fol.check()
    fol.install(fol.fetch(first), first)
    local = localindex.index_path(kind.file)
    before = local.read_bytes()

    def mine():
        con = sqlite3.connect(str(local))
        try:
            return [r[0] for r in con.execute("SELECT folder FROM slide_index ORDER BY folder")]
        finally:
            con.close()
    assert mine() == [names[0]]

    _pc(monkeypatch, tmp_path, "STORAGE")
    _slide(slide_root, names[1], "slide 1")
    answers[S.read_image(slide_root / names[1], "LABEL")] = ["10741/26", "000002"]
    assert ix.tick(now=1000.0 + X.PASS_SECONDS)[sl]["held"]                     # a scan batch: kept back
    second = ix.tick(now=1000.0 + 2 * X.PASS_SECONDS)[sl]                         # until it is over
    assert second["changed"] and second["rows"] == 2
    published = folder / kind.file
    good = published.read_bytes()

    _pc(monkeypatch, tmp_path, "PATOLOG-1")
    for broken in (good[: len(good) // 2],                                      # cut short
                   good[:100] + bytes(b ^ 0xFF for b in good[100:164]) + good[164:]):   # damaged, same size
        published.write_bytes(broken)
        fol = X.Follower(kind, folder)
        new = fol.check()
        assert new is not None and new["sha256"] == second["sha256"]
        with pytest.raises(OSError):
            fol.fetch(new)
        assert not (localindex.index_dir() / f"{kind.file}.novi").exists()
        assert local.read_bytes() == before and mine() == [names[0]]              # the old index stays
        assert fol.have["sha256"] == first["sha256"] and not fol.broken()
        with pytest.raises(OSError):                                             # the same stamp twice
            fol.fetch(fol.check())
        assert fol.broken()
    fol.ask_republish(db)
    assert not fol.broken() and db.setting(X.REPUBLISH_KEY.format(sl))

    _pc(monkeypatch, tmp_path, "STORAGE")                                        # its next look, not yet due
    again = ix.tick(now=1000.0 + 2 * X.PASS_SECONDS + 15)[sl]
    assert again["changed"] and X.file_sha(published) == again["sha256"]
    assert ix.tick(now=1000.0 + 2 * X.PASS_SECONDS + 30) == {}                   # each request once

    _pc(monkeypatch, tmp_path, "PATOLOG-1")
    new = fol.check()
    fol.install(fol.fetch(new), new)
    assert mine() == names and fol.bad is None


def test_cut_short_upload_never_replaces_the_published_index(db, tmp_path, monkeypatch):
    _pc(monkeypatch, tmp_path, "STORAGE")
    _add_slides(_slide_names(6))
    first = X.publish(db, X.SLIDES, str(tmp_path / "skener"))
    published = X.publish_dir(db) / X.SLIDES.file
    _add_slides(_slide_names(6, 12))
    real = X.shutil.copyfile

    def cut(src, dst):
        real(src, dst)
        with open(dst, "r+b") as fh:
            fh.truncate(1000)
    monkeypatch.setattr(X.shutil, "copyfile", cut)
    with pytest.raises(OSError):
        X.publish(db, X.SLIDES, str(tmp_path / "skener"))
    assert X.file_sha(published) == first["sha256"] == X.read_stamp(X.publish_dir(db), X.SLIDES)["sha256"]
    assert sorted(p.name for p in X.publish_dir(db).iterdir()) == ["preparati.db", "preparati.json"]
    monkeypatch.setattr(X.shutil, "copyfile", real)
    assert X.publish(db, X.SLIDES, str(tmp_path / "skener"))["rows"] == 2                # tried again next pass


def test_organ_training_uses_only_a_published_copy_that_matches_its_stamp(db, tmp_path, monkeypatch):
    from sinoptik import organ_check
    _pc(monkeypatch, tmp_path, "GROSS")
    root = tmp_path / "foto"
    _photos(root)
    db.set_setting(P.SETTING_KEY, str(root))
    f = _folders(db)["photos"]
    P.FolderIndex.for_folder(f).build()
    X.publish(db, X.for_folder(f), str(root))
    published = X.publish_dir(db) / X.for_folder(f).file
    _pc(monkeypatch, tmp_path, "JAKI-PC")
    own = localindex.index_path(X.for_folder(f).file)
    own.parent.mkdir(parents=True, exist_ok=True)
    own.write_bytes(b"")
    os.utime(own, (time.time() - 3600, time.time() - 3600))   # older than the published copy, which wins
    assert organ_check.photo_folders(db)[0][2] == published
    data = published.read_bytes()
    published.write_bytes(data[:100] + bytes(b ^ 0xFF for b in data[100:164]) + data[164:])
    assert organ_check.photo_folders(db)[0][2] == own


def test_open_program_holds_a_scan_batch_and_publishes_again_on_request(qapp, db, tmp_path, monkeypatch):
    """The open program on the Storage PC: the same ten-minute rule after its own slide passes, a pass asked for
    from another computer at once, and a new publishing when a computer found the published file broken."""
    from PySide6.QtCore import QSettings
    from sinoptik import sources
    from sinoptik.engine import load_all
    from sinoptik.ui.main_window import MainWindow
    _pc(monkeypatch, tmp_path, "STORAGE")
    slide_root = tmp_path / "skener"
    slide_root.mkdir()
    db.set_setting(S.SETTING_KEY, str(slide_root))
    monkeypatch.setattr("sinoptik.ui.main_window.IndexJob", lambda *a, **k: None)
    w = MainWindow(load_all(Path(__file__).resolve().parents[1] / "protocols"), db)
    w.settings = QSettings(str(tmp_path / "storage.ini"), QSettings.IniFormat)
    f = sources.current(sources.SLIDES)[0]
    slot, kind = f"slides-{f.id}", X.for_folder(f)
    sharing = w.index_sharing
    sharing.timer.stop()

    def settle():
        sharing._pool.waitForDone(10_000)
        qapp.processEvents()
        return X.read_stamp(X.publish_dir(db), kind)
    sharing.tick()
    first = settle()
    assert sharing.modes[slot] == X.PUBLISH and first["host"] == "STORAGE"
    part = w.slide_index.index_of(f.id)
    names = _slide_names(6, 12, 15)
    part.record_ocr(names[0], "10741/26", "000001", "")
    sharing.slide_pass_done(1, f.id)                                    # a scan batch: kept back
    assert settle()["sha256"] == first["sha256"]
    sharing.slide_pass_done(0, f.id)                                    # nothing new: published at once
    over = settle()
    assert over["sha256"] != first["sha256"] and over["rows"] == 1
    part.record_ocr(names[1], "10741/26", "000002", "")
    X.request(db, X.REQUEST_KEY.format(slot))                           # asked for from another computer
    sharing.tick()
    sharing.slide_pass_done(1, f.id)
    assert settle()["rows"] == 2
    # a computer found the published file broken twice: published again at the next look
    fol = X.Follower(kind, X.publish_dir(db))
    fol.bad = (over["sha256"], 2)
    sharing.followers[slot] = fol
    sharing._failed(slot, "indeks je upravo objavljen ponovo")
    assert db.setting(X.REPUBLISH_KEY.format(slot)) and fol.bad is None
    before = settle()
    published = X.publish_dir(db) / kind.file
    data = published.read_bytes()                                       # damaged, same size: only the request
    published.write_bytes(data[:100] + bytes(b ^ 0xFF for b in data[100:164]) + data[164:])   # finds it
    sharing.tick()
    again = settle()
    assert again["published_at"] >= before["published_at"] and again["sha256"] == before["sha256"]
    assert X.file_sha(X.publish_dir(db) / kind.file) == again["sha256"]
    w.dirty = False
    sharing.stop()
    sharing._pool.waitForDone(10_000)
    w.slide_index.close() if hasattr(w.slide_index, "close") else w.slide_index.conn.close()
    w.close()
