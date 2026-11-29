"""Centar za imidžing dijagnostiku (Bojan, 29 Nov 2026; designs approved the same day): the Radiolog level sees only
the imaging window; BI-RADS v2025 report of one breast with a comment for every field; the breast diagram mirrored
by the side and linked to the findings; the patient ID is a number 1-999999, the same as in pathology and BirPIS."""
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import imaging as I  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.auth import sees_case, ui_visible  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PW = "lozinka12345"


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "img.db", {})
    yield d
    d.conn.close()


def _users(db):
    u = db.users
    return {"admin": u.create("admin", "Ana Admin", "admin", PW, must_change=False),
            "rad": u.create("rad", "Ivana Ivić", "radiologist", PW, title="dr", must_change=False),
            "rad2": u.create("rad2", "Marko Marić", "radiologist", PW, title="dr", must_change=False),
            "pat": u.create("pat", "Petar Patolog", "pathologist", PW, title="dr", must_change=False),
            "teh": u.create("teh", "Tea Tehničar", "technician", PW, must_change=False, lab="histo")}


def _complete(patient="104242", side="R", modality="us") -> dict:
    r = I.blank(patient, modality, side, "2026-11-29", "rad")
    r["axilla"] = True
    r["answers"] = {"ind_kind": "Dijagnostička obrada", "ind_sub": "— Dijagnostička: palpabilna promena",
                    "ind_clinical": "Palpabilna promena.", "cmp": "Upoređeno s prethodnim",
                    "cmp_date": "Ultrazvuk 12.05.2025.", "us_kind": "Ručni ultrazvuk", "us_pattern": "Heterogen",
                    "cat_final": I.CATEGORY_LABELS[7], "rec": ["Biopsija (tkivna dijagnoza)"],
                    "rec_biopsy": "Iglena biopsija pod ultrazvukom"}
    r["comments"] = {"us_pattern": "više u GSK"}
    f = I.new_finding(1, "Masa")
    f["values"] = {"clock": "10 h", "quadrant": I.QUADRANTS[0], "nipple_mm": "30", "depth": "Srednja trećina",
                   "size_mm": ["14", "11", "12"], "change": "Novo", "finding_cat": I.CATEGORY_LABELS[7],
                   "us_shape": "Nepravilan", "us_margin": "Neograničena: uglasta"}
    f["comments"] = {"us_margin": "uglasta prema 9 h"}
    ln = I.new_finding(2, I.LN_KIND)
    ln["values"] = {"ln_basin": "Aksilarni, nivo I", "ln_cortex": "4", "finding_cat": I.CATEGORY_LABELS[5]}
    r["findings"] = [f, ln]
    return r


# ---------------------------------------------------------------- rules
def test_patient_id_is_a_number_from_1_to_999999():
    assert I.patient_id("104242") == "104242" and I.patient_id(" 7009 ") == "7009" and I.patient_id("007009") == "7009"
    assert I.patient_id(1) == "1" and I.patient_id("999999") == "999999"
    for bad in ("", "0", "000", "1000000", "12/26", "104 242", "A1234", "12.5", None):
        with pytest.raises(I.ImagingError):
            I.patient_id(bad)


def test_clock_face_and_quadrants_are_mirrored_by_the_side():
    assert I.clock_hours("10:30 h") == 10.5 and I.clock_hours("12 h") == 12 and I.clock_hours("") is None
    assert I.clock_label(10.4) == "10:30 h" and I.clock_label(0.1) == "12 h" and I.clock_label(11.9) == "12 h"
    assert all(I.clock_label(I.clock_hours(c)) == c for c in I.CLOCKS)
    # right breast: the outer half is 6 to 12 h through 9; left breast: 12 to 6 h through 3
    assert I.quadrant_for("R", 10, 30) == I.quadrant_for("L", 2, 30) == "Gornji spoljašnji kvadrant (GSK)"
    assert I.quadrant_for("R", 2, 30) == I.quadrant_for("L", 10, 30) == "Gornji unutrašnji kvadrant (GUK)"
    assert I.quadrant_for("R", 7.5, 30) == I.quadrant_for("L", 4.5, 30) == "Donji spoljašnji kvadrant (DSK)"
    assert I.quadrant_for("R", 4.5, 30) == I.quadrant_for("L", 7.5, 30) == "Donji unutrašnji kvadrant (DUK)"
    assert I.quadrant_for("R", 9, 30) == I.quadrant_for("L", 3, 30) == "Spoljašnje centralno"
    assert I.quadrant_for("R", 12, 30) == "Gornje centralno (12 h)" and I.quadrant_for("L", 6, 30) == "Donje centralno (6 h)"
    assert I.quadrant_for("R", 10, 5) == "Retroareolarno / centralno" and I.quadrant_for("R", None) is None


def test_every_method_has_its_report_in_bi_rads_order():
    for key, m in I.MODALITIES.items():
        titles = [t for _k, t, _f in I.sections(key)]
        assert [t[:2] for t in titles] == ["1.", "2.", "3.", "4.", "6.", "7."]
        assert I.LN_KIND in m.findings and "Masa" in m.findings
        keys = [f.key for _k, _t, fields in I.sections(key) for f in fields]
        assert len(keys) == len(set(keys)), key                  # every field once (each has its own comment)
        for kind in m.findings:
            loc, desc, common = I.finding_fields(key, kind)
            fk = [f.key for f in loc + desc + common]
            assert len(fk) == len(set(fk)) and "finding_cat" in fk, (key, kind)
    # v2025 lexicon: microlobulated is no mammographic margin any more, lobulated is a shape; MR has T2 signal
    assert "Lobuliran" in I.MG_FINDINGS["Masa"][0].options
    assert not any("ikrolobul" in o for o in I.MG_FINDINGS["Masa"][1].options)
    assert any(f.key == "mr_t2" for f in I.MR_FINDINGS["Masa"])
    assert "cem" in I.LATER_MODALITIES and "cem" not in I.MODALITIES   # CEM later, shown greyed


def test_what_is_missing_before_signing():
    r = _complete()
    assert I.missing(r) == []
    empty = I.blank("", "mg", "L")
    keys = {k for k, _t in I.missing(empty)}
    assert {"patient_id", "ind_kind", "cmp", "mg_density", "findings", "cat_final", "rec"} <= keys
    r = _complete()
    r["findings"][0]["values"].pop("clock")
    r["findings"][0]["values"].pop("quadrant")
    r["findings"][1]["values"].pop("ln_basin")
    assert {"f1.clock", "f2.ln_basin"} <= {k for k, _t in I.missing(r)}
    # the final category is the most suspicious finding of this breast
    r = _complete()
    r["answers"]["cat_final"] = I.CATEGORY_LABELS[4]                 # 3 while finding 1 is 4C
    assert any("najsuspektnijeg" in t for _k, t in I.missing(r))
    r["answers"]["cat_final"] = I.CATEGORY_LABELS[0]                 # 0 (needs more imaging) stands apart
    assert I.missing(r) == []
    m = I.blank("98117", "mr", "L", "2026-11-28")
    m["answers"] = {"ind_kind": "Skrining bez simptoma", "cmp": "Nema prethodnih pregleda", "mr_fgt": "B – Raštrkano "
                    "fibroglandularno tkivo", "cat_final": I.CATEGORY_LABELS[3], "rec": ["Redovni skrining"]}
    m["no_findings"] = True
    assert [k for k, _t in I.missing(m)] == ["mr_bpe", "cat_final"]  # MR: FGT and BPE; no findings means 1


def test_report_text_carries_every_comment():
    text = I.report_text(_complete(), {"rad": "dr Ivana Ivić"})
    assert text.startswith("ULTRAZVUK DESNE DOJKE I AKSILE – ACR BI-RADS® v2025\nID pacijenta: 104242")
    assert "Radiolog: dr Ivana Ivić" in text and "Datum pregleda: 29.11.2026." in text
    assert "tkivni obrazac: heterogen (više u GSK)" in text
    assert ("Nalaz 1 – masa, desno, 10 h, GSK, 30 mm od bradavice, srednja trećina, 14 × 11 × 12 mm: oblik: nepravilan;"
            " ivica: neograničena: uglasta (uglasta prema 9 h). Novo. BI-RADS 4C.") in text
    assert "Nalaz 2 – limfni čvor, aksilarni, nivo I: debljina korteksa: 4 mm. BI-RADS 4A." in text
    assert "PROCENA: BI-RADS 4C – Visoka sumnja na malignitet" in text
    assert "PREPORUKA: Biopsija (tkivna dijagnoza); vrsta biopsije: iglena biopsija pod ultrazvukom." in text
    left = I.report_text(dict(_complete(side="L"), axilla=False, pair_id=5))
    assert left.startswith("ULTRAZVUK LEVE DOJKE –") and "levo, 10 h" in left and "(Desna dojka: zaseban izveštaj.)" in left
    html = I.report_html(_complete())
    assert "NACRT" in html and "color" not in html and "#" not in html.replace("&#", "")    # black on white paper


def test_map_points_follow_the_fields():
    r = _complete()
    pts = [I.map_point(r, f) for f in r["findings"]]
    assert pts[0] == {"n": 1, "kind": "mass", "cat": "4C", "clock": 10.0, "mm": 30.0, "depth": 1, "basin": None}
    assert pts[1] == {"n": 2, "kind": "ln", "cat": "4A", "basin": "I"}
    assert I.map_point(r, I.new_finding(3, "Kalcifikacije")) is None          # no clock yet: not drawn
    assert I.marker_kind("Nemaseno pojačanje (NME)") == "nme" and I.marker_kind("Asimetrija") == "asym"


# ---------------------------------------------------------------- the store
def test_save_finalize_and_conflict(db):
    u = _users(db)
    st = I.ImagingStore(db.conn)
    r = st.save(_complete(), u["rad"])
    assert r["id"] and r["version"] == 1 and r["status"] == "draft" and r["category"] == "4C"
    assert r["findings"][1]["kind"] == I.LN_KIND and r["comments"]["us_pattern"] == "više u GSK"
    stale = dict(r)
    r2 = st.save(dict(r, answers=dict(r["answers"], ind_clinical="Bol.")), u["rad2"])
    assert r2["version"] == 2 and r2["updated_by"] == "rad2"
    with pytest.raises(I.ConflictError):
        st.save(stale, u["rad"])                          # opened before the colleague's save
    with pytest.raises(I.ImagingError):
        st.finalize(dict(r2, findings=[]), u["rad"])      # not complete
    names = {"rad": "dr Ivana Ivić", "rad2": "dr Marko Marić"}
    fin = st.finalize(r2, u["rad"], names)
    assert fin["status"] == "final" and fin["finalized_by"] == "rad" and fin["radiologist"] == "rad"
    assert fin["report_text"].rstrip().endswith(f"Elektronski potpisao: dr Ivana Ivić, "
                                                f"{datetime.fromisoformat(fin['finalized_at']):%d.%m.%Y. %H:%M}")
    with pytest.raises(I.ConflictError):
        st.save(fin, u["rad"])                            # a signed report is not saved over
    assert [x["action"] for x in st.log(fin["id"])] == ["created", "saved", "saved", "finalized"]
    for who in ("pat", "teh"):
        with pytest.raises(I.ImagingError):
            st.save(_complete(), u[who])                  # only the radiologist and the administrator write
    with pytest.raises(I.ImagingError):
        st.save(dict(_complete(), patient_id="12/26"), u["rad"])


def test_reopen_own_signature_three_days_admin_always(db):
    u = _users(db)
    st = I.ImagingStore(db.conn)
    fin = st.finalize(st.save(_complete(), u["rad"]), u["rad"])
    assert I.may_reopen(u["rad"], fin) and I.may_reopen(u["admin"], fin)
    assert not I.may_reopen(u["rad2"], fin) and not I.may_reopen(u["pat"], fin)
    later = datetime.fromisoformat(fin["finalized_at"]) + timedelta(days=I.REOPEN_DAYS, minutes=1)
    assert not I.may_reopen(u["rad"], fin, now=later) and I.may_reopen(u["admin"], fin, now=later)
    with pytest.raises(I.ImagingError):
        st.reopen(fin["id"], u["rad2"], "greška")
    with pytest.raises(I.ImagingError):
        st.reopen(fin["id"], u["rad"], "  ")              # the reason is required
    back = st.reopen(fin["id"], u["rad"], "pogrešna strana")
    assert back["status"] == "draft" and back["report_text"] is None and back["finalized_by"] is None
    log = st.log(fin["id"])
    assert log[-1]["action"] == "reopened" and log[-1]["reason"] == "pogrešna strana"


def test_other_breast_is_its_own_report(db):
    u = _users(db)
    st = I.ImagingStore(db.conn)
    right = st.save(_complete(), u["rad"])
    left = st.pair(right["id"], u["rad"])
    assert left["side"] == "L" and left["patient_id"] == "104242" and left["modality"] == "us"
    assert left["exam_date"] == right["exam_date"] and left["axilla"] and left["pair_id"] == right["id"]
    assert st.get(right["id"])["pair_id"] == left["id"]
    assert left["answers"]["ind_kind"] == "Dijagnostička obrada" and left["answers"]["us_kind"] == "Ručni ultrazvuk"
    assert "cat_final" not in left["answers"] and "us_pattern" not in left["answers"] and left["findings"] == []
    assert st.pair(right["id"], u["rad"])["id"] == left["id"]          # one other breast, not two
    with pytest.raises(I.ImagingError):
        st.save(dict(left, side="R"), u["rad"])           # the pair stays right and left of the same patient
    with pytest.raises(I.ImagingError):
        st.save(dict(left, patient_id="5"), u["rad"])
    assert [x["id"] for x in st.list("1042")] == [left["id"], right["id"]] and st.list("5") == []
    assert len(st.of_patient("104242")) == 2


def test_table_is_made_when_first_needed_without_a_schema_bump(db):
    from sinoptik.db import SCHEMA_VERSION
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "imaging_reports" not in names
    I.ImagingStore(db.conn)
    I.ImagingStore(db.conn)                               # a second PC: nothing happens
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"imaging_reports", "imaging_log"} <= names
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


# ---------------------------------------------------------------- levels and workplaces
def test_radiologist_sees_only_the_imaging_centre(db):
    u = _users(db)
    rad = u["rad"]
    assert rad.role_label == "Radiolog" and rad.can("imaging")
    assert not any(rad.can(p) for p in ("read", "edit", "gross", "lab_order", "lab_work", "print", "search"))
    case = {"created_by": "rad", "prepared_by": None, "finalized_by": None, "assigned_to": "rad"}
    assert sees_case(rad, {**case, "created_by": "pat", "assigned_to": "pat"}) is False
    assert ui_visible(rad, "imaging") and not ui_visible(rad, "new_case") and not ui_visible(rad, "lab")
    assert not ui_visible(u["pat"], "imaging") and ui_visible(u["admin"], "imaging")
    assert u["rad"] not in db.users.signers()            # never on the pathology pick list of who signs


def test_imaging_workplace(db):
    u = _users(db)
    W.set_current(W.IMAGING)
    assert W.refusal(u["rad"]) is None and W.refusal(u["admin"]) is None
    assert W.refusal(u["pat"]) and W.refusal(u["teh"])
    assert ui_visible(u["rad"], "imaging") and ui_visible(u["admin"], "lab_board")
    for role in (W.GROSSING, W.MAKROSKOP, W.PATHOLOGIST, W.LAB, W.STORAGE, W.STRONG):
        W.set_current(role)
        why = W.refusal(u["rad"])
        assert why and "Imidžing" in why, role             # the radiologist is told where to sign in
    W.set_current(None)
    assert W.refusal(u["rad"]) is None


def test_main_opens_the_imaging_window_for_the_radiologist():
    main = (ROOT / "main.py").read_text(encoding="utf-8")
    assert 'elif user.role == "radiologist"' in main and "ImagingWindow(db, user, standalone=True" in main
    assert "theme.add_menu(umenu" in (ROOT / "sinoptik" / "ui" / "imaging_window.py").read_text(encoding="utf-8")


# ---------------------------------------------------------------- the window
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(db, qapp):
    from sinoptik.ui.imaging_window import ImagingWindow
    u = _users(db)
    w = ImagingWindow(db, u["rad"], standalone=False)
    w.users_ = u
    yield w
    w.dirty = False
    w.close()
    w.deleteLater()


def _fill(w, patient="104242"):
    w.f_patient.setText(patient)
    w._changed()
    f = w.form
    f.rows["ind_kind"].set_value("Dijagnostička obrada")
    f.rows["cmp"].set_value("Nema prethodnih pregleda")
    f.rows["us_pattern"].set_value("Heterogen")
    f.rows["us_pattern"].set_comment("više u GSK")
    card = f.add_finding("Masa")
    card.set_values(clock="10 h", nipple_mm="30", quadrant=I.QUADRANTS[0], finding_cat=I.CATEGORY_LABELS[7])
    f.rows["cat_final"].set_value(I.CATEGORY_LABELS[7])
    f.rows["rec"].set_value(["Biopsija (tkivna dijagnoza)"])
    w._changed()
    return card


def test_window_writes_saves_and_signs(win, monkeypatch):
    import sinoptik.ui.imaging_window as IW
    assert win.mod_buttons["us"].isChecked() and win.side_buttons["R"].isChecked()
    assert win.f_rad.currentData() == "rad" and "Nedostaje (" in win.tabs.tabText(2)
    _fill(win)
    assert win.tabs.tabText(2) == "Nedostaje" and win.dirty
    assert "tkivni obrazac: heterogen (više u GSK)" in win.text.toPlainText()
    assert win.save() and win.report["id"] and not win.dirty
    assert win.list.count() == 1 and "104242 · Ultrazvuk · desna" in win.list.item(0).text()
    monkeypatch.setattr(IW, "confirm_password", lambda *a, **k: True)
    monkeypatch.setattr(IW.QMessageBox, "question", lambda *a, **k: IW.QMessageBox.No)
    win.finalize()
    assert win.report["status"] == "final" and not win.a_save.isEnabled() and not win.f_patient.isEnabled()
    assert win.a_reopen.isVisible() and win.a_reopen.isEnabled()          # own signature, within 3 days
    assert not win.form.rows["cat_final"].edits[0].isEnabled()
    assert "Elektronski potpisao: dr Ivana Ivić" in win.text.toPlainText()


def test_window_refuses_to_sign_an_incomplete_report(win, monkeypatch):
    import sinoptik.ui.imaging_window as IW
    shown = []
    monkeypatch.setattr(IW.QMessageBox, "warning", lambda *a, **k: shown.append(a[2]))
    monkeypatch.setattr(IW, "confirm_password", lambda *a, **k: pytest.fail("no signature when incomplete"))
    win.f_patient.setText("7009")
    win._changed()
    win.finalize()
    assert shown and "Nedostaje" in shown[0] and win.tabs.currentIndex() == 2
    assert win.form.rows["ind_kind"].property("missing") is True


def test_the_other_breast_from_the_window(win, monkeypatch):
    _fill(win)
    win.other_breast()
    assert win.report["side"] == "L" and win.side_buttons["L"].isChecked() and win.report["pair_id"]
    assert win.form.rows["ind_kind"].value() == "Dijagnostička obrada" and win.form.cards == []
    assert win.map.side == "L" and "zaseban" in win.state_banner.text()
    assert win.list.count() == 2


def test_diagram_click_places_the_selected_finding(win):
    card = _fill(win)
    win.place_btn.setChecked(True)
    m = win.map
    for side in ("R", "L"):                                # the drawing is mirrored: the point comes back the same
        m.set_side(side)
        for h, mm in ((10, 30), (2, 55), (7.5, 20)):
            hh, back, basin = m.locate(m.point_for(h, mm))
            assert basin == "" and abs(hh - h) < 1e-6 and abs(back - mm) < 1e-6
    m.set_side("R")
    win.select_finding(card.finding["n"])
    win._map_placed(2.1, 41, "")
    v = card.finding["values"]
    assert v["clock"] == "2 h" and v["nipple_mm"] == "40" and v["quadrant"] == "Gornji unutrašnji kvadrant (GUK)"
    assert card.rows["clock"].value() == "2 h"
    win._map_placed(-1, -1, "Aksilarni, nivo II")          # a nodal region is not for a mass
    assert "ln_basin" not in card.finding["values"]
    win.place_new = True
    win._map_placed(-1, -1, "Aksilarni, nivo II")          # a click on a region adds a lymph node there
    ln = win.form.cards[-1]
    assert ln.finding["kind"] == I.LN_KIND and ln.finding["values"]["ln_basin"] == "Aksilarni, nivo II"
    assert not win.place_btn.isChecked()
    # the right breast's upper outer quadrant becomes the left one's upper inner when the side is changed
    card.set_values(clock="10 h", quadrant=I.quadrant_for("R", 10, 40))
    win.side_buttons["L"].setChecked(True)
    assert card.finding["values"]["quadrant"] == "Gornji unutrašnji kvadrant (GUK)" and win.map.side == "L"


def test_method_change_keeps_the_indication(win, monkeypatch):
    import sinoptik.ui.imaging_window as IW
    _fill(win)
    monkeypatch.setattr(IW.QMessageBox, "question", lambda *a, **k: IW.QMessageBox.Yes)
    win.mod_buttons["mg"].setChecked(True)
    assert win.form.modality == "mg" and "mg_density" in win.form.rows and "us_pattern" not in win.form.rows
    assert win.form.rows["ind_kind"].value() == "Dijagnostička obrada"
    assert win.form.cards[0].finding["kind"] == "Masa" and win.form.cards[0].finding["values"]["clock"] == "10 h"
    assert win.text.toPlainText().startswith("MAMOGRAFIJA DESNE DOJKE")


def test_forced_restart_keeps_the_draft_without_asking(win, monkeypatch):
    import sinoptik.ui.imaging_window as IW

    class Watcher:
        restarting = True
    _fill(win, "231031")
    win._update_watcher = Watcher()
    monkeypatch.setattr(IW.QMessageBox, "question", lambda *a, **k: pytest.fail("no question during the restart"))
    win.close()
    assert [r["patient_id"] for r in win.store.list()] == ["231031"]


def test_admin_opens_the_centre_from_the_reporting_window():
    src = (ROOT / "sinoptik" / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert '"imaging": [self.a_imaging]' in src and "ImagingWindow(self.db, self.user, standalone=False" in src
