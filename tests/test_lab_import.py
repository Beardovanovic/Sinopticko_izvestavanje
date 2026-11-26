"""v0.34 laboratory: the list of antibodies – import from files and the window „Antitela”.

Covers R16 (reading .txt / .csv / .tsv in the encodings Windows programs write, reading Excel workbooks, the
guess of the sheet, the column and the title rows, every refusal), the helpers at the end of sinoptik/lab.py
(clean_name, column_letter, text_columns, guess_import, names_from, read_table, best_table), the register's
check_antibody_names / add_antibody_names, the preview ImportAntibodiesDialog, the window AntibodiesDialog as
R7 describes it, names across alphabets (R15) and Enter that presses nothing (R18)."""
import os
import re
import sqlite3
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
import sinoptik.lab as L  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

NOW = "2026-11-26T10:15:00"


# ---------------------------------------------------------------- fixtures and helpers
@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("lab") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path, monkeypatch):
    monkeypatch.setattr(L, "_now", lambda: NOW)
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    db.conn.close()


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def boxes(qapp, monkeypatch):
    """Message and input boxes answer by themselves. said[kind] collects the texts; reply sets the answers:
    reply['question'], reply['text'] (getText), reply['multi'] (getMultiLineText). Nothing can block."""
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    said = {"information": [], "warning": [], "question": [], "critical": []}
    reply = {"question": QMessageBox.Yes, "text": ("", False), "multi": ("", False)}
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: said["information"].append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said["warning"].append(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: said["critical"].append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: said["question"].append(a[2]) or reply["question"])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: reply["text"])
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *a, **k: reply["multi"])
    from PySide6.QtWidgets import QFileDialog
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: ("", ""))
    return said, reply


@pytest.fixture
def dialogs(qapp, boxes):
    """antibodies(db, user) / preview(db, file_name, tables) build the dialogs; all are closed at the end."""
    from sinoptik.ui.lab_window import AntibodiesDialog, ImportAntibodiesDialog
    made = []

    class Make:
        @staticmethod
        def antibodies(db, user):
            d = AntibodiesDialog(db, user)
            made.append(d)
            return d

        @staticmethod
        def preview(db, tables, file_name="spisak.xlsx"):
            d = ImportAntibodiesDialog(db, file_name, tables)
            made.append(d)
            return d
    yield Make
    for d in made:
        d.close()
        d.deleteLater()
    qapp.processEvents()


def text_file(path: Path, text: str, encoding: str = "utf-8") -> Path:
    """A text file as a Windows program writes it: CRLF line ends, the given encoding."""
    path.write_bytes(text.replace("\n", "\r\n").encode(encoding))
    return path


def workbook(path: Path, *sheets) -> Path:
    """sheets: (title, rows) or (title, rows, 'hidden')."""
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows, *state in sheets:
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(list(r))
        if state:
            ws.sheet_state = state[0]
    wb.save(path)
    return path


def names_in(path) -> list[str]:
    """What the preview starts with for this file: names of the best sheet, in the guessed column."""
    rows = L.read_table(path)
    return L.names_from(rows, *L.guess_import(rows))


def refusal(path) -> str:
    with pytest.raises(L.LabError) as e:
        L.read_tables(path)
    return str(e.value)


def preview_rows(d) -> list[tuple[str, str]]:
    return [(d.table.item(i, 0).text(), d.table.item(i, 1).text()) for i in range(d.table.rowCount())]


def table_rows(d) -> list[tuple[str, str]]:
    return [(d.table.item(i, 0).text(), d.table.item(i, 1).text()) for i in range(d.table.rowCount())]


def select(d, *names):
    """Selects the rows of these antibodies in AntibodiesDialog (as a click / ctrl+click would)."""
    from PySide6.QtCore import QItemSelectionModel
    d.table.clearSelection()
    shown = [d.table.item(i, 0).text() for i in range(d.table.rowCount())]
    for n in names:
        d.table.selectionModel().select(d.table.model().index(shown.index(n), 0),
                                        QItemSelectionModel.Select | QItemSelectionModel.Rows)


def button(d, text):
    from PySide6.QtWidgets import QPushButton
    return next(b for b in d.findChildren(QPushButton) if b.text() == text)


def listed(db, active_only=True) -> dict:
    return {a["name"]: a for a in db.lab.antibodies(active_only=active_only)}


# ---------------------------------------------------------------- R16: text files
def test_txt_one_name_per_line_with_numbering_bullets_and_blank_lines(tmp_path):
    f = text_file(tmp_path / "spisak.txt", "1. ER\n2) PR\n\n   \n- CD3\n• CD20\n* Ki-67\n– S100\n10. CD10\n")
    assert names_in(f) == ["ER", "PR", "CD3", "CD20", "Ki-67", "S100", "CD10"]


def test_txt_single_line_with_commas_is_split(tmp_path):
    f = text_file(tmp_path / "spisak.txt", "ER, PR, HER2,Ki-67\n")
    assert names_in(f) == ["ER", "PR", "HER2", "Ki-67"]


def test_txt_several_lines_are_not_split_at_commas(tmp_path):
    # only a list in a single line is split at commas; one name per line stays whole
    f = text_file(tmp_path / "spisak.txt", "ER\nCK AE1, AE3\n")
    assert names_in(f) == ["ER", "CK AE1, AE3"]


def test_csv_with_semicolons_and_a_titled_column(tmp_path):
    f = text_file(tmp_path / "spisak.csv", "R.br.;Antitelo;Klon;Razblaženje\n1;ER;SP1;1:100\n2;PR;16;1:200\n"
                  "3;HER2;4B5;RTU\n", "cp1250")
    assert names_in(f) == ["ER", "PR", "HER2"]


def test_csv_with_commas(tmp_path):
    f = text_file(tmp_path / "spisak.csv", "Antitelo,Klon\nER,SP1\nPR,16\nCD20,L26\n")
    rows = L.read_table(f)
    assert rows[0] == ["Antitelo", "Klon"]
    assert names_in(f) == ["ER", "PR", "CD20"]


def test_tsv(tmp_path):
    f = text_file(tmp_path / "spisak.tsv", "Naziv\tProizvođač\nCD3\tDako\nCD5\tLeica\n")
    assert L.read_table(f)[1] == ["CD3", "Dako"]
    assert names_in(f) == ["CD3", "CD5"]


@pytest.mark.parametrize("encoding, bom", [
    ("utf-8", b""), ("utf-8", b"\xef\xbb\xbf"), ("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff"),
    ("cp1250", b"")])
def test_text_in_every_windows_encoding(tmp_path, encoding, bom):
    names = ["Čk-7", "ŠOX10", "Žnf-1", "ćđ-test"]
    (tmp_path / "spisak.txt").write_bytes(bom + "\r\n".join(names).encode(encoding))
    assert names_in(tmp_path / "spisak.txt") == names


def test_csv_in_utf16_as_excel_unicode_text(tmp_path):
    # Excel „Unicode tekst”: UTF-16 LE with the mark, tabs between the cells
    text = "Antitelo\tKlon\r\nšox10\tEP\r\nž1\tX\r\n"
    (tmp_path / "spisak.csv").write_bytes(b"\xff\xfe" + text.encode("utf-16-le"))
    assert names_in(tmp_path / "spisak.csv") == ["šox10", "ž1"]


# ---------------------------------------------------------------- R16: Excel
def test_xlsx_titled_column_among_other_columns(tmp_path):
    f = workbook(tmp_path / "s.xlsx", ("List1", [("R.br.", "Antitelo", "Klon", "Razblaženje"),
                                                 (1, "ER", "SP1", "1:100"),
                                                 (2, "PR", "16", "1:200"), (3, "HER2", "4B5", "RTU")]))
    assert L.guess_import(L.read_table(f)) == (1, 1)
    assert names_in(f) == ["ER", "PR", "HER2"]


def test_xlsx_caption_of_the_list_above_the_titles(tmp_path):
    f = workbook(tmp_path / "s.xlsx", ("List1", [("Spisak antitela – Imunolab 2026",), (), ("R.br.", "Naziv", "Klon"),
                                                 (1, "CD3", "LN10"), (2, "CD20", "L26"), (3, "CD10", "56C6")]))
    assert names_in(f) == ["CD3", "CD20", "CD10"]


def test_xlsx_without_titles_and_with_row_numbers_in_front(tmp_path):
    f = workbook(tmp_path / "s.xlsx", ("List1", [(1, "ER"), (2, "PR"), (3, "Ki-67")]))
    assert L.guess_import(L.read_table(f)) == (1, 0)
    assert names_in(f) == ["ER", "PR", "Ki-67"]


def test_xlsx_numbers_and_dilutions_are_not_names(tmp_path):
    f = workbook(tmp_path / "s.xlsx",
                 ("List1", [(1, "ER", "1:100", 0.5), (2.0, "PR", "1:50", 2), (3, "CD3", "1/200", 1)]))
    rows = L.read_table(f)
    assert rows[1][0] == "2"                                          # a whole float is shown as a whole number
    assert [c["index"] for c in L.text_columns(rows)] == [1]
    assert L.names_from(rows) == ["ER", "PR", "CD3"]                  # every cell: still only the names


def test_xlsx_hidden_sheet_is_ignored(tmp_path):
    f = workbook(tmp_path / "s.xlsx", ("Antitela", [("Antitelo",), ("ER",), ("PR",)]),
                 ("Staro", [("Antitelo",), ("Tajna-1",), ("Tajna-2",), ("Tajna-3",)], "hidden"))
    tables = L.read_tables(f)
    assert [t["name"] for t in tables] == ["Antitela"]
    assert names_in(f) == ["ER", "PR"]


def test_xlsx_several_sheets_best_is_the_list_of_antibodies(tmp_path):
    # the first sheet has more names (the doctors), the second has a column titled „Antitelo”
    f = workbook(tmp_path / "s.xlsx",
                 ("Lekari", [("dr Petar",), ("dr Jelena",), ("dr Ana",), ("dr Vera",), ("dr Rade",)]),
                 ("Reagensi", [("Antitelo", "Klon"), ("ER", "SP1"), ("PR", "16")]),
                 ("Prazno", [(1,), (2,)]))
    tables = L.read_tables(f)
    assert [t["name"] for t in tables] == ["Lekari", "Reagensi"]      # a sheet with no names is not offered
    assert L.best_table(tables) == 1
    assert names_in(f) == ["ER", "PR"]


def test_best_table_sheet_name_says_antibodies(tmp_path):
    # a sheet named „Antitela” wins over one with a titled column of something else
    f = workbook(tmp_path / "s.xlsx",
                 ("Aparati", [("Naziv",), ("Mikrotom",), ("Termostat",), ("Centrifuga",), ("Kriostat",)]),
                 ("Antitela", [("ER",), ("PR",)]))
    assert L.best_table(L.read_tables(f)) == 1


def test_best_table_titled_column_of_names_wins_over_more_names(tmp_path):
    # best_table(): „… else one with a titled column of names, else the one with the most names”
    f = workbook(tmp_path / "s.xlsx",
                 ("Lekari", [("dr Petar",), ("dr Jelena",), ("dr Ana",), ("dr Vera",), ("dr Rade",)]),
                 ("List2", [("Marker",), ("CD3",), ("CD5",)]))
    assert L.best_table(L.read_tables(f)) == 1
    assert names_in(f) == ["CD3", "CD5"]


def test_best_table_with_no_hint_takes_the_one_with_most_names():
    tables = [{"name": "A", "rows": [["ER"], ["PR"]]}, {"name": "B", "rows": [["CD3"], ["CD5"], ["CD7"]]}]
    assert L.best_table(tables) == 1


def test_xlsm_is_read_like_xlsx(tmp_path):
    f = workbook(tmp_path / "s.xlsm", ("List1", [("Marker",), ("CD34",), ("CD31",)]))
    assert names_in(f) == ["CD34", "CD31"]


def test_xlsx_without_names_is_refused(tmp_path):
    f = workbook(tmp_path / "s.xlsx", ("List1", [(1, "1:100"), (2, "1:200")]), ("List2", [(3.5,)]))
    assert "nema nijednog naziva" in refusal(f)


# ---------------------------------------------------------------- unit cases of the helpers
def test_clean_name():
    assert L.clean_name("  1.   ER  ") == "ER"
    assert L.clean_name("2) PR") == "PR"
    assert L.clean_name("- CD3") == "CD3"
    assert L.clean_name("• CD20") == "CD20"
    assert L.clean_name("– S100") == "S100"
    assert L.clean_name("Ki-67") == "Ki-67"                           # a hyphen inside the name stays
    assert L.clean_name("CD  10\tklon  56C6") == "CD 10 klon 56C6"   # inner spaces collapsed
    assert L.clean_name(None) == ""
    assert L.clean_name(12) == "12"


def test_column_letter():
    assert [L.column_letter(i) for i in (0, 1, 25, 26, 27, 51, 52, 701, 702)] == \
        ["A", "B", "Z", "AA", "AB", "AZ", "BA", "ZZ", "AAA"]


def test_text_columns():
    rows = [["R.br.", "Antitelo", "Razblaženje"], ["1", "ER", "1:100"], ["2", "PR"], ["3", "", "RTU"]]
    assert L.text_columns(rows) == [
        {"index": 0, "letter": "A", "count": 1, "first": "R.br."},
        {"index": 1, "letter": "B", "count": 3, "first": "Antitelo"},
        {"index": 2, "letter": "C", "count": 2, "first": "Razblaženje"}]
    assert L.text_columns([]) == []
    assert L.text_columns([["1", "2"]]) == []


def test_guess_import_cases():
    assert L.guess_import([]) == (None, 0)
    assert L.guess_import([["ER", "PR", "HER2"]]) == (None, 0)                 # a list in one line
    assert L.guess_import([["ER"], ["PR"]]) == (0, 0)
    # the title of the column, under a caption and an empty-ish row, in another column than the first
    rows = [["Imunolab 2026"], ["Datum: novembar"], ["Klon", "Naziv antitela"], ["SP1", "ER"], ["16", "PR"]]
    assert L.guess_import(rows) == (1, 3)
    # titles of other columns only: the first column full of text, below the titles
    assert L.guess_import([["Klon", "Napomena"], ["CD3", "x"], ["CD5", ""], ["CD7", ""]]) == (0, 1)
    # „klon 1E2” is data, not a title
    assert L.guess_import([["klon 1E2"], ["ER"], ["PR"]]) == (0, 0)
    # a column of row numbers is not the column of names
    assert L.guess_import([["1", "ER"], ["2", "PR"]]) == (1, 0)


def test_guess_import_title_far_down_is_not_a_header():
    # the header is looked for only in the first HEADER_ROWS rows
    rows = [["CD%d" % i] for i in range(L.HEADER_ROWS + 1)] + [["Antitelo"], ["ER"]]
    assert L.guess_import(rows) == (0, 0)


def test_names_from_column_skip_commas_duplicates_numbering():
    rows = [["Antitelo", "Klon"], ["1. ER", "SP1"], ["er", "x"], ["ŠOX10", "EP"], ["šox10", ""], ["2) PR, HER2", "y"]]
    assert L.names_from(rows, 0, 1) == ["ER", "ŠOX10", "PR, HER2"]
    assert L.names_from(rows, 0, 1, commas=True) == ["ER", "ŠOX10", "PR", "HER2"]
    assert L.names_from(rows, 1, 1) == ["SP1", "x", "EP", "y"]
    assert L.names_from(rows, 5, 0) == []                                       # no such column
    # column None: every cell, row by row
    assert L.names_from([["ER", "PR"], ["CD3", "er"]]) == ["ER", "PR", "CD3"]
    assert L.names_from([["1", "1:100"], ["ER"]]) == ["ER"]


def test_read_table_returns_the_rows_of_the_best_sheet(tmp_path):
    f = workbook(tmp_path / "s.xlsx", ("Ostalo", [("Mikrotom",), ("Termostat",), ("Kriostat",)]),
                 ("Antitela", [("Antitelo", "", "Klon", "", ""), ("ER", None, "SP1")]))
    assert L.read_table(f) == [["Antitelo", "", "Klon"], ["ER", "", "SP1"]]     # Excel's padding taken off


# ---------------------------------------------------------------- R16: refusals
_WHAT_TO_DO = re.compile(r"\b\w+(?:ite|jte)\b", re.IGNORECASE)                 # „Sačuvajte”, „Zatvorite”, …


def _says_what_to_do(msg: str) -> bool:
    """The message tells the user what to do: an imperative (Sačuvajte, Zatvorite, Pokušajte…) or the file
    types that can be imported."""
    return bool(_WHAT_TO_DO.search(msg)) or ".xlsx" in msg


def test_refuses_old_xls(tmp_path):
    (tmp_path / "s.xls").write_bytes(b"\xd0\xcf\x11\xe0" + b"\0" * 100)
    msg = refusal(tmp_path / "s.xls")
    assert ".xls" in msg and "Sačuvaj kao" in msg and ".xlsx" in msg


def test_refuses_unknown_type(tmp_path):
    f = tmp_path / "spisak.docx"
    f.write_bytes(b"PK\x03\x04")
    msg = refusal(f)
    assert ".txt" in msg and ".xlsx" in msg


def test_refuses_missing_file(tmp_path):
    assert "ne postoji" in refusal(tmp_path / "nema.txt")
    assert "ne postoji" in refusal(tmp_path / "nema.xlsx")


def test_refuses_too_large_file(tmp_path, monkeypatch):
    f = text_file(tmp_path / "s.txt", "ER\nPR\nCD3\n")
    monkeypatch.setattr(L, "IMPORT_MAX_BYTES", 5)
    assert "prevelik" in refusal(f)


def test_size_limit_is_the_largest_size_that_is_read(tmp_path, monkeypatch):
    # IMPORT_MAX_BYTES is the largest file that is still read; one byte more is refused
    f = text_file(tmp_path / "s.txt", "ER\nPR\n")
    monkeypatch.setattr(L, "IMPORT_MAX_BYTES", f.stat().st_size)
    assert names_in(f) == ["ER", "PR"]
    monkeypatch.setattr(L, "IMPORT_MAX_BYTES", f.stat().st_size - 1)
    assert "prevelik" in refusal(f)


@pytest.mark.parametrize("suffix", [".xlsx", ".xlsm"])
def test_refuses_damaged_workbook(tmp_path, suffix):
    f = tmp_path / ("s" + suffix)
    f.write_bytes(b"this is not a workbook \x00\x01\x02" * 20)
    msg = refusal(f)
    assert "nije ispravna Excel radna sveska" in msg and "sačuvajte" in msg


@pytest.mark.parametrize("error, phrase", [(PermissionError, "Ako je otvoren u Excelu, zatvorite ga"),
                                           (OSError, "Pokušajte ponovo")])
def test_refuses_file_that_cannot_be_opened_text(tmp_path, monkeypatch, error, phrase):
    f = text_file(tmp_path / "s.txt", "ER\n")
    original = Path.read_bytes

    def read_bytes(self):
        if Path(self) == f:
            raise error(13 if error is PermissionError else 5, "denied")
        return original(self)
    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert phrase in refusal(f)


@pytest.mark.parametrize("error, phrase", [(PermissionError, "Ako je otvoren u Excelu, zatvorite ga"),
                                           (OSError, "Pokušajte ponovo")])
def test_refuses_workbook_that_cannot_be_opened(tmp_path, monkeypatch, error, phrase):
    import openpyxl
    f = workbook(tmp_path / "s.xlsx", ("List1", [("ER",)]))

    def load_workbook(*a, **k):
        raise error(13 if error is PermissionError else 5, "denied")
    monkeypatch.setattr(openpyxl, "load_workbook", load_workbook)
    assert phrase in refusal(f)


def test_refuses_file_with_no_names(tmp_path):
    assert "nema nijednog naziva" in refusal(text_file(tmp_path / "a.txt", "1\n2\n\n1:100\n"))
    assert "nema nijednog naziva" in refusal(text_file(tmp_path / "b.txt", ""))
    assert "nema nijednog naziva" in refusal(text_file(tmp_path / "c.csv", "1;2\n3;4\n"))


def _refusal_cases(tmp_path):
    return {
        "xls": tmp_path / "s.xls",
        "unknown": tmp_path / "s.pdf",
        "missing": tmp_path / "nema.txt",
        "damaged": tmp_path / "bad.xlsx",
        "no_names": tmp_path / "brojevi.txt",
        "too_large": tmp_path / "veliki.txt",
    }


@pytest.mark.parametrize("case", ["xls", "unknown", "missing", "damaged", "no_names", "too_large", "open_in_excel",
                                  "disk_away"])
def test_every_refusal_is_serbian_and_says_what_to_do(tmp_path, monkeypatch, case):
    # R16: „Every refusal is a Serbian message that says what to do” – never English, never a bare statement
    paths = _refusal_cases(tmp_path)
    paths["xls"].write_bytes(b"\xd0\xcf\x11\xe0")
    paths["unknown"].write_bytes(b"%PDF")
    paths["damaged"].write_bytes(b"garbage" * 10)
    text_file(paths["no_names"], "1\n2\n")
    text_file(paths["too_large"], "ER\n" * 10)
    if case == "too_large":
        monkeypatch.setattr(L, "IMPORT_MAX_BYTES", 5)
    if case in ("open_in_excel", "disk_away"):
        import openpyxl
        err = PermissionError if case == "open_in_excel" else OSError

        def load_workbook(*a, **k):
            raise err(13 if err is PermissionError else 5, "denied")
        monkeypatch.setattr(openpyxl, "load_workbook", load_workbook)
        path = workbook(tmp_path / "ok.xlsx", ("List1", [("ER",)]))
    else:
        path = paths[case]
    msg = refusal(path)
    assert not re.search(r"\b(file|error|denied|not|the)\b", msg, re.IGNORECASE), msg      # no English
    assert _says_what_to_do(msg), msg


# ---------------------------------------------------------------- the register: check / add a list
def test_check_antibody_names_states(lab):
    db, u = lab
    ids = S.add_antibodies(db, u["imu"], ["ER", "PR", "ŠOX10"])
    db.lab.set_antibody_active(ids["PR"], False, u["imu"])
    names = ["ER", "pr", "šox10", "CD3", "X" * 61, "cd3", "", "  CD20  ", "Y" * 60]
    assert db.lab.check_antibody_names(names) == [
        ("ER", "listed"), ("pr", "removed"), ("šox10", "listed"), ("CD3", "new"), ("X" * 61, "long"),
        ("CD20", "new"), ("Y" * 60, "new")]


def test_add_antibody_names_adds_new_and_returning_skips_listed_and_long(lab):
    db, u = lab
    ids = S.add_antibodies(db, u["imu"], ["ER", "PR", "ŠOX10"])
    db.lab.set_available(ids["PR"], False, u["imu"])
    db.lab.set_antibody_active(ids["PR"], False, u["imu"])
    before = db.lab.stamp()
    added, skipped = db.lab.add_antibody_names(["er", "pr", "CD3", "X" * 61, "cd3", "šox10"], u["imu"])
    assert added == ["PR", "CD3"]                       # the returning one under its old spelling
    assert skipped == ["er", "X" * 61, "šox10"]
    now = listed(db)
    assert sorted(now) == ["CD3", "ER", "PR", "ŠOX10"]
    assert now["PR"]["id"] == ids["PR"] and now["PR"]["available"] == 1          # back, and available
    assert db.lab.stamp() > before


@pytest.mark.parametrize("listed_as, typed", [("Σ-1", "ς-1"), ("ẞ-test", "ß-test")])
def test_check_antibody_names_folds_case_of_every_alphabet(lab, listed_as, typed):
    # R15: without regard to letter case for every alphabet – the final sigma and the sharp s fold too
    db, u = lab
    S.add_antibodies(db, u["imu"], [listed_as])
    assert db.lab.check_antibody_names([typed]) == [(typed, "listed")]
    before = db.lab.stamp()
    assert db.lab.add_antibody_names([typed], u["imu"]) == ([], [typed])
    assert list(listed(db)) == [listed_as] and db.lab.stamp() == before


def test_add_antibody_names_with_nothing_new_writes_nothing(lab):
    db, u = lab
    S.add_antibodies(db, u["imu"], ["ER", "PR"])
    before = db.lab.stamp()
    assert db.lab.add_antibody_names(["ER", "pr"], u["imu"]) == ([], ["ER", "pr"])
    assert db.lab.stamp() == before


@pytest.mark.parametrize("who", ["his", "pat", "rez"])
def test_add_antibody_names_refused_for_others(lab, who):
    db, u = lab
    before = db.lab.stamp()
    with pytest.raises(L.LabError):
        db.lab.add_antibody_names(["CD3"], u[who])
    assert listed(db, False) == {} and db.lab.stamp() == before


def test_add_antibody_names_by_admin_and_by_technician_of_both(lab):
    db, u = lab
    assert db.lab.add_antibody_names(["CD3"], u["admin"]) == (["CD3"], [])
    assert db.lab.add_antibody_names(["CD5"], u["oba"]) == (["CD5"], [])


# ---------------------------------------------------------------- ImportAntibodiesDialog (the preview)
def test_preview_rows_states_summary_and_button(lab, dialogs):
    from sinoptik.ui.lab_window import ImportAntibodiesDialog as D
    db, u = lab
    ids = S.add_antibodies(db, u["imu"], ["ER", "PR"])
    db.lab.set_antibody_active(ids["PR"], False, u["imu"])
    d = dialogs.preview(db, [{"name": "", "rows": [["ER"], ["PR"], ["CD3"], ["X" * 61]]}], "spisak.txt")
    assert preview_rows(d) == [("ER", D.STATES["listed"]), ("PR", D.STATES["removed"]), ("CD3", D.STATES["new"]),
                               ("X" * 61, D.STATES["long"])]
    assert D.STATES == {"new": "novo", "listed": "već na spisku", "removed": "vraća se na spisak",
                        "long": "predugačak naziv – preskače se"}
    assert d.summary.text() == ("U fajlu: 4 · novih: 1 · vraća se na spisak: 1 · već na spisku: 1 · "
                                "predugačkih: 1")
    assert d.ok.text() == "Dodaj 2 na spisak" and d.ok.isEnabled()
    assert d.names() == ["PR", "CD3"]
    assert listed(db) == {"ER": listed(db)["ER"]}                      # nothing added by the preview itself


def test_preview_with_nothing_to_add_disables_the_button(lab, dialogs):
    db, u = lab
    S.add_antibodies(db, u["imu"], ["ER", "PR"])
    d = dialogs.preview(db, [["er"], ["PR"], ["Z" * 61]])                # the rows of a single list
    assert d.ok.text() == "Nema šta da se doda" and not d.ok.isEnabled()
    assert d.names() == []
    assert d.summary.text() == "U fajlu: 3 · novih: 0 · već na spisku: 2 · predugačkih: 1"


def _two_sheets(tmp_path):
    return workbook(tmp_path / "s.xlsx",
                    ("Ostalo", [("CD3",), ("CD20",)]),
                    ("Antitela", [("Antitelo", "Klon"), ("ER", "SP1"), ("PR", "16")]),
                    ("Skriveno", [("Tajna",)], "hidden"))


def test_preview_sheet_menu_only_for_several_sheets(lab, dialogs, tmp_path, qapp):
    db, _u = lab
    one = dialogs.preview(db, L.read_tables(workbook(tmp_path / "one.xlsx", ("List1", [("ER",), ("PR",)]))))
    one.show()
    qapp.processEvents()
    assert not one.sheet.isVisible()
    d = dialogs.preview(db, L.read_tables(_two_sheets(tmp_path)))
    d.show()
    qapp.processEvents()
    assert d.sheet.isVisible()
    assert [d.sheet.itemText(i) for i in range(d.sheet.count())] == ["Ostalo (2)", "Antitela (2)", "svi listovi"]
    assert d.sheet.currentText() == "Antitela (2)"                       # starts with the list of antibodies
    assert d.names() == ["ER", "PR"]


def test_preview_changing_the_sheet_and_all_sheets(lab, dialogs, tmp_path, qapp):
    db, _u = lab
    d = dialogs.preview(db, L.read_tables(_two_sheets(tmp_path)))
    d.show()
    d.sheet.setCurrentIndex(d.sheet.findText("Ostalo (2)"))
    qapp.processEvents()
    assert [n for n, _s in preview_rows(d)] == ["CD3", "CD20"]
    assert d.skip.value() == 0 and not d.column.isVisible()             # one column: no menu of columns
    d.sheet.setCurrentIndex(d.sheet.findText("svi listovi"))
    qapp.processEvents()
    assert d.names() == ["CD3", "CD20", "ER", "PR"]                      # each sheet guessed on its own, hidden not
    assert not d.skip.isVisible()
    assert d.ok.text() == "Dodaj 4 na spisak"


def test_preview_column_menu_only_when_several_text_columns(lab, dialogs, qapp):
    db, _u = lab
    one = dialogs.preview(db, [{"name": "", "rows": [["1", "ER"], ["2", "PR"]]}])
    one.show()
    qapp.processEvents()
    assert not one.column.isVisible()
    d = dialogs.preview(db, [{"name": "", "rows": [["Antitelo", "Klon"], ["ER", "SP1"], ["PR", "16"],
                                                   ["CD3", "LN10"]]}])
    d.show()
    qapp.processEvents()
    assert d.column.isVisible()
    texts = [d.column.itemText(i) for i in range(d.column.count())]
    assert len(texts) == 3 and texts[-1] == "sve kolone"
    assert texts[0].startswith("kolona A") and texts[1].startswith("kolona B")
    assert d.column.currentIndex() == 0 and d.skip.value() == 1
    assert d.names() == ["ER", "PR", "CD3"]
    d.column.setCurrentIndex(1)
    assert d.names() == ["SP1", "LN10"]                                  # „16” is not a name
    d.column.setCurrentIndex(d.column.findText("sve kolone"))
    assert d.names() == ["ER", "SP1", "PR", "CD3", "LN10"]


def test_preview_title_rows_corrected_by_hand(lab, dialogs):
    # the guess cannot know that „Imunohistohemija” is a title: the user sets „Naslovnih redova na vrhu” to 1
    db, _u = lab
    d = dialogs.preview(db, [{"name": "", "rows": [["Imunohistohemija"], ["ER"], ["PR"]]}])
    assert d.skip.value() == 0 and d.names() == ["Imunohistohemija", "ER", "PR"]
    d.skip.setValue(1)
    assert [n for n, _s in preview_rows(d)] == ["ER", "PR"]
    assert d.names() == ["ER", "PR"] and d.ok.text() == "Dodaj 2 na spisak"
    d.skip.setValue(0)
    assert d.names() == ["Imunohistohemija", "ER", "PR"]


def test_preview_comma_option(lab, dialogs, tmp_path, qapp):
    db, _u = lab
    f = text_file(tmp_path / "s.txt", "ER, PR\nHER2\n")
    d = dialogs.preview(db, L.read_tables(f), "s.txt")
    d.show()
    qapp.processEvents()
    assert d.names() == ["ER, PR", "HER2"]
    assert d.commas.isVisible()                                          # offered: a name holds a comma
    d.commas.setChecked(True)
    assert d.names() == ["ER", "PR", "HER2"]
    assert d.ok.text() == "Dodaj 3 na spisak"
    plain = dialogs.preview(db, [{"name": "", "rows": [["ER"], ["PR"]]}])
    plain.show()
    qapp.processEvents()
    assert not plain.commas.isVisible()


def test_preview_comma_option_applies_to_all_sheets(lab, dialogs, tmp_path, qapp):
    db, _u = lab
    f = workbook(tmp_path / "s.xlsx", ("A", [("ER, PR",), ("HER2",)]), ("B", [("CD3, CD5",)]))
    d = dialogs.preview(db, L.read_tables(f))
    d.sheet.setCurrentIndex(d.sheet.findText("svi listovi"))
    assert d.names() == ["ER, PR", "HER2", "CD3, CD5"]
    d.commas.setChecked(True)
    assert d.names() == ["ER", "PR", "HER2", "CD3", "CD5"]
    assert d.ok.text() == "Dodaj 5 na spisak"


def test_preview_names_only_new_or_returning(lab, dialogs):
    db, u = lab
    ids = S.add_antibodies(db, u["imu"], ["ER", "ŠOX10"])
    db.lab.set_antibody_active(ids["ŠOX10"], False, u["imu"])
    d = dialogs.preview(db, [{"name": "", "rows": [["er"], ["šox10"], ["CD3"], ["W" * 70]]}])
    assert d.names() == ["šox10", "CD3"]


# ---------------------------------------------------------------- AntibodiesDialog.import_file, end to end
def _exec(monkeypatch, result, seen=None):
    from sinoptik.ui.lab_window import ImportAntibodiesDialog

    def exec_(self):
        if seen is not None:
            seen.append(preview_rows(self))
        return result
    monkeypatch.setattr(ImportAntibodiesDialog, "exec", exec_)


def test_import_file_accepted(lab, dialogs, boxes, tmp_path, monkeypatch):
    db, u = lab
    said, _ = boxes
    S.add_antibodies(db, u["imu"], ["ER"])
    seen = []
    _exec(monkeypatch, 1, seen)
    f = workbook(tmp_path / "s.xlsx", ("Antitela", [("R.br.", "Antitelo"), (1, "ER"), (2, "CD3"), (3, "CD20")]))
    d = dialogs.antibodies(db, u["imu"])
    d.import_file(str(f))
    assert seen == [[("ER", "već na spisku"), ("CD3", "novo"), ("CD20", "novo")]]
    assert sorted(listed(db)) == ["CD20", "CD3", "ER"]
    assert said["information"] and "Dodato na spisak: 2" in said["information"][-1]
    assert [n for n, _s in table_rows(d)] == ["CD3", "CD20", "ER"]
    assert not said["warning"]


def test_import_file_reports_what_was_really_added(lab, protocols, dialogs, boxes, tmp_path, monkeypatch):
    # while the preview is open another computer adds one of the names: it is skipped, and the message counts
    # what was really added, not what the preview offered
    from sinoptik.db import CaseDB
    from sinoptik.ui.lab_window import ImportAntibodiesDialog
    db, u = lab
    said, _ = boxes

    def exec_(self):
        other = CaseDB(db.path, protocols)
        try:
            other.lab.add_antibody("CD3", u["imu"])
        finally:
            other.conn.close()
        return 1
    monkeypatch.setattr(ImportAntibodiesDialog, "exec", exec_)
    d = dialogs.antibodies(db, u["imu"])
    d.import_file(str(text_file(tmp_path / "s.txt", "CD3\nCD5\n")))
    assert sorted(listed(db)) == ["CD3", "CD5"]
    assert len(said["information"]) == 1
    assert "Dodato na spisak: 1." in said["information"][0] and "Preskočeno" in said["information"][0]
    assert not said["warning"] and not said["critical"]


def test_import_file_refused_adds_nothing(lab, dialogs, boxes, tmp_path, monkeypatch):
    db, u = lab
    said, _ = boxes
    _exec(monkeypatch, 0)
    before = db.lab.stamp()
    d = dialogs.antibodies(db, u["imu"])
    d.import_file(str(text_file(tmp_path / "s.txt", "CD3\nCD5\n")))
    assert listed(db) == {} and db.lab.stamp() == before
    assert not any(said.values())


def test_import_bad_file_one_warning_nothing_added(lab, dialogs, boxes, tmp_path, monkeypatch):
    db, u = lab
    said, _ = boxes
    seen = []
    _exec(monkeypatch, 1, seen)
    (tmp_path / "s.xlsx").write_bytes(b"garbage" * 50)
    d = dialogs.antibodies(db, u["imu"])
    d.import_file(str(tmp_path / "s.xlsx"))
    assert len(said["warning"]) == 1 and "Excel" in said["warning"][0]
    assert seen == [] and listed(db) == {}
    assert not said["information"] and not said["critical"]


def test_import_file_without_a_path_and_cancelled_file_dialog(lab, dialogs, boxes):
    db, u = lab
    said, _ = boxes
    d = dialogs.antibodies(db, u["imu"])
    d.import_file()                                                      # the file dialog answers „cancel”
    assert listed(db) == {} and not any(said.values())


def test_import_file_database_away_when_adding(lab, dialogs, boxes, tmp_path, monkeypatch):
    db, u = lab
    said, _ = boxes
    _exec(monkeypatch, 1)

    def away(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    d = dialogs.antibodies(db, u["imu"])
    monkeypatch.setattr(db.lab, "add_antibody_names", away)
    d.import_file(str(text_file(tmp_path / "s.txt", "CD3\n")))
    assert len(said["information"]) == 1 and "Baza trenutno nije dostupna" in said["information"][0]
    assert not said["warning"] and not said["critical"]
    assert listed(db) == {}


def test_import_file_database_away_when_previewing(lab, dialogs, boxes, tmp_path, monkeypatch):
    db, u = lab
    said, _ = boxes
    seen = []
    _exec(monkeypatch, 1, seen)

    def away(*a, **k):
        raise sqlite3.OperationalError("disk I/O error")
    d = dialogs.antibodies(db, u["imu"])
    monkeypatch.setattr(db.lab, "check_antibody_names", away)
    d.import_file(str(text_file(tmp_path / "s.txt", "CD3\n")))
    assert len(said["information"]) == 1 and "Baza trenutno nije dostupna" in said["information"][0]
    assert seen == [] and listed(db) == {}


# ---------------------------------------------------------------- AntibodiesDialog (R7)
def test_table_in_natural_order_with_states(lab, dialogs):
    db, u = lab
    ids = S.add_antibodies(db, u["imu"], ["CD20", "CD3", "ER", "CD10", "cd5"])
    db.lab.set_available(ids["ER"], False, u["imu"])
    d = dialogs.antibodies(db, u["imu"])
    assert table_rows(d) == [("CD3", "dostupno"), ("cd5", "dostupno"), ("CD10", "dostupno"), ("CD20", "dostupno"),
                             ("ER", "nije trenutno dostupno")]
    assert d.count.text() == "Na spisku: 5 · trenutno nedostupno: 1"


def test_filter(lab, dialogs):
    db, u = lab
    S.add_antibodies(db, u["imu"], ["CD20", "CD3", "CD10", "ER", "ŠOX10"])
    d = dialogs.antibodies(db, u["imu"])
    d.filter.setText("cd1")
    assert [n for n, _s in table_rows(d)] == ["CD10"]
    d.filter.setText("  cd ")
    assert [n for n, _s in table_rows(d)] == ["CD3", "CD10", "CD20"]
    d.filter.setText("šox")
    assert [n for n, _s in table_rows(d)] == ["ŠOX10"]
    assert d.count.text() == "Na spisku: 5 · trenutno nedostupno: 0"     # the counter counts the whole list
    d.filter.setText("")
    assert d.table.rowCount() == 5


def test_availability_one_row(lab, dialogs, boxes):
    db, u = lab
    S.add_antibodies(db, u["imu"], ["ER", "PR"])
    d = dialogs.antibodies(db, u["imu"])
    assert not d.b_off.isEnabled() and not d.b_on.isEnabled()           # nothing selected
    select(d, "ER")
    assert d.b_off.isEnabled() and not d.b_on.isEnabled()
    d.b_off.click()
    assert listed(db)["ER"]["available"] == 0 and listed(db)["PR"]["available"] == 1
    assert dict(table_rows(d))["ER"] == "nije trenutno dostupno"
    assert d.count.text() == "Na spisku: 2 · trenutno nedostupno: 1"
    select(d, "ER")
    assert d.b_on.isEnabled() and not d.b_off.isEnabled()
    d.b_on.click()
    assert listed(db)["ER"]["available"] == 1
    assert not any(boxes[0].values())


def test_availability_several_rows(lab, dialogs):
    db, u = lab
    ids = S.add_antibodies(db, u["imu"], ["ER", "PR", "CD3"])
    db.lab.set_available(ids["PR"], False, u["imu"])
    d = dialogs.antibodies(db, u["imu"])
    select(d, "ER", "PR", "CD3")
    assert d.b_off.isEnabled() and d.b_on.isEnabled()                   # mixed: both
    d.b_off.click()
    assert {n: a["available"] for n, a in listed(db).items()} == {"ER": 0, "PR": 0, "CD3": 0}
    select(d, "ER", "CD3")
    assert d.b_on.isEnabled() and not d.b_off.isEnabled()
    d.b_on.click()
    assert {n: a["available"] for n, a in listed(db).items()} == {"ER": 1, "PR": 0, "CD3": 1}


def test_new_antibody(lab, dialogs, boxes):
    db, u = lab
    said, reply = boxes
    d = dialogs.antibodies(db, u["imu"])
    reply["text"] = ("  CD   99 ", True)
    button(d, "Novo antitelo…").click()
    assert list(listed(db)) == ["CD 99"] and [n for n, _s in table_rows(d)] == ["CD 99"]
    reply["text"] = ("cd 99", True)
    button(d, "Novo antitelo…").click()
    assert len(said["warning"]) == 1 and "već na spisku" in said["warning"][0]
    reply["text"] = ("Q" * 61, True)
    button(d, "Novo antitelo…").click()
    assert len(said["warning"]) == 2 and "najviše 60" in said["warning"][1]
    reply["text"] = ("CD7", False)                                       # cancelled
    button(d, "Novo antitelo…").click()
    assert list(listed(db)) == ["CD 99"]


def test_add_many_with_report(lab, dialogs, boxes):
    db, u = lab
    said, reply = boxes
    S.add_antibodies(db, u["imu"], ["ER"])
    d = dialogs.antibodies(db, u["imu"])
    reply["multi"] = ("1. er\n2) CD3\n\n- p63\n• CD20\n" + "L" * 61 + "\n", True)
    button(d, "Dodaj više…").click()
    assert sorted(listed(db)) == ["CD20", "CD3", "ER", "p63"]
    msg = said["information"][-1]
    assert msg.startswith("Dodato: 3.")
    assert "Već na spisku (1): er" in msg
    assert "Predugačak naziv" in msg and "(1)" in msg.split("Predugačak naziv")[1]
    assert [n for n, _s in table_rows(d)] == ["CD3", "CD20", "ER", "p63"]


def test_add_many_one_line_with_commas(lab, dialogs, boxes):
    db, u = lab
    said, reply = boxes
    d = dialogs.antibodies(db, u["imu"])
    reply["multi"] = ("ER, PR, Ki-67", True)
    button(d, "Dodaj više…").click()
    assert sorted(listed(db)) == ["ER", "Ki-67", "PR"]
    assert said["information"][-1].startswith("Dodato: 3.")


def test_add_many_several_lines_are_not_split_at_commas(lab, dialogs, boxes):
    # R15: only a list written in a single line is split at the commas
    db, u = lab
    said, reply = boxes
    d = dialogs.antibodies(db, u["imu"])
    reply["multi"] = ("ER\nCK AE1, AE3\n", True)
    button(d, "Dodaj više…").click()
    assert sorted(listed(db)) == ["CK AE1, AE3", "ER"]
    assert said["information"][-1].startswith("Dodato: 2.")


def test_rename_and_its_refusals(lab, dialogs, boxes):
    db, u = lab
    said, reply = boxes
    ids = S.add_antibodies(db, u["imu"], ["CD3", "ER", "PR"])
    db.lab.set_antibody_active(ids["PR"], False, u["imu"])
    d = dialogs.antibodies(db, u["imu"])
    select(d, "CD3", "ER")
    assert not d.b_rename.isEnabled()                                    # only one at a time
    select(d, "CD3")
    assert d.b_rename.isEnabled()
    reply["text"] = ("CD4", True)
    d.b_rename.click()
    assert sorted(listed(db)) == ["CD4", "ER"] and listed(db)["CD4"]["id"] == ids["CD3"]
    for answer, phrase in (("er", "već na spisku"), ("pr", "Prikaži uklonjena"), ("R" * 61, "najviše 60")):
        select(d, "CD4")
        reply["text"] = (answer, True)
        d.b_rename.click()
        assert phrase in said["warning"][-1]
        assert sorted(listed(db)) == ["CD4", "ER"]
    assert len(said["warning"]) == 3


def test_remove_asks_first_and_show_removed_puts_back(lab, dialogs, boxes):
    from PySide6.QtWidgets import QMessageBox
    db, u = lab
    said, reply = boxes
    S.add_antibodies(db, u["imu"], ["ER", "PR"])
    d = dialogs.antibodies(db, u["imu"])
    select(d, "ER")
    assert d.b_remove.text() == "Ukloni sa spiska"
    reply["question"] = QMessageBox.No
    d.b_remove.click()
    assert len(said["question"]) == 1 and "ER" in said["question"][0]
    assert sorted(listed(db)) == ["ER", "PR"]                            # No: nothing
    reply["question"] = QMessageBox.Yes
    select(d, "ER")
    d.b_remove.click()
    assert sorted(listed(db)) == ["PR"] and [n for n, _s in table_rows(d)] == ["PR"]
    assert d.count.text() == "Na spisku: 1 · trenutno nedostupno: 0"
    d.show_removed.setChecked(True)
    assert table_rows(d) == [("ER", "uklonjeno sa spiska"), ("PR", "dostupno")]
    assert d.count.text() == "Na spisku: 1 · trenutno nedostupno: 0"
    select(d, "ER")
    assert d.b_remove.text() == "Vrati na spisak"
    assert not d.b_off.isEnabled() and not d.b_on.isEnabled()
    asked = len(said["question"])
    d.b_remove.click()
    assert len(said["question"]) == asked                                # putting back asks nothing
    assert sorted(listed(db)) == ["ER", "PR"]
    assert dict(table_rows(d))["ER"] == "dostupno"


# ---------------------------------------------------------------- R15: names across alphabets
@pytest.mark.parametrize("first, second", [("ŠOX10", "šox10"), ("λ", "Λ"), ("Čk-ž", "čK-Ž")])
def test_add_same_name_other_case_refused(lab, dialogs, boxes, first, second):
    db, u = lab
    said, reply = boxes
    d = dialogs.antibodies(db, u["imu"])
    reply["text"] = (first, True)
    button(d, "Novo antitelo…").click()
    reply["text"] = (second, True)
    button(d, "Novo antitelo…").click()
    assert list(listed(db)) == [first]
    assert len(said["warning"]) == 1 and "već na spisku" in said["warning"][0]
    reply["multi"] = (second, True)
    button(d, "Dodaj više…").click()
    assert list(listed(db)) == [first] and said["information"][-1].startswith("Dodato: 0.")


@pytest.mark.parametrize("first, second", [("ŠOX10", "šox10"), ("λ", "Λ")])
def test_rename_to_same_name_other_case_refused(lab, dialogs, boxes, first, second):
    db, u = lab
    said, reply = boxes
    S.add_antibodies(db, u["imu"], [first, "CD3"])
    d = dialogs.antibodies(db, u["imu"])
    select(d, "CD3")
    reply["text"] = (second, True)
    d.b_rename.click()
    assert sorted(listed(db)) == sorted([first, "CD3"])
    assert len(said["warning"]) == 1 and "već na spisku" in said["warning"][0]


def test_import_same_names_other_case_are_already_listed(lab, dialogs, boxes, tmp_path, monkeypatch):
    db, u = lab
    said, _ = boxes
    S.add_antibodies(db, u["imu"], ["ŠOX10", "λ"])
    seen = []
    _exec(monkeypatch, 1, seen)
    d = dialogs.antibodies(db, u["imu"])
    d.import_file(str(text_file(tmp_path / "s.txt", "šox10\nΛ\nŠox10\n", "utf-16")))
    assert seen == [[("šox10", "već na spisku"), ("Λ", "već na spisku")]]
    assert sorted(listed(db)) == sorted(["ŠOX10", "λ"])
    assert "Dodato na spisak: 0" in said["information"][-1]


def test_import_returning_antibody_keeps_its_old_spelling(lab, dialogs, boxes, tmp_path, monkeypatch):
    db, u = lab
    said, _ = boxes
    ids = S.add_antibodies(db, u["imu"], ["ŠOX10", "λ"])
    for n in ("ŠOX10", "λ"):
        db.lab.set_antibody_active(ids[n], False, u["imu"])
    seen = []
    _exec(monkeypatch, 1, seen)
    d = dialogs.antibodies(db, u["imu"])
    d.import_file(str(text_file(tmp_path / "s.csv", "Antitelo\nšox10\nΛ\n", "utf-8-sig")))
    assert seen == [[("šox10", "vraća se na spisak"), ("Λ", "vraća se na spisak")]]
    assert sorted(listed(db)) == sorted(["ŠOX10", "λ"])
    assert {a["id"] for a in listed(db).values()} == {ids["ŠOX10"], ids["λ"]}
    assert "Dodato na spisak: 2" in said["information"][-1]


# ---------------------------------------------------------------- R18: Enter presses nothing
def test_enter_in_search_field_presses_nothing(lab, dialogs, boxes, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    db, u = lab
    said, _ = boxes
    S.add_antibodies(db, u["imu"], ["ER", "PR"])
    d = dialogs.antibodies(db, u["imu"])
    d.show()
    qapp.processEvents()
    select(d, "ER")
    d.filter.setFocus()
    QTest.keyClick(d.filter, Qt.Key_Return)
    QTest.keyClick(d.filter, Qt.Key_Enter)
    qapp.processEvents()
    assert listed(db)["ER"]["available"] == 1 and listed(db)["PR"]["available"] == 1
    assert d.isVisible() and d.result() == 0
    assert not any(said.values())


def test_enter_in_the_table_presses_nothing(lab, dialogs, boxes, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    db, u = lab
    said, _ = boxes
    S.add_antibodies(db, u["imu"], ["ER", "PR"])
    d = dialogs.antibodies(db, u["imu"])
    d.show()
    qapp.processEvents()
    select(d, "ER")
    QTest.keyClick(d.table, Qt.Key_Return)
    qapp.processEvents()
    assert listed(db)["ER"]["available"] == 1
    assert d.isVisible() and not any(said.values())


def test_enter_on_a_focused_button_still_presses_it(lab, dialogs, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    db, u = lab
    S.add_antibodies(db, u["imu"], ["ER", "PR"])
    d = dialogs.antibodies(db, u["imu"])
    d.show()
    qapp.processEvents()
    select(d, "ER")
    d.b_off.setFocus()
    QTest.keyClick(d.b_off, Qt.Key_Return)
    qapp.processEvents()
    assert listed(db)["ER"]["available"] == 0 and listed(db)["PR"]["available"] == 1


def test_enter_in_title_rows_does_not_accept_the_import(lab, dialogs, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    db, _u = lab
    d = dialogs.preview(db, [{"name": "", "rows": [["Imunohistohemija"], ["ER"], ["PR"]]}])
    d.show()
    qapp.processEvents()
    assert d.ok.isEnabled()
    d.skip.setFocus()
    d.skip.setValue(1)
    QTest.keyClick(d.skip, Qt.Key_Return)
    QTest.keyClick(d.skip, Qt.Key_Enter)
    qapp.processEvents()
    assert d.isVisible() and d.result() == 0
    assert d.names() == ["ER", "PR"]


def test_enter_on_the_focused_add_button_accepts_the_import(lab, dialogs, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    db, _u = lab
    d = dialogs.preview(db, [{"name": "", "rows": [["ER"], ["PR"]]}])
    d.show()
    qapp.processEvents()
    d.ok.setFocus()
    QTest.keyClick(d.ok, Qt.Key_Return)
    qapp.processEvents()
    assert d.result() == 1 and not d.isVisible()
    assert listed(db) == {}                                              # the preview itself adds nothing
