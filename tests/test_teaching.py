"""Nastavna zbirka (teaching collection): entries made from a saved case with a title, diagnosis prefilled from the
report, organ system, tags, note and chosen photos and slides; search by diagnosis, organ system and tag; anonymity
(no PH number, patient ID or date for viewers, the source case only for the adder and the Administrator, texts with
the number refused, slides without their label); pictures that are gone; who may add, edit, remove and look; the
live refresh area; the windows."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import auth  # noqa: E402
from sinoptik import dbmerge  # noqa: E402
from sinoptik import live  # noqa: E402
from sinoptik import teaching as T  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402
from sinoptik.ui import dbguard  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RES = "breast_invasive_res"
DX = "Invazivni lobularni karcinom, klasični; Gradus 2 (zbir skorova 6 ili 7)"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    mk = lambda n, full, role: db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False)
    return {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist"),
            "pat2": mk("pat2", "Pera Drugi", "pathologist"), "rez": mk("rez", "Rade Rezident", "resident"),
            "teh": db.users.create("teh", "Tea Tehnicar", "technician", "lozinka-1234", must_change=False,
                                   lab="histo")}


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "t.db", protocols)
    return db, _users(db)


def res_answers():
    return {"laterality": "left", "histologic_type": "ilc_classic", "overall_grade": "g2", "pt": "pT1c", "pn": "pN0"}


def _save(db, protocols, number="160/26", patient="H-7781", status="final", user=None):
    meta = {"case_number": number, "patient_id": patient, "pathologist": ""}
    return db.save(None, meta, protocols[RES], res_answers(), "tekst", status, user=user)


def _fields(**kw):
    f = {"title": "Lobularni karcinom", "diagnosis": DX, "organ": "Dojka", "tags": "retko, E-kadherin",
         "note": "Obratiti pažnju na rast u nizu."}
    f.update(kw)
    return f


def _jpeg(path: Path, w=40, h=30) -> Path:
    from PySide6.QtGui import QImage
    img = QImage(w, h, QImage.Format_RGB888)
    img.fill(0x808080)
    path.parent.mkdir(parents=True, exist_ok=True)
    assert img.save(str(path), "JPG")
    return path


# ---------------------------------------------------------------- tables, permissions, live area
def test_tables_without_a_schema_number_live_area_and_local_import_label(env, protocols):
    db, u = env
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"teach_entries", "teach_items"} <= tables
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert live.TEACHING in live.AREAS and live.TEACHING in live.counters(db.conn)
    case = _save(db, protocols, user=u["pat"])
    before = live.counters(db.conn)
    T.add(db.conn, case, _fields(), [{"kind": T.PHOTO, "ref": "/x/a.jpg", "caption": "Deo 1"}], u["pat"])
    after = live.counters(db.conn)
    assert after[live.TEACHING] > before[live.TEACHING]           # the other PCs redraw the collection
    assert dbmerge.LABELS["teach_entries"] == dbmerge.LABELS["teach_items"] == "nastavna zbirka"


def test_who_may_look_add_and_where():
    assert auth.PERMISSIONS["teaching"] == {"admin", "pathologist", "resident"}
    assert auth.PERMISSIONS["teaching_add"] == {"admin", "pathologist"}
    assert auth.UI_OPTIONS["teaching"] == ("teaching",) and auth.UI_OPTIONS["teaching_add"] == ("teaching_add",)
    assert {"teaching", "teaching_add"} <= W.ROLE_OPTIONS[W.PATHOLOGIST]
    assert "teaching" not in W.ROLE_OPTIONS[W.LAB]


def test_add_change_remove_who_may_and_the_audit(env, protocols):
    db, u = env
    case = _save(db, protocols, user=u["pat"])
    with pytest.raises(T.TeachingError):
        T.add(db.conn, case, _fields(), (), u["rez"])                  # residents only look
    with pytest.raises(T.TeachingError):
        T.add(db.conn, case, _fields(title=" "), (), u["pat"])          # a title is needed
    with pytest.raises(T.TeachingError):
        T.add(db.conn, 9999, _fields(), (), u["pat"])                   # a saved case only
    items = [{"kind": T.PHOTO, "ref": "/f/1.jpg", "caption": "Deo 1"},
             {"kind": T.PHOTO, "ref": "/f/1.jpg", "caption": "twice"},  # the same picture once
             {"kind": T.SLIDE, "ref": "2:slide-A", "path": "/s/slide-A", "caption": "Kalup 2", "turned": 1},
             {"kind": "video", "ref": "/f/2.mp4"}]
    eid = T.add(db.conn, case, _fields(tags="retko; Retko, E-kadherin"), items, u["pat"])
    e = T.entry(db.conn, eid)
    assert e["tags"] == "retko, E-kadherin" and e["added_name"] == "dr Petar Patolog"
    assert [(i["kind"], i["ref"], i["turned"]) for i in T.items(db.conn, eid)] == \
        [(T.PHOTO, "/f/1.jpg", 0), (T.SLIDE, "2:slide-A", 1)]
    assert T.may_edit(e, u["pat"]) and T.may_edit(e, u["admin"])
    assert not T.may_edit(e, u["pat2"]) and not T.may_edit(e, u["rez"])
    with pytest.raises(T.TeachingError):
        T.update(db.conn, eid, _fields(title="Tuđe"), None, u["pat2"])
    T.update(db.conn, eid, _fields(title="Novi naslov"), None, u["admin"])  # the pictures stay
    assert T.entry(db.conn, eid)["title"] == "Novi naslov" and len(T.items(db.conn, eid)) == 2
    T.update(db.conn, eid, _fields(), items[:1], u["pat"])
    assert len(T.items(db.conn, eid)) == 1
    with pytest.raises(T.TeachingError):
        T.remove(db.conn, eid, u["pat2"])
    T.remove(db.conn, eid, u["pat"])
    assert T.entry(db.conn, eid) is None and T.items(db.conn, eid) == []
    actions = [r[0] for r in db.conn.execute("SELECT action FROM audit WHERE case_id=? AND action LIKE 'nastavna%'"
                                             " ORDER BY id", (case,))]
    assert actions == ["nastavna zbirka: dodat", "nastavna zbirka: izmenjen", "nastavna zbirka: izmenjen",
                       "nastavna zbirka: uklonjen"]
    assert db.get(case)["status"] == "final"                          # the report is untouched


def test_texts_with_the_case_number_or_patient_id_are_refused(env, protocols):
    db, u = env
    case = _save(db, protocols, number="160/26", patient="H-7781", user=u["pat"])
    for bad in (_fields(title="Slučaj 160/26"), _fields(note="vidi 160-26"), _fields(tags="160/2026"),
                _fields(diagnosis=f"{DX} H-7781"), _fields(note="pacijent h-7781")):
        with pytest.raises(T.TeachingError, match="anonimna"):
            T.add(db.conn, case, bad, (), u["pat"])
    T.add(db.conn, case, _fields(note="1160/26 i 160/261 nisu ovaj broj; tumor 16 mm"), (), u["pat"])
    assert T.safe_caption("Deo 1 · 02 · presek", "160/26", "H-7781", "F1") == "Deo 1 · 02 · presek"
    assert T.safe_caption("160-26_3", "160/26", "H-7781", "F1") == "F1"            # a file name with the number
    assert T.safe_caption("12.11.2026. 10:15", "160/26", "", "F1") == "F1"          # a date
    assert T.safe_caption("123/25 deo", "160/26", "", "F1") == "F1"                 # any case number


def test_prefill_from_the_saved_report(env, protocols):
    db, u = env
    case = _save(db, protocols, status="draft", user=u["pat"])          # drafts may be added too
    d = T.case_defaults(db.conn, protocols, case)
    assert d == {"diagnosis": DX, "organ": "Dojka", "title": "Dojka"}
    assert T.case_defaults(db.conn, protocols, 4242) == {"diagnosis": "", "organ": "", "title": ""}


def test_search_by_diagnosis_organ_and_tag(env, protocols):
    db, u = env
    a = _save(db, protocols, number="170/26", user=u["pat"])
    b = _save(db, protocols, number="171/26", user=u["pat2"])
    e1 = T.add(db.conn, a, _fields(), [{"kind": T.PHOTO, "ref": "/p/1.jpg"}, {"kind": T.SLIDE, "ref": "s1"},
                                      {"kind": T.SLIDE, "ref": "s2"}], u["pat"])
    e2 = T.add(db.conn, b, _fields(title="Ćelijski tumor", diagnosis="Tumor granularnih ćelija", organ="Koža",
                                  tags="Retko, koža"), (), u["pat2"])
    assert [e["id"] for e in T.search(db.conn)] == [e2, e1]                         # newest first
    assert [e["id"] for e in T.search(db.conn, "celij")] == [e2]                    # no diacritics needed
    assert [e["id"] for e in T.search(db.conn, "LOBULARNI klasicni")] == [e1]       # every word, any case
    assert [e["id"] for e in T.search(db.conn, organ="dojka")] == [e1]
    assert [e["id"] for e in T.search(db.conn, tag="RETKO")] == [e2, e1]
    assert [e["id"] for e in T.search(db.conn, tag="koža")] == [e2]
    r = T.search(db.conn, "lobularni")[0]
    assert (r["n_photos"], r["n_slides"]) == (1, 2)
    assert T.organs(db.conn) == ["Dojka", "Koža"] and T.all_tags(db.conn) == ["E-kadherin", "koža", "retko"]


def test_source_only_for_the_adder_and_the_administrator(env, protocols):
    db, u = env
    case = _save(db, protocols, number="180/26", user=u["pat"])
    eid = T.add(db.conn, case, _fields(), (), u["pat"])
    e = T.entry(db.conn, eid)
    assert T.source_line(db.conn, e, u["pat"]) == "Izvorni slučaj: 180/26 · dodao dr Petar Patolog"
    assert T.source_line(db.conn, e, u["admin"]).startswith("Izvorni slučaj: 180/26")
    assert T.source_line(db.conn, e, u["pat2"]) == "" and T.source_line(db.conn, e, u["rez"]) == ""
    db.conn.execute("DELETE FROM cases WHERE id=?", (case,))
    assert T.source_line(db.conn, e, u["pat"]).startswith("Izvorni slučaj više ne postoji")
    assert T.entry(db.conn, eid) is not None                          # the entry itself stays


def test_pictures_that_are_gone(tmp_path):
    photo = _jpeg(tmp_path / "f" / "1.jpg")
    slide = tmp_path / "s" / "slide-A"
    slide.mkdir(parents=True)
    assert T.item_available({"kind": T.PHOTO, "ref": str(photo)})
    assert not T.item_available({"kind": T.PHOTO, "ref": str(tmp_path / "gone.jpg")})
    assert T.item_available({"kind": T.SLIDE, "ref": "slide-A", "path": str(slide)})   # where it was added
    assert not T.item_available({"kind": T.SLIDE, "ref": "slide-B", "path": str(tmp_path / "s" / "slide-B")})
    assert not T.item_available({"kind": T.SLIDE, "ref": "slide-C", "path": None})


# ---------------------------------------------------------------- the windows (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def window(qapp, protocols, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox
    import sinoptik.ui.main_window as MW
    from sinoptik.ui import communications as comm_ui
    told = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: told.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    made = []

    def make(db, user):
        w = MW.MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        w.told = told
        made.append(w)
        return w
    yield make
    from PySide6.QtCore import QThreadPool
    QThreadPool.globalInstance().waitForDone(10000)
    for w in made:
        comm_ui.close_offer(w)
        w.dirty = False
        tw = getattr(w, "_teach_window", None)
        if tw is not None:
            tw.close()
        w.close()
        for f in w.findChildren(MW._ActivityFilter):
            QApplication.instance().removeEventFilter(f)


def _settle():
    from PySide6.QtCore import QThreadPool
    from PySide6.QtWidgets import QApplication
    QThreadPool.globalInstance().waitForDone(10000)
    QApplication.processEvents()


def _fill_panels(w, tmp_path):
    """What the photo and slide panels would show for the open case: two photos (one named with the number), a
    video, a slide and a '?' maybe-slide."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QListWidgetItem
    from sinoptik import slides as S
    p1 = _jpeg(tmp_path / "foto" / "160-26_1.jpg")
    p2 = _jpeg(tmp_path / "foto" / "presek.jpg")
    for path, text in ((p1, "160-26_1\n12.12.2026. 10:00"), (p2, "Deo 1 · 02 · presek\n12.12.2026. 10:01"),
                       (tmp_path / "foto" / "v.mp4", "v\n12.12.2026. 10:02")):
        li = QListWidgetItem(text)
        li.setData(Qt.UserRole, str(path))
        w.photo_panel.view.addItem(li)
    sdir = tmp_path / "skener" / "slide-2026-12-12T10-00-00-R1-S1"
    sdir.mkdir(parents=True)
    sl = S.Slide("slide-2026-12-12T10-00-00-R1-S1", sdir, None, "160/26", "2", "ocr", rotated=True)
    maybe = S.Slide("slide-maybe", tmp_path / "skener" / "slide-maybe", None, "161/26", "1", "ocr")
    w.slide_panel._slides = {sl.folder: sl, maybe.folder: maybe}
    w.slide_panel._maybe = {maybe.folder}
    for s in (sl, maybe):
        li = QListWidgetItem(s.caption)
        li.setData(Qt.UserRole, s.folder)
        w.slide_panel.view.addItem(li)
    return p1, p2, sdir


def test_add_from_the_reporting_window(window, env, protocols, monkeypatch, tmp_path):
    from sinoptik.ui import teaching as UI
    db, u = env
    case = _save(db, protocols, number="160/26", user=u["pat"])
    w = window(db, u["pat"])
    assert w.shows("teaching") and w.shows("teaching_add")
    assert w.a_teach_add.isVisible() and w.a_teach_window.isVisible() and not w.a_teach_add.isEnabled()
    UI.add_case(w)
    assert w.told[-1] == "Sačuvajte slučaj pre dodavanja u nastavnu zbirku."
    w.open_case(case)
    assert w.a_teach_add.isEnabled()
    p1, p2, sdir = _fill_panels(w, tmp_path)
    choices = UI.case_choices(w, "160/26", "H-7781")
    assert [(c["kind"], c["caption"]) for c in choices] == [(T.PHOTO, "Fotografija 1"),
                                                            (T.PHOTO, "Deo 1 · 02 · presek"), (T.SLIDE, "Kalup 2")]
    assert choices[2]["turned"] == 1 and choices[2]["path"] == str(sdir)
    seen = {}

    def exec_(dlg):
        seen["dx"], seen["organ"] = dlg.diagnosis.text(), dlg.organ.currentText()
        seen["warning"] = dlg.photo_warning.text()
        dlg.title.setText("Lobularni karcinom")
        dlg.tags.setText("retko")
        dlg.photos.item(1).setCheckState(UI.Qt.Checked)
        dlg.slides.item(0).setCheckState(UI.Qt.Checked)
        return 1
    monkeypatch.setattr(UI.EntryDialog, "exec", exec_)
    eid = UI.add_case(w)
    assert seen == {"dx": DX, "organ": "Dojka", "warning": T.PHOTO_WARNING}
    assert [(i["kind"], i["ref"]) for i in T.items(db.conn, eid)] == [(T.PHOTO, str(p2)),
                                                                     (T.SLIDE, "slide-2026-12-12T10-00-00-R1-S1")]
    calls = iter(["Slučaj 160/26", "Lobularni"])

    def exec_bad(dlg):                                  # refused once, then saved with a clean title
        dlg.title.setText(next(calls))
        return 1
    monkeypatch.setattr(UI.EntryDialog, "exec", exec_bad)
    eid2 = UI.add_case(w)
    assert "anonimna" in w.told[-1] and T.entry(db.conn, eid2)["title"] == "Lobularni"


def test_resident_looks_technician_sees_nothing(window, env, protocols):
    from sinoptik.ui import teaching as UI
    db, u = env
    case = _save(db, protocols, number="190/26", user=u["pat"])
    T.add(db.conn, case, _fields(), (), u["pat"])
    w = window(db, u["rez"])
    assert w.a_teach_window.isVisible() and not w.a_teach_add.isVisible()
    assert UI.add_case(w) is None
    cw = UI.show_window(w)
    assert cw is not None and len(cw.rows) == 1
    assert cw.b_edit.isHidden() and cw.b_remove.isHidden() and cw.l_source.isHidden() and cw.b_open.isHidden()
    t = window(db, u["teh"])
    assert not t.shows("teaching") and not t.a_teach_window.isVisible() and UI.show_window(t) is None


def test_collection_window_quiz_source_missing_pictures_edit_remove(window, env, protocols, monkeypatch, tmp_path):
    from sinoptik.ui import teaching as UI
    db, u = env
    case = _save(db, protocols, number="200/26", user=u["pat"])
    other = _save(db, protocols, number="201/26", user=u["pat2"])
    photo = _jpeg(tmp_path / "f" / "presek.jpg")
    sdir = tmp_path / "s" / "slide-X"
    sdir.mkdir(parents=True)
    eid = T.add(db.conn, case, _fields(), [{"kind": T.PHOTO, "ref": str(photo), "caption": "Deo 1"},
                                          {"kind": T.PHOTO, "ref": str(tmp_path / "gone.jpg"), "caption": "Deo 2"},
                                          {"kind": T.SLIDE, "ref": "slide-X", "path": str(sdir),
                                           "caption": "Kalup 1"}], u["pat"])
    e2 = T.add(db.conn, other, _fields(title="Tumor granularnih ćelija", diagnosis="Tumor granularnih ćelija",
                                       organ="Koža", tags="koža"), (), u["pat2"])
    w = window(db, u["pat"])
    cw = UI.show_window(w)
    assert [r["id"] for r in cw.rows] == [e2, eid]
    cw.search.setText("granular")
    cw._typed.flush()                                                 # the search waits for a pause in typing
    assert [r["id"] for r in cw.rows] == [e2]
    assert cw.l_source.isHidden() and cw.b_edit.isHidden()            # not his: no source, no edit
    cw.search.setText("")
    cw._typed.flush()
    cw.tag.setCurrentIndex(cw.tag.findData("retko"))
    assert [r["id"] for r in cw.rows] == [eid]
    assert cw.current["id"] == eid and not cw.l_source.isHidden()
    assert cw.l_source.text() == "Izvorni slučaj: 200/26 · dodao dr Petar Patolog" and not cw.b_edit.isHidden()
    _settle()
    assert cw.photos.count() == 2 and cw.slides.count() == 1
    assert not cw.photos.item(0).icon().isNull()                      # the photo's thumbnail
    assert T.NOT_AVAILABLE in cw.photos.item(1).text() and not cw.l_missing.isHidden()
    texts = " ".join([cw.l_title.text(), cw.l_dx.text(), cw.l_meta.text(), cw.note.toPlainText()]
                     + [cw.table.item(0, c).text() for c in range(cw.table.columnCount())])
    assert "200/26" not in texts and "H-7781" not in texts           # nothing that names the case
    # the quiz
    cw.hide_dx.setChecked(True)
    assert cw.table.item(0, 1).text() == UI.HIDDEN and cw.l_title.text() == UI.HIDDEN
    assert cw.note.toPlainText() == "" and cw.b_show.isEnabled()
    # TE3: the quiz hides the organ system and the tags too, in the list and in the entry
    assert cw.table.item(0, 2).text() == UI.HIDDEN and cw.table.item(0, 3).text() == UI.HIDDEN
    assert "Dojka" not in cw.l_meta.text() and "retko" not in cw.l_meta.text()
    cw.reveal()
    assert cw.table.item(0, 1).text() == DX and "Lobularni" in cw.l_title.text() and not cw.b_show.isEnabled()
    # one picture: the photo; the slide without its label, with SlideViewer and its note
    d = cw.open_item(T.PHOTO, 0)
    assert dbguard.wait()                                             # the picture is read in a worker thread
    assert d is not None and not d.img.isNull() and d.viewer_btn is None
    d.close()
    gone = cw.open_item(T.PHOTO, 1)
    assert dbguard.wait()
    assert T.NOT_AVAILABLE in gone.state.text()
    gone.close()
    s = cw.open_item(T.SLIDE, 0)                                      # the adder already knows the case
    assert s.viewer_btn is not None and s.viewer_btn.toolTip() == T.VIEWER_NOTE
    s.close()
    opened = []
    cw.open_case = opened.append
    cw.open_source()
    assert opened == [case]

    def exec_(dlg):
        dlg.tags.setText("retko, lobularni")
        dlg.photos.item(1).setCheckState(UI.Qt.Unchecked)            # the photo that is gone goes out
        return 1
    monkeypatch.setattr(UI.EntryDialog, "exec", exec_)
    cw.edit()
    assert T.entry(db.conn, eid)["tags"] == "retko, lobularni"
    assert [i["caption"] for i in T.items(db.conn, eid)] == ["Deo 1", "Kalup 1"]
    cw.remove()
    assert T.entry(db.conn, eid) is None


def test_slide_pictures_never_read_the_label(monkeypatch, qapp, tmp_path):
    """Thumbnails and the preview of the collection use only the processed scan, never the label, the whole glass
    or the macro photo (they carry the case number)."""
    from sinoptik import slides as S
    from sinoptik.ui import teaching as UI
    read = []
    monkeypatch.setattr(S, "read_image", lambda d, kind="LABEL": read.append(kind))
    tiles = []
    monkeypatch.setattr(S, "scan_tiles", lambda d, side=0: tiles.append(side))
    sdir = tmp_path / "s" / "slide-Y"
    sdir.mkdir(parents=True)
    assert UI.slide_thumb(sdir, True, None).isNull()                  # no scan: no picture (not the label)
    d = UI.PictureDialog({"kind": T.SLIDE, "ref": "slide-Y", "path": str(sdir), "caption": "Kalup 1", "turned": 0})
    assert dbguard.wait()
    assert d.img.isNull() and tiles and read == []
    d.close()


def test_anonymous_viewers_get_no_slideviewer_and_plain_text(window, env, protocols, monkeypatch, tmp_path):
    """TE3 (code review of v0.152.1): SlideViewer shows the label with the PH number, so a colleague or a resident who
    does not see the source case gets only BRPIS's tissue picture; what was typed is shown as plain text; „Otvori
    izvorni slučaj” follows whether the case exists, not the words of the line."""
    from sinoptik.ui import teaching as UI
    db, u = env
    case = _save(db, protocols, number="210/26", user=u["pat"])
    sdir = tmp_path / "s" / "slide-Z"
    sdir.mkdir(parents=True)
    eid = T.add(db.conn, case, _fields(title="<b>Velik</b> &amp; <i>tumor</i>", diagnosis="<u>Lobularni</u>",
                                       organ="<i>Dojka</i>", tags="<b>retko</b>"),
                [{"kind": T.SLIDE, "ref": "slide-Z", "path": str(sdir), "caption": "Kalup 1"}], u["pat"])
    assert T.may_open_viewer(T.entry(db.conn, eid), u["pat"]) and T.may_open_viewer(T.entry(db.conn, eid), u["admin"])
    assert not T.may_open_viewer(T.entry(db.conn, eid), u["pat2"])
    assert not T.may_open_viewer(T.entry(db.conn, eid), u["rez"])
    w = window(db, u["pat2"])
    cw = UI.show_window(w)
    assert cw.current["id"] == eid
    for lab in (cw.l_title, cw.l_dx, cw.l_meta, cw.l_source):
        assert lab.textFormat() == UI.Qt.PlainText
    assert cw.l_title.text() == "<b>Velik</b> &amp; <i>tumor</i>" and "<u>Lobularni</u>" in cw.l_dx.text()
    assert "<i>Dojka</i>" in cw.l_meta.text() and "<b>retko</b>" in cw.l_meta.text()
    s = cw.open_item(T.SLIDE, 0)
    dbguard.wait()
    assert s.viewer_btn is None and s.viewer_note.text() == T.NO_VIEWER_NOTE
    opened = []
    monkeypatch.setattr("sinoptik.ui.slides.open_in_viewer", lambda *a, **k: opened.append(a))
    s.open_viewer()                                                    # even called directly: nothing opens
    assert opened == []
    s.close()
    # the adder: the source line is there while the case exists, the button follows the data
    assert T.source_info(db.conn, T.entry(db.conn, eid), u["pat"]) == ("Izvorni slučaj: 210/26 · dodao dr Petar "
                                                                       "Patolog", True)
    db.conn.execute("DELETE FROM cases WHERE id=?", (case,))
    db.conn.commit()
    text, exists = T.source_info(db.conn, T.entry(db.conn, eid), u["pat"])
    assert text.startswith("Izvorni slučaj više ne postoji") and exists is False
