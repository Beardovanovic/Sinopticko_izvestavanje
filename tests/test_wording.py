"""v0.50: wording suggestions learned from signed reports (sinoptik/wording.py, schema 13).

Bojan, 27 Nov 2026: per pathologist (and department-wide) the program proposes the Makroskopski opis and, on the
benign templates, the Mikroskopski opis, from the texts he signed, with the protocol data filled in; most used
wording for 6, 12 and 24 months; it keeps learning from every signed report. The gross text counts for the
pathologist who signed it. Nothing patient-specific travels from one report into another."""
import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import wording  # noqa: E402
from sinoptik import wording_model as wm  # noqa: E402
from sinoptik.auth import UNASSIGNED, AuthError, ui_visible  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
GROSS_A = ("Primljen isečak debelog creva dužine 25 cm, dimenzija 25 x 6 x 4 cm, mase 120 g. Broj 1234/26 od "
           "12.3.2026. Na preseku tumor 3 x 2 cm, 3,5 cm od distalne margine. Kalupisano u 5 kaseta (A1-A5).")


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    def mk(name, full, role, **kw):
        return db.users.create(name, full, role, "lozinka-1234", title="dr", must_change=False, **kw)
    return (mk("admin", "Ana Admin", "admin"), mk("pat", "Petar Patolog", "pathologist"),
            mk("pat2", "Vera Druga", "pathologist"), mk("rez", "Rade Rezident", "resident"),
            db.users.create("teh", "Tina Tehničar", "technician", "lozinka-1234", must_change=False, lab="histo"))


def _sign(db, protocol, answers, user, number, signed_at=None):
    cid = db.save(None, {"case_number": number, "patient_id": "P-" + number, "pathologist": ""}, protocol,
                  answers, "x", "final", user=user)
    if signed_at:
        db.conn.execute("UPDATE cases SET finalized_at=? WHERE id=?", (signed_at, cid))
        db.conn.execute("UPDATE wording_docs SET signed_at=? WHERE case_id=?", (signed_at, cid))
        db.conn.commit()
    return cid


def _ago(days):
    return (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")


# ---------------------------------------------------------------- masking and filling (no database)
def test_mask_leaves_no_number_date_or_case_number():
    m = wording.mask(GROSS_A + " Dva fragmenta i 3 bloka; 0,5 mm; ID 778899.")
    assert not re.search(r"\d", m), m
    for slot in ("⟦DUZ:mm⟧", "⟦DIM:mm⟧", "⟦MASA:g⟧", "⟦BROJ_SLUCAJA⟧", "⟦DATUM⟧", "⟦CNT:kaseta⟧", "⟦KASETA⟧",
                 "⟦CNT:fragment⟧", "⟦CNT:blok⟧", "⟦MERA:mm⟧", "⟦N⟧"):
        assert slot in m, slot
    assert "distalne margine" in m and "isečak debelog creva" in m


def test_serbian_count_agreement():
    assert [wording.plural(n, "blok") for n in (1, 2, 4, 5, 11, 12, 21, 22, 25, 101)] == \
        ["blok", "bloka", "bloka", "blokova", "blokova", "blokova", "blok", "bloka", "blokova", "blok"]
    assert wording.plural(1, "kaseta", "acc") == "kasetu" and wording.plural(3, "kaseta") == "kasete"
    assert wording.plural(7, "fragment") == "fragmenata" and wording.plural(2, "deo") == "dela"


def test_fill_only_from_this_case_and_blank_where_unknown():
    m = wording.mask(GROSS_A)
    case = {"gross_dimensions": "200 × 50 × 30", "gross_weight": 98.5, "gross_length": 220,
            "gross_cassettes": "A1–A3; B1"}
    text, missing = wording.fill(m, None, case)
    assert "dužine 220 mm" in text and "dimenzija 200 × 50 × 30 mm" in text and "mase 98,5 g" in text
    assert "u 4 kasete" in text
    # the tumour's size is not the specimen's: it stays blank, as do number, date and cassette codes
    assert "tumor [___ × ___ × ___ mm]" in text and missing == 5
    for old in ("25", "120", "1234", "2026", "3,5", "A1"):
        assert old not in text, old
    # nothing known: every slot blank, never a number from the source text
    blank, n = wording.fill(m, None, {})
    assert not re.search(r"\d", blank) and n == len(wording.slots(m))


def test_counts_filled_only_when_the_text_has_one_such_count():
    one = wording.mask("Tri fragmenta sivobele boje, kalupisana u jednu kasetu.")
    assert wording.fill(one, None, {"gross_pieces": 1, "gross_cassettes": "A1"})[0] == \
        "1 fragment sivobele boje, kalupisana u 1 kasetu."
    two = wording.mask("Pet fragmenata u 2 kasete, ostatak (3 fragmenta) u rezervi.")
    text, missing = wording.fill(two, None, {"gross_pieces": 4})
    assert "[___ fragmenata]" in text and missing == 3


def test_side_is_checked_not_rewritten():
    assert wording.side_warning("Levi jajnik dimenzija …", {"specimen_laterality": "right"})
    assert wording.side_warning("Desni jajnik.", {"specimen_laterality": "right"}) is None
    assert wording.side_warning("Levi jajnik.", {}) is None


def test_cassette_key_count():
    assert wording.count_cassettes("A1 – tumor; A2–A4 margine; B1") == 5
    assert wording.count_cassettes("A1-A3, A3") == 3 and wording.count_cassettes("bez šifara") is None


def test_unfilled_marks_block_signing():
    assert wording.unfilled_fields(None, {"gross_description": "Dužine [___ cm]."}) == ["Makroskopski opis"]
    assert wording.unfilled_fields(None, {"micro_description": "Uredno."}) == []


# ---------------------------------------------------------------- learning at signing
def test_signing_teaches_and_drafts_follow_the_signer(protocols, tmp_path):
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, pat, pat2, rez, teh = _users(db)
    p = protocols["nt_colon_bx"]
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 18
    a1 = {"gross_description": "Tri fragmenta sluznice, najveći 0,4 cm. Kalupisano u jednu kasetu.",
          "micro_description": "Sluznica debelog creva očuvane arhitekture kripti, bez displazije.",
          "diagnosis": ["normal"], "fragments": 3}
    _sign(db, p, a1, pat, "100/26")
    _sign(db, p, {**a1, "gross_description": "Dva sivobela fragmenta. Sve kalupisano."}, pat2, "101/26")
    assert db.conn.execute("SELECT COUNT(*) FROM wording_docs").fetchone()[0] == 4
    for (m,) in db.conn.execute("SELECT masked FROM wording_docs"):
        assert not re.search(r"\d", m)
    new = {"fragments": 2, "diagnosis": ["normal"]}
    mine = wording.drafts(db.conn, "gross", p, new, signer="pat")
    assert len(mine) == 1 and mine[0].text.startswith("2 fragmenta sluznice, najveći [___ mm]")
    theirs = wording.drafts(db.conn, "gross", p, new, signer="pat2")
    assert theirs[0].text.startswith("Dva sivobela") or theirs[0].text.startswith("2 sivobela")
    dept = wording.drafts(db.conn, "gross", p, new, signer=None)
    assert len(dept) == 2
    micro = wording.drafts(db.conn, "micro", p, new, signer="pat")
    assert micro[0].text == a1["micro_description"]


def test_gross_style_is_the_signing_pathologists(protocols, tmp_path):
    """Bojan: „Gross description is based on signing off pathologist” – whoever typed it."""
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, pat, pat2, rez, teh = _users(db)
    p = protocols["nt_colon_bx"]
    cid = db.save(None, {"case_number": "200/26", "patient_id": "P", "pathologist": ""}, p,
                  {"gross_description": "Tehničar je opisao."}, "x", "draft", user=teh)
    c = db.get(cid)
    db.save(cid, {"case_number": "200/26", "patient_id": "P", "pathologist": ""}, p, c["answers"], "x", "final",
            user=pat, expected_rev=c["rev"])
    assert db.conn.execute("SELECT signer FROM wording_docs WHERE case_id=?", (cid,)).fetchone()[0] == "pat"
    # whose style a writer gets
    assert wording.style_owner(pat, None) == "pat" and wording.style_owner(admin, "pat") == "admin"
    assert wording.style_owner(rez, "pat2") == "pat2" and wording.style_owner(teh, "pat") == "pat"
    assert wording.style_owner(teh, UNASSIGNED) is None and wording.style_owner(rez, None) is None


def test_periods_and_most_used_phrases(protocols, tmp_path):
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, pat, *_ = _users(db)
    p = protocols["nt_colon_bx"]
    base = {"diagnosis": ["normal"]}
    for i, days in enumerate((10, 100, 250, 500, 900)):
        _sign(db, p, {**base, "micro_description": "Sluznica bez promena. Bez displazije."}, pat, f"{300 + i}/26",
              _ago(days))
    _sign(db, p, {**base, "micro_description": "Nalaz uredan."}, pat, "310/26", _ago(20))
    rows = {r.text: r for r in wording.phrases(db.conn, "micro", p.id, signer="pat")}
    assert rows["Bez displazije."].counts == {6: 2, 12: 3, 24: 4}
    assert rows["Nalaz uredan."].counts == {6: 1, 12: 1, 24: 1}
    assert wording.phrases(db.conn, "micro", p.id, signer="pat")[0].text == "Sluznica bez promena."
    assert not wording.drafts(db.conn, "micro", p, base, signer="pat2")
    assert len(wording.drafts(db.conn, "micro", p, base, signer="pat", months=6)) == 2
    assert wording.drafts(db.conn, "micro", p, base, signer="pat", months=6)[0].text.startswith("Sluznica")


def test_resign_replaces_delete_forgets_and_ex_tempore_pair_counts_once(protocols, tmp_path):
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, pat, *_ = _users(db)
    p = protocols["nt_colon_bx"]
    cid = _sign(db, p, {"gross_description": "Prvi tekst."}, pat, "400/26")
    db.reopen(cid, admin, "ispravka")
    c = db.get(cid)
    db.save(cid, {"case_number": "400/26", "patient_id": "P", "pathologist": ""}, p,
            {"gross_description": "Drugi tekst."}, "x", "final", user=pat, expected_rev=c["rev"])
    assert [r[0] for r in db.conn.execute("SELECT masked FROM wording_docs WHERE case_id=?", (cid,))] == \
        ["Drugi tekst."]
    other = _sign(db, p, {"gross_description": "Opis para."}, pat, "401/26")
    db.conn.execute("UPDATE cases SET et_case=? WHERE id=?", (cid, other))
    db.conn.commit()
    with db.conn:
        wording.learn_case(db.conn, db.protocols, other)
    assert db.conn.execute("SELECT COUNT(*) FROM wording_docs WHERE field='gross'").fetchone()[0] == 1
    db.conn.execute("UPDATE cases SET et_case=NULL")
    db.conn.commit()
    assert wording.rebuild(db.conn, db.protocols) == 2
    db.delete(other, admin)
    assert db.conn.execute("SELECT COUNT(*) FROM wording_docs WHERE case_id=?", (other,)).fetchone()[0] == 0


def test_draft_log_gets_the_signed_text(protocols, tmp_path):
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, pat, *_ = _users(db)
    p = protocols["nt_colon_bx"]
    cid = db.save(None, {"case_number": "500/26", "patient_id": "P", "pathologist": ""}, p, {}, "x", "draft",
                  user=pat)
    wording.log_draft(db.conn, cid, "gross", p.id, "pat", "pat", 12, "stats", "Tri fragmenta, 0,4 cm.")
    c = db.get(cid)
    db.save(cid, {"case_number": "500/26", "patient_id": "P", "pathologist": ""}, p,
            {"gross_description": "Tri fragmenta, 0,5 cm, sivi."}, "x", "final", user=pat, expected_rev=c["rev"])
    rows = wording.training_rows(db.conn)
    assert len(rows) == 1 and rows[0]["signer"] == "pat" and rows[0]["source"] == "stats"
    assert rows[0]["draft"] == "⟦CNT:fragment⟧, ⟦MERA:mm⟧." and rows[0]["final"] == "⟦CNT:fragment⟧, ⟦MERA:mm⟧, sivi."
    assert wording.stats(db.conn)["drafts"] == 1


def test_upgrade_learns_from_reports_signed_before(protocols, tmp_path):
    db = CaseDB(tmp_path / "old.db", protocols)
    admin, pat, *_ = _users(db)
    p = protocols["nt_colon_bx"]
    _sign(db, p, {"gross_description": "Stari opis, 2 fragmenta."}, pat, "600/26")
    db.conn.executescript("DROP TABLE wording_sents; DROP TABLE wording_docs; DROP TABLE wording_log;"
                          " DROP TABLE wording_terms; PRAGMA user_version = 12;")
    db.conn.close()
    db2 = CaseDB(tmp_path / "old.db", protocols)
    assert db2.conn.execute("PRAGMA user_version").fetchone()[0] == 18
    assert db2.conn.execute("SELECT masked FROM wording_docs").fetchone()[0] == "Stari opis, ⟦CNT:fragment⟧."


def test_everything_beyond_a_proposal_is_the_administrators(protocols, tmp_path):
    """Bojan, 27 Nov 2026: „Keep option and settings of anything more advanced than generate suggestion to Admin.”"""
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, pat, pat2, rez, teh = _users(db)
    csv = tmp_path / "mkb.csv"
    csv.write_text("Šifra;Naziv\nK29.5;Hronični gastritis, neoznačen\nK63.5;Polip debelog creva\n", encoding="utf-8")
    for u in (pat, rez, teh):
        with pytest.raises(AuthError):
            wording.rebuild(db.conn, db.protocols, user=u)
        with pytest.raises(AuthError):
            wording.import_terms(db.conn, csv, user=u)
        with pytest.raises(AuthError):
            wm.save_config(db, {"mode": "server", "url": "http://192.168.1.5:8080"}, user=u)
        assert not ui_visible(u, "wording_settings")
        assert ui_visible(u, "wording") and ui_visible(u, "wording_model")
    assert ui_visible(admin, "wording_settings")
    assert wording.import_terms(db.conn, csv, user=admin) == 2
    wm.save_config(db, {"mode": "server", "url": "http://192.168.1.5:8080"}, user=admin)
    assert wm.config(db)["url"] == "http://192.168.1.5:8080"
    p = protocols["nt_stomach_bx"]
    opt = next(it for it in p.items() if it.id == "diagnosis")
    code_opt = next(o for o in opt.options if o.icd10 == "K29.5") if any(o.icd10 == "K29.5" for o in opt.options) \
        else None
    if code_opt:
        assert "Hronični gastritis, neoznačen" in wording.glossary(db.conn, p, {"diagnosis": [code_opt.id]}, "micro")


# ---------------------------------------------------------------- the benign templates
def test_benign_templates_have_a_microscopic_description(protocols):
    for pid, p in protocols.items():
        if pid.startswith("nt_"):
            it = p.item("micro_description")
            assert it.type == "text" and not it.required and wording.applies(p, "micro")
            text = p.render_text({"micro_description": "Uredan nalaz."})
            assert "Mikroskopski opis: Uredan nalaz." in text
    assert not wording.applies(next(p for k, p in protocols.items() if k.startswith("colorectal")), "micro")


# ---------------------------------------------------------------- the window (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_dialog_and_insert(qapp, protocols, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QDialog, QMessageBox
    from sinoptik.ui import wording as wui
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, pat, pat2, rez, teh = _users(db)
    p = protocols["nt_colon_bx"]
    _sign(db, p, {"gross_description": "Tri fragmenta, najveći 0,4 cm.", "fragments": 3,
                  "micro_description": "Uredna sluznica."}, pat, "700/26")
    w = MainWindow(protocols, db, pat)
    w.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
    try:
        from PySide6.QtCore import Qt
        w.f_protocol.setCurrentIndex(w.f_protocol.findData(p.id, Qt.UserRole))
        w._protocol_changed(0)
        for item in ("gross_description", "micro_description"):
            assert w.form.widgets[item].wording_btn is not None
        w.form.widgets["fragments"].edit.setText("2")
        # the dialog itself
        dlg = wui.SuggestDialog(db, p, w.answers, "gross", pat, None, "")
        assert dlg.f_style.currentText() == "Moj stil" and dlg.months == 12
        assert dlg.text.toPlainText() == "2 fragmenta, najveći [___ mm]."
        assert dlg.table.rowCount() == 1 and dlg.b_model.isHidden()       # model off by default
        dlg.f_style.setCurrentIndex(1)
        assert dlg.style is None
        # through the window: accept the proposal
        monkeypatch.setattr(wui.SuggestDialog, "exec", lambda self: (self._accept("replace"), QDialog.Accepted)[1])
        wui.open_for(w, "gross_description")
        assert w.answers["gross_description"] == "2 fragmenta, najveći [___ mm]."
        w.f_case.setText("701/26")
        w.f_pid.setText("P-1")
        assert w.save("draft") and db.conn.execute("SELECT COUNT(*) FROM wording_log WHERE case_id=?",
                                                    (w.case_id,)).fetchone()[0] == 1
        assert wui.signing_blocked(w) and "Makroskopski opis" in warned[-1]
    finally:
        w.dirty = False
        w.close()
        for f in w.findChildren(_ActivityFilter):
            qapp.removeEventFilter(f)
    # a technician gets the button for the gross text (style of the assigned pathologist)
    assert ui_visible(teh, "wording")


def test_settings_dialog_saves_only_a_local_address(qapp, protocols, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui import wording as wui
    msgs = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: msgs.append(a[2]))
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, *_ = _users(db)
    d = wui.SettingsDialog(db, user=admin)
    d.radios["server"].setChecked(True)
    d.f_url.setText("http://example.com:8080")
    d._save()
    assert msgs and "internet" in msgs[-1] and wm.config(db)["mode"] == "off"
    d.f_url.setText("http://10.0.0.7:8080")
    d._save()
    assert wm.config(db) == {"mode": "server", "url": "http://10.0.0.7:8080", "threads": 0}
    assert json.loads(db.setting(wm.SETTING))["mode"] == "server"
