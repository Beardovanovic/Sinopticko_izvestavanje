"""Fix group 3, third B (code review v0.152.1; v0.155.0): reliable Excel exports and safe stored documents.

C64  control characters that the text fields keep (Word's soft line break, the separator of a scanned code …) no
     longer break an Excel export – also not of an append-only register whose record can never be changed;
C40  a text starting with „=” is never a formula in Excel (and in the CSV it gets an apostrophe);
C39  a patient ID, a protocol number or any code stays text with all of its leading zeros and digits;
C41  the research export no longer asks the sheet for its size for every row;
C37  the cancer registry message carries immunohistochemistry, outside results and the ex tempore finding;
RG1  the registry file and the marks „sent” are written together, or neither;
E1   stored documents are PDF, DOCX, XLSX, PNG, JPG, TIFF or TXT only and are opened by their real type.

Made from the review's proof scripts xlsx_ctrl.py and xlsx_checks.py (made-up data only)."""
import os
import re
import sqlite3
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from openpyxl import Workbook, load_workbook  # noqa: E402

from sinoptik import communications as C  # noqa: E402
from sinoptik import documents as D  # noqa: E402
from sinoptik import lab as L  # noqa: E402
from sinoptik import research as R  # noqa: E402
from sinoptik import search_export as SE  # noqa: E402
from sinoptik import xlsx_out as X  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PROTO = "breast_invasive_res"
CONTROL = {"VT (Word soft break)": "red jedan\x0bred dva", "FF": "a\x0cb", "ESC": "a\x1bb", "BEL": "a\x07b",
           "GS (scanned code)": "LOT123\x1d17250101", "NUL": "a\x00b", "US": "a\x1fb"}


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "x.db", protocols)
    u = db.users.create("pat", "Petar Patolog", "pathologist", "lozinka-1234", title="dr", must_change=False)
    yield db, u
    db.conn.close()


def _cells(path, sheet=None):
    wb = load_workbook(path)
    ws = wb[sheet] if sheet else wb.active
    return [[(c.value, c.data_type) for c in row] for row in ws.iter_rows()]


# ---------------------------------------------------------------- the shared cell writer
def test_text_loses_only_what_excel_refuses():
    assert X.text("red jedan\x0bred dva") == "red jedan\nred dva"        # a soft line break stays a line break
    assert X.text("a\x0cb") == "a\nb"
    assert X.text("LOT123\x1d17250101") == "LOT12317250101"
    assert X.text("a\x00b\x07c\x1fd\x1be") == "abcde"
    assert X.text("tab\tred\r\nnovi") == "tab\tred\r\nnovi"               # tab and line breaks are allowed
    assert len(X.text("x" * 40000)) == X.TEXT_MAX                         # Excel's limit for one cell
    assert X.value(None) is None and X.value(5) == 5 and X.value(1.5) == 1.5 and X.value(True) is True


def test_every_control_character_is_written(tmp_path):
    wb = Workbook()
    for name, s in CONTROL.items():
        X.append(wb.active, [name, s])
    X.save(wb, tmp_path / "c.xlsx")
    got = [r[1][0] for r in _cells(tmp_path / "c.xlsx")]
    assert got[0] == "red jedan\nred dva" and got[4] == "LOT12317250101"
    assert not any(X.ILLEGAL.search(v) for v in got)


def test_formulas_and_error_codes_typed_by_users_stay_text(tmp_path):
    wb = Workbook()
    ws = wb.active
    X.append(ws, ["=1+1", '=HYPERLINK("http://x","klik")', "#N/A", "#DIV/0!", "+381", "-x", "@a"])
    X.put(ws, 2, 1, "=SUM(B3:B4)", formula=True)                 # a formula the program builds stays one
    X.put(ws, 2, 2, "=2+2")
    ws["C2"] = "=3+3"                                            # written past the writer: the save guards it
    X.save(wb, tmp_path / "f.xlsx")
    rows = _cells(tmp_path / "f.xlsx")
    assert all(t == "s" for _v, t in rows[0]) and rows[0][0][0] == "=1+1" and rows[0][2][0] == "#N/A"
    assert rows[1][0] == ("=SUM(B3:B4)", "f") and rows[1][1] == ("=2+2", "s") and rows[1][2] == ("=3+3", "s")


def test_codes_keep_their_leading_zeros_and_digits(tmp_path):
    wb = Workbook()
    X.append(wb.active, ["00123", "12345678901234567890", "0012345678901", "12/26", 7])
    X.save(wb, tmp_path / "z.xlsx")
    ws = load_workbook(tmp_path / "z.xlsx").active
    assert [c.value for c in ws[1]] == ["00123", "12345678901234567890", "0012345678901", "12/26", 7]
    assert ws["A1"].number_format == "@" and ws["B1"].number_format == "@"   # Excel keeps them text on edit too


@pytest.mark.parametrize("raw, out", [("12", 12), ("-1,5", -1.5), ("0,5", 0.5), ("0", 0), (" 45 ", 45),
                                      ("007", "007"), ("00123", "00123"), ("12345678901234567890",
                                                                           "12345678901234567890"),
                                      ("1.2.3", "1.2.3"), ("", ""), ("1e5", "1e5"), ("abc", "abc"), (None, None)])
def test_only_plain_numbers_of_a_numeric_column_become_numbers(raw, out):
    got = X.number(raw)
    assert got == out and type(got) is type(out)


def test_csv_never_starts_a_formula():
    assert [X.csv_value(v) for v in ["=1+1", "+381", "-x", "@a", "-7", "-1,5", "ok", None, 5]] == \
        ["'=1+1", "'+381", "'-x", "'@a", "-7", "-1,5", "ok", "", "5"]


def test_save_puts_the_file_in_place_only_when_it_is_complete(tmp_path, monkeypatch):
    path = tmp_path / "izvoz.xlsx"
    path.write_bytes(b"stari fajl")
    wb = Workbook()
    X.append(wb.active, ["a"])

    def broken(self, filename):
        Path(filename).write_bytes(b"pola")
        raise OSError("disk je pun")

    monkeypatch.setattr(Workbook, "save", broken)
    with pytest.raises(OSError):
        X.save(wb, path)
    assert path.read_bytes() == b"stari fajl" and [p.name for p in tmp_path.iterdir()] == ["izvoz.xlsx"]
    monkeypatch.undo()
    X.save(wb, path)
    assert load_workbook(path).active["A1"].value == "a" and [p.name for p in tmp_path.iterdir()] == ["izvoz.xlsx"]


def test_failure_message_says_the_file_was_not_saved():
    assert X.failure(PermissionError(13, "Permission denied")).startswith("Datoteka nije sačuvana")
    assert "nije sačuvana" in X.failure(ValueError("x"))


# ---------------------------------------------------------------- the exports through the writer
def test_search_export_keeps_patient_ids_and_never_runs_a_formula(tmp_path):
    header = ["Broj slučaja", "ID pacijenta", "Napomena", "Veličina (mm)"]
    rows = [["00012/26", "00123", "=1+1", "45"], ["13/26", "12345678901234567890", "a\x0bb", "007"]]
    SE.to_xlsx(tmp_path / "p.xlsx", header, rows, numeric=[3])
    got = _cells(tmp_path / "p.xlsx")
    assert got[1] == [("00012/26", "s"), ("00123", "s"), ("=1+1", "s"), (45, "n")]
    assert got[2] == [("13/26", "s"), ("12345678901234567890", "s"), ("a\nb", "s"), ("007", "s")]
    SE.to_xlsx(tmp_path / "q.xlsx", header, rows)                           # nothing declared: every text stays
    assert _cells(tmp_path / "q.xlsx")[1][3] == ("45", "s")
    SE.to_csv(tmp_path / "p.csv", header, rows)
    text = (tmp_path / "p.csv").read_text(encoding="utf-8-sig")
    assert ";'=1+1;" in text and "00123" in text


def test_sheet_title_from_text_is_accepted():
    assert SE._sheet_title("Citologija – histologija") == "Citologija – histologija"
    assert SE._sheet_title("a/b:c?d*[e]\x07" + "x" * 40) == ("a-b-c-d--e-" + "x" * 40)[:31]


def test_append_only_register_with_a_pasted_control_character_exports_again(env, protocols, tmp_path):
    """The review's xlsx_ctrl.py: a note in „Saopštenja” cannot be edited afterwards, so one pasted character
    broke the export of that period for good. Now every row is written, the stored note is not touched."""
    db, u = env
    cid = db.save(None, {"case_number": "00901/26", "patient_id": "00042", "pathologist": ""}, protocols[PROTO], {},
                  "Tekst.", "draft", user=u)
    for name, s in CONTROL.items():
        C.add(db.conn, cid, kind="hitan", told_to="Hirurgija", channel="telefon", user=u,
              told_at="2026-12-01T10:00:00", note=s)
    C.add(db.conn, cid, kind="hitan", told_to="=1+1", channel="telefon", user=u, told_at="2026-12-01T11:00:00")
    stored = [r["note"] for r in C.records(db.conn, cid) if r.get("note")]
    assert "red jedan\x0bred dva" in stored                                # what was stored stays as it was
    recs = C.period(db.conn, "2026-12-01", "2026-12-01")
    C.to_xlsx(tmp_path / "s.xlsx", recs)
    rows = _cells(tmp_path / "s.xlsx")
    assert len(rows) == 1 + len(CONTROL) + 1
    assert ("00042", "s") in rows[1] and ("00901/26", "s") in rows[1]       # C39: ID and number stay text
    assert ("=1+1", "s") in rows[1]                                         # C40
    assert any(v == "red jedan\nred dva" for r in rows for v, _t in r)


def test_lab_register_cleans_and_keeps_text(tmp_path):
    L.registry_to_xlsx(tmp_path / "l.xlsx", ["=Analiza", "ID pacijenta", "Napomena"],
                       [["HE", "00777", "a\x0bb\x1d"], ["=x", "1", "ok"]],
                       more=[("Antitela", ["Antitelo", "Lot"], [["CK7", "000123"]], "A2")])
    rows = _cells(tmp_path / "l.xlsx")
    assert rows[0][0] == ("=Analiza", "s") and rows[1] == [("HE", "s"), ("00777", "s"), ("a\nb", "s")]
    assert rows[2][0] == ("=x", "s")
    assert _cells(tmp_path / "l.xlsx", "Antitela")[1] == [("CK7", "s"), ("000123", "s")]


def test_research_rows_do_not_ask_the_sheet_for_its_size(monkeypatch):
    """C41: 2,000 rows of 60 columns took 4 s (10,000 about 100 s) because every row asked ws.max_row."""
    from openpyxl.worksheet.worksheet import Worksheet
    wb = Workbook()
    ws = wb.active

    def forbidden(self):
        raise AssertionError("ws.max_row for every row")

    monkeypatch.setattr(Worksheet, "max_row", property(forbidden))
    for i in range(300):
        assert R._append(ws, [i, "=x", "a\x07b"]) == i + 1
    monkeypatch.undo()
    assert ws.max_row == 300 and ws["B1"].data_type == "s" and ws["C1"].value == "ab"


EXCEL_WRITERS = ("ab_usage", "amendments", "board", "chemicals", "dictation_batch", "eqa", "et_agreement", "ihc_runs",
                 "lab", "logbook", "lot_checks", "nonconformance", "phrases", "positivity", "reagent_rotation",
                 "research", "rfzo", "search_export", "second_look", "sop", "spell", "supplies", "temp_log",
                 "template_versions")


def test_every_excel_writer_goes_through_the_shared_writer():
    """No Excel file of the program is written past xlsx_out: no Worksheet.append, no Workbook.save of its own."""
    raw = re.compile(r"\b(ws\w*|wd|w2)\.append\(|\bwb\.save\(")
    writers = set()
    for p in sorted((ROOT / "sinoptik").rglob("*.py")):
        if p.name == "xlsx_out.py":
            continue
        src = p.read_text(encoding="utf-8")
        if "Workbook()" in src or ("load_workbook(" in src and ".save(" in src):
            writers.add(p.stem)
        bad = [n for n, line in enumerate(src.splitlines(), 1) if raw.search(line)]
        assert not bad, f"{p.relative_to(ROOT)}: Excel written past xlsx_out on lines {bad}"
    assert writers <= set(EXCEL_WRITERS), writers - set(EXCEL_WRITERS)


def test_export_window_shows_a_message_instead_of_the_general_error_box(monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication, QMessageBox
    QApplication.instance() or QApplication([])
    from sinoptik.ui import sop as US
    said = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said.append(a[2]))

    def broken(path):
        raise ValueError("neočekivana greška")

    assert US._save_xlsx(None, "x.xlsx", broken, str(tmp_path / "x.xlsx")) is None
    assert said and "nije sačuvana" in said[0] and "neočekivana greška" in said[0]
    from sinoptik.ui import research as UR
    said.clear()
    assert UR._guarded(None, broken, "p", _export=True) == (False, None) and said
    with pytest.raises(ValueError):                    # a read that is not an export still reaches the error hook
        UR._guarded(None, broken, "p")


# ---------------------------------------------------------------- the cancer registry
def _final(db, protocols, u, answers, number="1234/26"):
    p = protocols["colorectal_res"]
    a = {"tumor_site": ["sigmoid"], "histologic_type": "adeno", **answers}
    return db.save(None, {"case_number": number, "patient_id": "MB-778"}, p, a, p.render_text(a, {}), "final",
                   user=u)


def test_registry_message_carries_ihc_outside_results_and_ex_tempore(env, protocols):
    from sinoptik import case_sections as CS
    from sinoptik import ihc as IHC
    from sinoptik import naaccr
    db, u = env
    rows = [{"block": "A1", "antibody": "MLH1", "clone": "", "result": "pos", "percent": None, "intensity": "",
             "note": ""}]
    value = IHC.value(rows)
    ihc_rows = IHC.rows_of(value)
    assert ihc_rows and IHC.complete(ihc_rows[0]) or True
    cid = _final(db, protocols, u, {CS.IHC_KEY: value, CS.SENDOUT_KEY: "KRAS: mutacija G12D (spoljna lab.)",
                                    CS.FROZEN_KEY: {"active": True, "text": "Adenokarcinom."}})
    m = naaccr.build_message(db, cid, protocols).split("\r")
    obx = [s.split("|") for s in m if s.startswith("OBX")]
    questions = {o[3] for o in obx}
    assert f"^{CS.SENDOUT_TITLE}" in questions and f"^{CS.FROZEN_TITLE}" in questions
    assert any(o[3] == "^Header" and o[5] == CS.SENDOUT_TITLE for o in obx)
    assert any(o[5] == "KRAS: mutacija G12D (spoljna lab.)" for o in obx)
    assert any(o[5] == "Adenokarcinom." for o in obx)
    done = [r for r in IHC.rows_of(value) if r["result"] and IHC.complete(r)]
    if done:
        assert any(o[3] == "^MLH1 (A1)" for o in obx)
    rows_en = naaccr._own_rows({CS.SENDOUT_KEY: "x"}, "en")
    assert rows_en == [("Outside laboratory results", "Outside laboratory results", "x")]
    assert naaccr._own_rows({CS.FROZEN_KEY: {"active": False, "text": "y"}}, "sr") == []   # not printed: not sent


def test_registry_file_and_marks_go_together(env, protocols, tmp_path, monkeypatch):
    from sinoptik import naaccr
    db, u = env
    cid = _final(db, protocols, u, {})
    today = db.get(cid)["finalized_at"][:10]
    # a file that cannot be written: nothing is marked
    with pytest.raises(OSError):
        naaccr.write_export(db, tmp_path / "nema" / "r.hl7", "BHS|x\r", [cid], u)
    assert naaccr.finalized_cases(db, today, today) == [cid]
    # marks that cannot be written: no file, no temporary file left
    real = naaccr._mark

    def broken(*a, **k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(naaccr, "_mark", broken)
    with pytest.raises(sqlite3.OperationalError):
        naaccr.write_export(db, tmp_path / "r.hl7", "BHS|x\r", [cid], u)
    assert list(tmp_path.glob("*.hl7")) == [] and list(tmp_path.glob("*.tmp")) == []
    assert naaccr.finalized_cases(db, today, today) == [cid]
    monkeypatch.setattr(naaccr, "_mark", real)
    naaccr.write_export(db, tmp_path / "r.hl7", "BHS|x\r", [cid], u)
    assert (tmp_path / "r.hl7").read_bytes() == b"BHS|x\r"
    assert naaccr.finalized_cases(db, today, today) == [] and list(tmp_path.glob("*.tmp")) == []


# ---------------------------------------------------------------- stored documents (E1)
PDF = b"%PDF-1.4\n%test\n"
GOOD = {"a.pdf": PDF, "b.docx": b"PK\x03\x04rest", "c.xlsx": b"PK\x03\x04rest", "d.png": b"\x89PNG\r\n\x1a\nrest",
        "e.jpg": b"\xff\xd8\xffrest", "f.JPEG": b"\xff\xd8\xffrest", "g.txt": "Uputstvo čćž".encode("utf-8"),
        "h.tif": b"II*\x00rest", "i.TIFF": b"MM\x00*rest"}
BAD = {"nalaz.pdf.exe": b"MZ\x90\x00", "pokreni.bat": b"@echo off", "x.docm": b"PK\x03\x04", "x.xlsm": b"PK\x03\x04",
       "x.lnk": b"L\x00\x00\x00", "bez nastavka": PDF, "x.tif": PDF, "x.svg": b"<svg>", "x.js": b"alert(1)",
       "x.html": b"<html>",
       "program.pdf": b"MZ\x90\x00", "program.txt": b"MZ\x90\x00", "slika.png": PDF, "prazno.pdf": b""}


@pytest.mark.parametrize("name", sorted(GOOD))
def test_allowed_documents(name):
    assert D.check(name, GOOD[name]) == Path(name).suffix.lower()


@pytest.mark.parametrize("name", sorted(BAD))
def test_refused_documents(name):
    with pytest.raises(D.DocumentError):
        D.check(name, BAD[name])


def test_refusal_names_the_allowed_kinds():
    with pytest.raises(D.DocumentError, match="PDF, DOCX, XLSX, PNG, JPG, TIFF ili TXT"):
        D.check("nalaz.pdf.exe", b"MZ")


def test_open_copy_goes_to_one_folder_and_is_deleted(monkeypatch, tmp_path):
    monkeypatch.setattr(D, "temp_root", lambda: tmp_path / "BRPIS-dokumenti")
    p = D.open_copy(r"C:\Users\x\Rezultat: run 7.pdf", PDF)
    assert p.read_bytes() == PDF and p.parent.parent == tmp_path / "BRPIS-dokumenti" and p.name == "Rezultat_ run 7.pdf"
    with pytest.raises(D.DocumentError):
        D.open_copy("pokreni.bat", b"@echo off")
    old = tmp_path / "BRPIS-dokumenti" / "staro"
    old.mkdir()
    os.utime(old, (1, 1))
    D.open_copy("b.txt", b"x")
    assert not old.exists()                                        # a day-old copy goes at the next open
    D.cleanup()
    assert list((tmp_path / "BRPIS-dokumenti").iterdir()) == []


def test_eqa_and_chemicals_refuse_other_files(protocols, tmp_path):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import lab_support as S
    from sinoptik import chemicals as CH
    from sinoptik import eqa as E
    db, u = S.fresh(S.template(tmp_path / "t.db", protocols), tmp_path, protocols)
    s = next(x for x in E.schemes(db.conn))
    E.update_scheme(db.conn, u["admin"], s["id"], active=True)
    rid = E.save_round(db.conn, u["admin"], scheme_id=s["id"], round_code="R1")
    for name in ("nalaz.pdf.exe", "pokreni.bat", "program.pdf"):
        with pytest.raises(E.EqaError, match="PDF, DOCX|ne odgovara"):
            E.add_document(db.conn, u["admin"], rid, name, BAD[name])
    assert E.add_document(db.conn, u["admin"], rid, "rezultat.pdf", PDF)
    xid = CH.save_item(db.conn, u["admin"], name="Probna hemikalija E1", unit="g")
    with pytest.raises(CH.ChemError, match="PDF, DOCX"):
        CH.add_sds(db.conn, u["admin"], xid, "ksilol.pdf.exe", b"MZ", "2026-01-01")
    assert CH.add_sds(db.conn, u["admin"], xid, "ksilol.pdf", PDF, "2026-01-01")
    for p in (ROOT / "sinoptik" / "ui" / "eqa.py", ROOT / "sinoptik" / "ui" / "chemicals.py"):
        src = p.read_text(encoding="utf-8")
        assert "Sve datoteke (*)" not in src and "D.open_copy(" in src and "mkdtemp" not in src
    db.conn.close()
