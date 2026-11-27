"""v0.48: the ex tempore number finds the ex tempore case and its linked regular case (case list and Pretraga)."""
from pathlib import Path

import pytest

from sinoptik import frozen
from sinoptik import search_export as SE
from sinoptik.db import CaseDB
from sinoptik.engine import load_all

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    def mk(name, full, role):
        return db.users.create(name, full, role, "lozinka-1234", title="dr", must_change=False)
    return mk("admin", "Ana Admin", "admin"), mk("pat", "Petar Patolog", "pathologist"), \
        mk("pat2", "Vera Druga", "pathologist")


def _pair(db, protocols, user=None):
    """An ex tempore case 812/26 (signed) with the linked regular case 813/26, and an unrelated case 900/26."""
    breast = protocols["breast_invasive_res"]
    et = db.save(None, {"case_number": "812/26", "patient_id": "HID-1", "et_stage": "gross",
                        "assigned_to": user.username if user else None}, breast, {}, "makro", "draft", user=user)
    db.save(et, {"case_number": "812/26", "patient_id": "HID-1", "et_stage": "finding",
                 "assigned_to": user.username if user else None}, breast, {}, "nalaz", "final", user=user,
            expected_rev=db.rev(et))
    main = db.create_linked_case(et, "813/26", breast, user=user)
    other = db.save(None, {"case_number": "900/26", "patient_id": "HID-2"}, breast, {}, "x", "draft", user=user)
    return et, main, other


def test_quick_search_both_ways(protocols, tmp_path):
    db = CaseDB(tmp_path / "q.db", protocols)
    et, main, other = _pair(db, protocols)
    rows = lambda t: {r["id"]: r for r in db.quick_search(t)}
    back = rows("813/26")                                         # the regular number: both too, owner first
    assert set(back) == {main, et} and back[et]["et_hit"] and not back[main]["et_hit"]
    assert [r["id"] for r in db.quick_search("813/26")] == [main, et]
    assert [r["id"] for r in db.quick_search("812/26")] == [et, main]
    found = rows("812/26")
    assert set(found) == {et, main}                               # the ex tempore number: both
    assert found[main]["et_hit"] and not found[et]["et_hit"]      # the linked one is marked as found through it
    assert found[main]["et_number"] == "812/26" and found[main]["et_case"] == et
    assert found[et]["et_stage"] == "finding" and found[et]["et_number"] is None and found[et]["et_case"] is None
    assert set(rows("812-26")) == {et, main}
    assert set(rows("HID-1")) == {et, main} and not any(r["et_hit"] for r in rows("HID-1").values())
    every = {r["id"]: r for r in db.quick_search("")}             # the fields are on every row
    assert set(every) == {et, main, other}
    assert all({"et_stage", "et_case", "et_number", "et_hit"} <= set(r) for r in every.values())
    assert every[main]["et_number"] == "812/26" and every[other]["et_number"] is None
    assert not any(r["et_hit"] for r in every.values())
    assert {r["id"]: r["et_number"] for r in db.patient_cases("HID-1")} == {et: None, main: "812/26"}


def test_quick_search_user_filter(protocols, tmp_path):
    db = CaseDB(tmp_path / "u.db", protocols)
    admin, pat, pat2 = _users(db)
    et, main, _ = _pair(db, protocols, user=pat)
    db.conn.execute("UPDATE cases SET created_by=NULL, prepared_by=NULL, finalized_by=NULL, assigned_to='pat2'"
                    " WHERE id=?", (main,))                       # the regular case is with a colleague
    db.conn.commit()
    ids = lambda user, t: {r["id"] for r in db.quick_search(t, user=user)}
    assert ids(pat, "812/26") == {et}                             # the linked case only for whoever may see it
    assert ids(pat2, "812/26") == {main} and ids(pat2, "813/26") == {main}
    assert ids(admin, "812/26") == {et, main}
    assert ids(pat, "813/26") == {et} and ids(admin, "813/26") == {et, main}


def test_list_label(protocols, tmp_path):
    db = CaseDB(tmp_path / "l.db", protocols)
    breast = protocols["breast_invasive_res"]
    waiting = db.save(None, {"case_number": "820/26", "et_stage": "finding"}, breast, {}, "makro", "draft")
    et, main, other = _pair(db, protocols)
    found = {r["id"]: r for r in db.quick_search("812/26")}
    assert frozen.list_label(found[main]) == ("813/26 (ex tempore 812/26)", "povezan")
    assert frozen.list_label(found[et]) == ("ET 812/26", "")          # signed: no stage
    assert frozen.list_label({r["id"]: r for r in db.quick_search("813/26")}[et]) == ("ET 812/26", "povezan")
    every = {r["id"]: r for r in db.quick_search("")}
    assert frozen.list_label(every[main]) == ("813/26 (ex tempore 812/26)", "")
    assert frozen.list_label(every[waiting]) == ("ET 820/26", "čeka ex tempore nalaz")
    assert frozen.list_label(every[other]) == ("900/26", "")


def test_admin_search(protocols, tmp_path):
    db = CaseDB(tmp_path / "a.db", protocols)
    et, main, other = _pair(db, protocols)
    ids = lambda t: {r["id"] for r in db.search(t)}
    assert ids("812/26") == {et, main} and ids("813/26") == {et, main} and ids("900/26") == {other}
    assert {r["id"]: r["et_number"] for r in db.search("812/26")} == {et: None, main: "812/26"}
    assert set(db.search_values([], text="812/26")) == {et, main}
    header, rows = SE.build_table(db, [et, main, other], [], protocols)
    assert [r[0] for r in rows] == ["812/26", "813/26 (ex tempore 812/26)", "900/26"]
