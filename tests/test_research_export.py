"""„Izvoz za istraživanje…” (research.py, ui/research.py; Bojan's list 10 Dec 2026): anonymous structured data of
signed cases to Excel – one sheet per protocol, one row per case with a random study code, the year only, the
answers of the protocol, biomarker addenda, pTNM and IHC; free text only when ticked (the PH number and patient ID
blanked even then); the key file only for the Administrator; pathologists only when the Administrator named them;
every export logged in research_exports and in the history of each case."""
import os
import re
from datetime import date
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from openpyxl import load_workbook  # noqa: E402

from sinoptik import auth, workplace  # noqa: E402
from sinoptik import ihc as IHC  # noqa: E402
from sinoptik import research as R  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _year() -> int:
    """This year, read when a test runs (never at import: a run across midnight UTC on 31 Dec would mix two years)."""
    return date.today().year
BREAST = "breast_invasive_res"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "r.db", protocols)
    mk = lambda n, role, **kw: db.users.create(n, n.title(), role, "lozinka-1234", title="dr", must_change=False, **kw)
    return db, {"admin": mk("admin", "admin"), "pat": mk("pat", "pathologist"), "pat2": mk("pat2", "pathologist"),
                "rez": mk("rez", "resident"), "teh": mk("teh", "technician", lab="histo")}


def _case(db, protocols, pid, answers, status="final", number=None, patient=None, user=None, rows=None,
          text="tekst izveštaja"):
    _case.n = getattr(_case, "n", 0) + 1
    if rows is not None:
        answers = {**answers, "_ihc": IHC.value(rows)}
    meta = {"case_number": number or f"{7000 + _case.n}/26", "patient_id": patient or f"BOL-{90000 + _case.n}",
            "pathologist": ""}
    return db.save(None, meta, protocols[pid], answers, text, status, user=user)


def _row(antibody, result, percent=None, intensity="", note="", block="A1", score=None):
    r = {"block": block, "antibody": antibody, "clone": "", "result": result, "percent": percent,
         "intensity": intensity, "note": note}
    if score:
        r["her2_score"] = score
    return r


def _breast(**a):
    done = [k for k in ("er", "pr", "her2_ihc", "her2_ish", "ki67") if k in a or f"{k}:exact" in a]
    return {"biomarkers_done": done, **a}


def _f(**kw):
    base = {"start": date(_year(), 1, 1), "end": date(_year(), 12, 31)}
    return R.Filters(**{**base, **kw})


def _book(path):
    wb = load_workbook(path)
    return wb, {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}


def _all_text(sheets) -> str:
    return "\n".join(str(v) for rows in sheets.values() for r in rows for v in r if v is not None)


def _col(rows, head):
    i = rows[0].index(head)
    return [r[i] for r in rows[1:]]


# ---------------------------------------------------------------- what is chosen
def test_only_signed_cases_of_the_period_and_protocol(env, protocols):
    db, u = env
    a = _case(db, protocols, BREAST, _breast(er="positive"), user=u["pat"])
    _case(db, protocols, BREAST, _breast(er="negative"), status="draft", user=u["pat"])
    old = _case(db, protocols, BREAST, _breast(er="negative"), user=u["pat"])
    db.conn.execute("UPDATE cases SET finalized_at=? WHERE id=?", (f"{_year() - 2}-05-03T10:00:00", old))
    db.conn.commit()
    got = R.select(db.conn, protocols, _f(protocol=BREAST))
    assert [c["id"] for c in got] == [a]
    assert R.count(db.conn, protocols, _f(group="Dojka")) == 1
    assert R.count(db.conn, protocols, _f(group="Gastrointestinalni trakt")) == 0
    assert R.count(db.conn, protocols, _f(protocol=BREAST, start=date(_year() - 2, 1, 1))) == 2
    # dates the wrong way round are swapped
    assert R.count(db.conn, protocols, _f(protocol=BREAST, start=date(_year(), 12, 31), end=date(_year() - 3, 1, 1))) == 2


def test_marker_and_choice_item_filters(env, protocols):
    db, u = env
    pos = _case(db, protocols, BREAST, _breast(er="positive", laterality="left"), user=u["pat"])
    _case(db, protocols, BREAST, _breast(laterality="right"), user=u["pat"])
    assert [c["id"] for c in R.select(db.conn, protocols, _f(protocol=BREAST, marker="er_breast"))] == [pos]
    assert [c["id"] for c in R.select(db.conn, protocols, _f(protocol=BREAST, item="laterality", option="left"))] \
        == [pos]
    multi = _case(db, protocols, BREAST, _breast(laterality="left", calcifications=["dcis", "benign"]), user=u["pat"])
    assert [c["id"] for c in R.select(db.conn, protocols, _f(protocol=BREAST, item="calcifications",
                                                               option="benign"))] == [multi]
    assert "er_breast" in [k for k, _l in R.marker_choices()]
    assert all(it.type in ("choice", "multi") for it in R.choice_items(protocols[BREAST]))


# ---------------------------------------------------------------- the file
def test_export_is_anonymous_one_row_per_case(env, protocols, tmp_path):
    db, u = env
    rows = [_row("ER", "pozitivan", 90, "jak", note="vidi 7101/26"), _row("CK7", "pozitivan", None, "umeren"),
            _row("CK7", "negativan", block="B2")]
    _case(db, protocols, BREAST, _breast(er="positive", pt="pT1c", pn="pN0", laterality="left",
                                         calcifications=["dcis", "benign"], mitotic_count="12", histologic_type="nst",
                                         tumor_size="largest", **{"tumor_size:largest": "18"},
                                         procedure="other", **{"procedure:other": "BOL-99999 lumpektomija"},
                                         histologic_type_comment="Pacijentkinja BOL-99999, broj 7999/26"),
          number="7999/26", patient="BOL-99999", user=u["pat"], rows=rows, text="Nalaz 7999/26 za BOL-99999")
    _case(db, protocols, BREAST, _breast(er="negative"), number="8000/26", patient="BOL-88888", user=u["pat"])
    path = tmp_path / "izvoz.xlsx"
    exp = R.run(db.conn, protocols, u["admin"], _f(group="Dojka"), path)
    assert exp.rows == 2 and len(exp.sheets) == 1
    wb, sheets = _book(path)
    assert wb.sheetnames == [exp.sheets[0].name, "Opis"]
    data = sheets[exp.sheets[0].name]
    head = data[0]
    assert head[:3] == [R.CODE_HEAD, R.YEAR_HEAD, R.VERSION_HEAD]
    assert len(data) == 3
    codes = _col(data, R.CODE_HEAD)
    assert all(re.fullmatch(r"S-[A-Z2-9]{6}", c) for c in codes) and len(set(codes)) == 2
    assert codes == sorted(codes)                                     # the order tells nothing
    assert _col(data, R.YEAR_HEAD) == [_year(), _year()]
    text = _all_text(sheets)
    for secret in ("7999/26", "7999-26", "8000/26", "BOL-99999", "BOL-88888", "7101/26", "Nalaz"):
        assert secret not in text, secret
    assert not re.search(r"\d{4}-\d{2}-\d{2}|\d{2}\.\d{2}\.\d{4}\.(?!\s*–)", "\n".join(
        str(v) for r in data for v in r if v is not None))           # no dates in the data sheet
    row = next(r for r in data[1:] if r[head.index("Lateralnost preparata")] == "Leva")
    assert row[head.index("Mikrokalcifikati")].count("; ") == 1           # multi-select joined
    assert row[head.index("Broj mitoza na 10 polja velikog uvećanja (HPF)")] == 12   # a number stays a number
    assert row[head.index("Procedura")] == "Drugo (navesti)"           # what was typed beside it is left out
    assert "Komentar histološkog tipa" not in head                       # a text item is free text
    assert row[head.index(R.TNM_HEAD)] == "pT1cN0"
    assert row[head.index("IHC: ER")] == "pozitivan (jak, 90%)"          # the IHC note is free text
    assert row[head.index("IHC: CK7")] == "[A1] pozitivan (umeren); [B2] negativan"
    assert not any(h.startswith("Slobodan tekst") for h in head)
    opis = dict((r[0], r[1]) for r in sheets["Opis"] if r and r[0])
    assert opis["Slobodan tekst"] == "isključen" and opis["Ukupno redova (slučajeva)"] == 2
    assert opis["Protokol / grupa"] == "Grupa: Dojka"
    assert opis["Ključ (šifra – PH broj)"] == "nije sačuvan"
    vers = next(r for r in sheets["Opis"] if r and r[0] == exp.sheets[0].name)
    assert vers[2] == 2 and protocols[BREAST].version in vers[3]
    # a new export: new codes
    exp2 = R.run(db.conn, protocols, u["admin"], _f(group="Dojka"), tmp_path / "izvoz2.xlsx")
    assert not set(codes) & {c for c, _n in exp2.key}


def test_free_text_only_when_ticked_and_still_without_identifiers(env, protocols, tmp_path):
    db, u = env
    _case(db, protocols, BREAST, _breast(procedure="other", **{"procedure:other": "BOL-77777 lumpektomija"},
                                         histologic_type="nst", histologic_type_comment="Broj 7777/26, vidi i 7777-26"),
          number="7777/26", patient="BOL-77777", user=u["pat"], rows=[_row("ER", "negativan", note="kontrola ok")],
          text="Nalaz 7777/26, ID BOL-77777")
    path = tmp_path / "t.xlsx"
    R.run(db.conn, protocols, u["admin"], _f(protocol=BREAST, free_text=True), path)
    _wb, sheets = _book(path)
    data = sheets[next(n for n in sheets if n != "Opis")]
    head, row = data[0], data[1]
    assert row[head.index("Procedura")] == "Drugo (navesti): [uklonjeno] lumpektomija"
    assert row[head.index("Komentar histološkog tipa")] == "Broj [uklonjeno], vidi i [uklonjeno]"
    assert row[head.index("Slobodan tekst: Tekst izveštaja")] == "Nalaz [uklonjeno], ID [uklonjeno]"
    assert row[head.index("IHC: ER")] == "negativan (kontrola ok)"
    text = _all_text(sheets)
    assert "7777/26" not in text and "BOL-77777" not in text
    assert dict((r[0], r[1]) for r in sheets["Opis"] if r and r[0])["Slobodan tekst"] == "uključen"


def test_biomarker_addendum_columns(env, protocols, tmp_path):
    db, u = env
    cid = _case(db, protocols, BREAST, _breast(), user=u["pat"])
    db.add_addendum(cid, "Biomarkeri", u["pat"], "sig", kind="biomarker", protocol_id="breast_bmk",
                    answers={"test_performed": ["estrogen_receptor_status"], "estrogen_receptor_status": protocols["breast_bmk"].item(
                        "estrogen_receptor_status").options[0].id})
    exp = R.run(db.conn, protocols, u["admin"], _f(protocol=BREAST), tmp_path / "b.xlsx")
    head = exp.sheets[0].header
    bmk = [h for h in head if h.startswith(protocols["breast_bmk"].title + ": ")]
    assert bmk, head


def test_text_never_becomes_a_formula(env, protocols, tmp_path):
    db, u = env
    _case(db, protocols, BREAST, _breast(histologic_type="nst", histologic_type_comment="=1+1"), user=u["pat"])
    path = tmp_path / "f.xlsx"
    R.run(db.conn, protocols, u["admin"], _f(protocol=BREAST, free_text=True), path)
    wb = load_workbook(path)
    ws = wb.worksheets[0]
    col = [c.value for c in ws[1]].index("Komentar histološkog tipa") + 1
    assert ws.cell(2, col).value == "=1+1" and ws.cell(2, col).data_type == "s"


def test_nothing_to_export(env, protocols, tmp_path):
    db, u = env
    with pytest.raises(R.ResearchError, match="Nema potpisanih"):
        R.run(db.conn, protocols, u["admin"], _f(protocol=BREAST), tmp_path / "x.xlsx")
    assert not (tmp_path / "x.xlsx").exists()


# ---------------------------------------------------------------- who
def test_who_may_export(env, protocols, tmp_path):
    db, u = env
    _case(db, protocols, BREAST, _breast(er="positive"), user=u["pat"])
    assert R.may_export(db.conn, u["admin"]) and R.may_export(db.conn, None)
    for k in ("pat", "rez", "teh"):
        assert not R.may_export(db.conn, u[k]), k
    with pytest.raises(R.ResearchError, match="administrator i patolozi"):
        R.run(db.conn, protocols, u["pat"], _f(protocol=BREAST), tmp_path / "p.xlsx")
    with pytest.raises(R.ResearchError, match="samo administrator"):
        R.set_granted(db.conn, u["pat"], ["pat"])
    R.set_granted(db.conn, u["admin"], ["pat", "rez", " "])
    assert R.granted(db.conn) == ["pat", "rez"]
    assert R.may_export(db.conn, u["pat"]) and not R.may_export(db.conn, u["pat2"])
    assert not R.may_export(db.conn, u["rez"])                       # a resident never, even when named
    exp = R.run(db.conn, protocols, u["pat"], _f(protocol=BREAST), tmp_path / "p.xlsx")
    assert exp.rows == 1
    with pytest.raises(R.ResearchError, match="Ključ .* čuva samo administrator"):
        R.run(db.conn, protocols, u["pat"], _f(protocol=BREAST, save_key=True), tmp_path / "p2.xlsx",
              tmp_path / "k.xlsx")


def test_key_file_admin_only_and_separate(env, protocols, tmp_path):
    db, u = env
    _case(db, protocols, BREAST, _breast(er="positive"), number="6100/26", user=u["pat"])
    _case(db, protocols, BREAST, _breast(er="negative"), number="6101/26", user=u["pat"])
    path, key = tmp_path / "d.xlsx", tmp_path / "d_kljuc.xlsx"
    with pytest.raises(R.ResearchError, match="posebnoj datoteci"):
        R.run(db.conn, protocols, u["admin"], _f(protocol=BREAST, save_key=True), path, path)
    exp = R.run(db.conn, protocols, u["admin"], _f(protocol=BREAST, save_key=True), path, key)
    _wb, data = _book(path)
    _wb2, keys = _book(key)
    pairs = {r[0]: r[1] for r in keys["Ključ"][1:] if r and r[1]}
    assert set(pairs.values()) == {"6100/26", "6101/26"}
    assert set(pairs) == set(_col(data[exp.sheets[0].name], R.CODE_HEAD))
    assert "6100/26" not in _all_text(data)
    assert dict((r[0], r[1]) for r in data["Opis"] if r and r[0])["Ključ (šifra – PH broj)"].startswith("sačuvan")


def test_every_export_is_logged(env, protocols, tmp_path):
    db, u = env
    ids = [_case(db, protocols, BREAST, _breast(er="positive"), user=u["pat"]) for _ in range(2)]
    R.run(db.conn, protocols, u["admin"], _f(protocol=BREAST, free_text=True, marker="er_breast"),
          tmp_path / "log.xlsx")
    h = R.history(db.conn)
    assert len(h) == 1
    e = h[0]
    assert e["by_user"] == "admin" and e["rows"] == 2 and e["free_text"] and not e["key_saved"]
    assert e["filters"]["protocol"] == BREAST and e["filters"]["marker"] == "er_breast" and e["file"] == "log.xlsx"
    for cid in ids:
        rows = [tuple(r) for r in db.conn.execute("SELECT user, reason FROM audit WHERE case_id=? AND action=?",
                                                  (cid, R.AUDIT_ACTION))]
        assert rows == [("admin", f"{R.TITLE} #{e['id']}, slobodan tekst")]


def test_permission_and_workplace_classified():
    assert auth.PERMISSIONS["research_export"] == {"admin", "pathologist"}
    assert auth.UI_OPTIONS["research_export"] == ("research_export",)
    assert "research_export" in workplace.ROLE_OPTIONS[workplace.PATHOLOGIST]


# ---------------------------------------------------------------- the window
@pytest.fixture()
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_window_filters_and_export(qapp, env, protocols, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from sinoptik.ui.research import GrantDialog, ResearchDialog
    db, u = env
    _case(db, protocols, BREAST, _breast(er="positive", laterality="left"), user=u["pat"])
    _case(db, protocols, BREAST, _breast(laterality="right"), user=u["pat"])
    d = ResearchDialog(db, protocols, u["admin"], start_dir=str(tmp_path))
    try:
        assert d.grant_btn.isVisibleTo(d) and d.save_key.isVisibleTo(d)
        assert d.what.currentData() == "group:Dojka"
        assert not d.item.isEnabled()                                    # a whole group: no item filter
        assert d.count_label.text() == "Slučajeva za izvoz: 2"
        d.what.setCurrentIndex(d.what.findData(f"protocol:{BREAST}"))
        assert d.item.isEnabled()
        d.item.setCurrentIndex(d.item.findData("laterality"))
        d.option.setCurrentIndex(d.option.findData("left"))
        assert d.count_label.text() == "Slučajeva za izvoz: 1"
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
        d.free_text.setChecked(True)
        assert not d.free_text.isChecked()                               # the warning said no
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
        d.free_text.setChecked(True)
        assert d.free_text.isChecked()
        out = tmp_path / "w.xlsx"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
        monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
        d.export()
        assert out.exists() and d.last.rows == 1 and d.last.filters.item == "laterality"
        g = GrantDialog(db, u["admin"], d)
        names = [g.people.item(i).data(Qt.UserRole) for i in range(g.people.count())]
        assert names == ["pat", "pat2"]                                  # pathologists only
        g.people.item(0).setCheckState(Qt.Checked)
        g.accept()
        assert R.granted(db.conn) == ["pat"]
    finally:
        d.close()
        d.deleteLater()
    p = ResearchDialog(db, protocols, u["pat"])
    try:
        assert not p.grant_btn.isVisibleTo(p) and not p.save_key.isVisibleTo(p)
    finally:
        p.close()
        p.deleteLater()


def test_menu_entry_only_for_admin_and_named_pathologists(qapp, env, protocols, tmp_path):
    from PySide6.QtCore import QSettings
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    db, u = env
    R.set_granted(db.conn, u["admin"], ["pat"])
    for user, shown in ((u["admin"], True), (u["pat"], True), (u["pat2"], False), (u["rez"], False)):
        w = MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"{user.username}.ini"), QSettings.IniFormat)
        try:
            assert w.a_research.isVisible() is shown, user.username
            assert w.a_research in w.export_menu.actions()
        finally:
            w.dirty = False
            w.close()
            for f in w.findChildren(_ActivityFilter):
                qapp.removeEventFilter(f)
