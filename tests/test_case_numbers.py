"""v0.40: case numbers nnnnn/yy and ranges nnnnn-nnnnn/yy; any number of a range finds and opens the case."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import casenum  # noqa: E402
from sinoptik import frozen as F  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "n.db", protocols)
    mk = lambda n, full, role: db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False)
    users = {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist")}
    return db, users


def _save(db, protocols, number, user=None, pid="HID-1"):
    return db.save(None, {"case_number": number, "patient_id": pid}, protocols["stomach"], {}, "tekst", "draft",
                   user=user) if user is not None else \
        db.save(None, {"case_number": number, "patient_id": pid}, protocols["stomach"], {}, "tekst", "draft")


def test_parse_and_check():
    k = casenum.parse(" 0110 - 0114 / 2026 ")
    assert (k.first, k.last, k.year) == (110, 114, 2026) and k.is_range and k.text() == "110-114/26"
    assert k.keys() == ["110/26", "111/26", "112/26", "113/26", "114/26"]
    assert casenum.parse("01234/26").text() == "1234/26" and casenum.parse("1234-26").text() == "1234/26"
    assert casenum.parse("abc") is None and casenum.parse("") is None
    assert casenum.check("12345/26")[0].text() == "12345/26"
    assert casenum.check("110-114/26")[0].is_range
    for bad in ("", "abc", "0/26", "15001/26", "114-110/26", "110-110/26", "1-51/26", "110-114"):
        k, why = casenum.check(bad)
        assert k is None and why, bad
    assert casenum.check("1-50/26")[0] is not None
    assert casenum.case_numbers("110-112/26") == ["110/26", "111/26", "112/26"]
    assert casenum.case_numbers("x") == [] and casenum.first_key("110-114/26") == "110/26"


def test_any_number_finds_the_range(env, protocols):
    db, u = env
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 14
    r = _save(db, protocols, "110-114/26")
    s = _save(db, protocols, "200/26", pid="HID-2")
    for n in ("110/26", "112/26", "114/26", "0113/2026", "113-26"):
        found = db.numbered_cases(n)
        assert [c["id"] for c in found] == [r] and not found[0]["exact"], n
        assert {c["id"] for c in db.quick_search(n)} == {r}, n
        assert r in {c["id"] for c in db.search(n)}, n
    assert db.numbered_cases("110-114/26")[0]["exact"]
    assert [c["id"] for c in db.numbered_cases("114-116/26")] == [r]      # a partial overlap is found too
    assert db.numbered_cases("115/26") == [] and db.numbered_cases("112/25") == []
    assert db.numbered_cases("110-114/26", exclude=r) == []
    assert {c["id"] for c in db.quick_search("200/26")} == {s}
    db.delete(r)
    assert db.numbered_cases("112/26") == []
    assert db.conn.execute("SELECT COUNT(*) FROM case_nums WHERE case_id=?", (r,)).fetchone()[0] == 0


def test_migration_fills_numbers(protocols, tmp_path):
    path = tmp_path / "old.db"
    db = CaseDB(path, protocols)
    a = _save(db, protocols, "0812/2026")
    db.conn.execute("DROP TABLE case_nums")
    db.conn.execute("PRAGMA user_version = 8")
    db.conn.commit()
    db.conn.close()
    db = CaseDB(path, protocols)
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert [c["id"] for c in db.numbered_cases("812/26")] == [a]
    assert list(tmp_path.glob(f"old_pre-v{SCHEMA_VERSION}_*.db"))


def test_frozen_with_range(env, protocols):
    """v0.48: the ex tempore case is one number; its regular number (typed) may be a range."""
    db, u = env
    p = protocols["stomach"]
    et = db.save(None, {"case_number": "110/26", "patient_id": "HID-1", "et_stage": F.STAGE_FINDING}, p,
                 {"_ex_tempore": {"active": True, "text": "Benigno."}}, "tekst", "final")
    rest = db.create_linked_case(et, "111-114/26", p)
    assert db.get(rest)["case_number"] == "111-114/26"
    assert [c["id"] for c in db.numbered_cases("112/26")] == [rest]
    assert db.et_link(rest)[0] == "main" and db.et_link(rest)[1]["id"] == et
    assert db.et_link(et)[0] == "frozen" and db.et_link(et)[1]["id"] == rest


# ---------------------------------------------------------------- the window (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _close(w):
    from PySide6.QtWidgets import QApplication
    from sinoptik.ui.main_window import _ActivityFilter
    w.dirty = False
    w.close()
    for f in w.findChildren(_ActivityFilter):
        QApplication.instance().removeEventFilter(f)


def test_window_ranges(qapp, env, protocols, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox
    import sinoptik.ui.main_window as MW
    db, u = env
    warned, asked = [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: warned.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)
    w = MW.MainWindow(protocols, db, u["pat"])
    w.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
    try:
        w.f_case.setText(" 0110 - 0114/2026")
        w.f_pid.setText("P-1")
        assert w.save("draft")
        rng = w.case_id
        assert db.get(rng)["case_number"] == "110-114/26" and w.f_case.text() == "110-114/26"

        w.new_case(ask=False)                                  # 112/26 opens 110-114/26 directly
        w.f_case.setText("112/26")
        w._recall_case()
        assert w.case_id == rng and w.f_case.text() == "110-114/26"

        w.new_case(ask=False)                                  # a partial overlap is refused
        w.f_case.setText("113-116/26")
        n = db.count()
        assert not w.save("draft") and db.count() == n and any("preklapa" in m for m in warned)

        warned.clear()
        w.new_case(ask=False)                                  # a bad number is refused with the hint
        w.f_case.setText("114-110/26")
        assert not w.save("draft") and any("drugi broj" in m for m in warned)

        w.new_case(ask=False)                                  # the exact range: asked, then opened
        w.f_case.setText("110-114/26")
        asked.clear()
        w._recall_case()
        assert asked and "110-114/26" in asked[0] and w.case_id == rng
    finally:
        _close(w)


# ---------------------------------------------------------------- v0.42.2: one normaliser for every place

@pytest.mark.parametrize("text", ["10926/26", "10926 /26", "10926  /  26", "10926\t/\t26", "10926 / 26",
                                  "  10926  / 26  ", "10926 ∕ 26", "010926  /  2026"])
def test_spaces_around_slash_never_matter_when_typed(text):
    from sinoptik import casenum
    assert casenum.parse(text) == casenum.CaseNo(10926, 10926, 2026)
    assert casenum.check(text)[0].text() == "10926/26"
    assert casenum.case_numbers(text) == ["10926/26"]


def test_ranges_with_spaces_and_dashes():
    from sinoptik import casenum
    for text in ("110  -  114  /  26", "110 – 114 / 26", "110−114/26"):
        assert casenum.check(text)[0].text() == "110-114/26"


def test_tidy():
    from sinoptik.casenum import tidy
    assert tidy("10926   / \t26") == "10926/26" and tidy("10926 _ 26") == "10926 _ 26"
    assert tidy("10926 _ 26", ocr=True) == "10926/26" and tidy("10926/ / 26", ocr=True) == "10926/26"
    assert tidy("10926_1_01") == "10926_1_01"
    assert tidy("000003", ocr=True) == "000003" and tidy("") == "" and tidy(None) == ""
