"""v0.32: case list search only by PH protocol number, hospital patient ID or organ; big search admin only."""
from pathlib import Path

import pytest

from sinoptik.auth import PERMISSIONS
from sinoptik.db import CaseDB, fold, organ_protocols
from sinoptik.engine import load_all

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def test_fold():
    assert fold("Želudac – Đ") == "zeludac – d"


def test_organ_protocols(protocols):
    assert "stomach" in organ_protocols(protocols, "zeludac")
    assert "breast_invasive_res" in organ_protocols(protocols, "Dojka")
    assert "breast_invasive_res" not in organ_protocols(protocols, "karcinom")   # only the organ part
    assert organ_protocols(protocols, "d") == []                                 # too short


def test_quick_search(protocols, tmp_path):
    db = CaseDB(tmp_path / "q.db", protocols)
    breast, stomach = protocols["breast_invasive_res"], protocols["stomach"]
    a = db.save(None, {"case_number": "1234/26", "patient_id": "HID-777"}, breast, {}, "adenokarcinom", "draft")
    b = db.save(None, {"case_number": "88/26", "patient_id": "HID-999"}, stomach, {}, "adenokarcinom", "draft")
    ids = lambda t: {c["id"] for c in db.quick_search(t)}
    assert ids("") == {a, b}
    assert ids("1234/26") == {a} and ids("1234-26") == {a}
    assert ids("HID-999") == {b}
    assert ids("želudac") == {b} and ids("zeludac") == {b} and ids("dojka") == {a}
    assert ids("adeno") == set()                     # report text is not searched from the case list
    assert db.search("adeno")                        # ... but still is in the administrator's Pretraga


def test_big_search_admin_only():
    assert PERMISSIONS["search"] == {"admin"}
