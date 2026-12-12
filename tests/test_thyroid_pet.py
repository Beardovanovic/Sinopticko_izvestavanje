"""v0.146.0 – PET avidity per nodule (a colleague's report passed on by Bojan, 11 Dec 2026; ACR TI-RADS FAQ-111 "How do
you handle PET positive thyroid nodules?"). Before, the indication „PET-CT” gave every nodule over 10 mm the PET FNA
line; now only a nodule ticked „Nakupljanje FDG na PET-CT” gets it. Rules version 6; a report signed under rules 5 keeps
its exam-level line. Finding: /mnt/project-files/rads/provera-pet-afp.md."""
import json
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import thyroid as T  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

DOC = SimpleNamespace(username="nm", can=lambda a: a in (T.PERM_EDIT, T.PERM_SIGN))
NONE_LINE = (T.NONE, "Punkcija i praćenje nisu potrebni.")


def _nod(size, **values) -> dict:
    v = {"lobe": ["right"], "third": ["lower"], "size_mm": size, "composition": "solid",
         "echogenicity": "isoechoic", "shape": "oval", "margin": "smooth", "foci": ["none"]}
    v.update(values)
    return v


def _report(*nodules, indication="pet", **extra) -> dict:
    r = T.blank("104242", "2026-12-11", "nm", "both")
    r["answers"] = {"age_years": "52", "indication": indication, "cmp": "none"}
    r["nodules"] = []
    for i, v in enumerate(nodules, 1):
        f = T.new_nodule(i)
        f["values"] = dict(v)
        r["nodules"].append(f)
    r.update(extra)
    for f in r["nodules"]:
        f["rec"] = T.default_rec(r, f["n"]) or ["Kontrola."]
    return r


def _colleague(first_ticked=True, second_ticked=False, **extra):
    """The report's own example: two TR3 nodules, 14 and 13 mm, only the first PET-positive."""
    return _report(_nod(["14", "10", "9"], **({"pet": ["yes"]} if first_ticked else {})),
                   _nod(["13", "9", "8"], **({"pet": ["yes"]} if second_ticked else {})), **extra)


def test_rules_version_is_6():
    assert T.RULES >= 6 and T.blank()["rules"] == T.RULES              # 7 since the recheck by test cases
    assert T._rules6({}) and not T._rules6({"_rules": 5})
    assert T.report_rules6({"status": "draft", "rules": 5}) and not T.report_rules6({"status": "final", "rules": 5})


def test_pet_field_is_per_nodule():
    f = T.NODULE_BY_KEY["pet"]
    assert f in T.NODULE_OTHER and f.kind == "check" and [o.id for o in f.options] == ["yes"]
    assert "pet" in [o.id for o in T.INDICATION[1].options]                     # the indication stays as it was


def test_the_colleagues_example_only_the_avid_nodule_gets_the_pet_line():
    ev = T.evaluate(_colleague())
    assert ev[1]["acr"] == 3 and ev[2]["acr"] == 3
    assert ev[1]["rec_acr"] == [(T.FNA, T.PET_LINE_10)]                        # rules 8: „od 10 mm ili veći”
    assert ev[2]["rec_acr"] == [NONE_LINE]                                     # the ordinary ACR TI-RADS line
    r = _colleague()
    assert any(T.PET_LINE_10 in x for x in r["nodules"][0]["rec"])
    assert not any("PET" in x for x in r["nodules"][1]["rec"])


def test_both_ticked_both_get_it_and_size_still_counts():
    ev = T.evaluate(_colleague(second_ticked=True))
    assert ev[1]["rec_acr"] == ev[2]["rec_acr"] == [(T.FNA, T.PET_LINE_10)]
    small = _report(_nod(["9", "8", "7"], pet=["yes"]))                          # under 10 mm (rules 8: ≥ 10 mm)
    assert not any("PET" in t for _k, t in T.evaluate(small)[1]["rec_acr"])
    big = _report(_nod(["30", "8", "9"], pet=["yes"]))                          # an ACR FNA line stays as it is
    assert T.evaluate(big)[1]["rec_acr"] == [(T.FNA, "Indikovana punkcija (FNA): čvor ≥ 25 mm.")]
    child = _colleague()
    child["answers"]["age_years"] = "12"
    assert T.evaluate(child)[1]["rec_acr"] == []


def test_the_tick_counts_whatever_the_indication():
    r = _report(_nod(["14", "10", "9"], pet=["yes"]), _nod(["13", "9", "8"]), indication="follow_up")
    ev = T.evaluate(r)
    assert ev[1]["rec_acr"] == [(T.FNA, T.PET_LINE_10)] and ev[2]["rec_acr"] == [NONE_LINE]
    assert not T.pet_unassigned(r)


def test_pet_indication_without_a_ticked_nodule_must_be_answered_before_signing():
    r = _colleague(first_ticked=False)
    ev = T.evaluate(r)
    assert ev[1]["rec_acr"] == ev[2]["rec_acr"] == [NONE_LINE]                # never applied to all
    assert T.pet_unassigned(r) and ("n1.pet", T.PET_MISSING) in T.missing(r)
    assert ("n1.pet", T.PET_MISSING) not in T.missing(_colleague())
    other = _colleague(first_ticked=False)
    other["answers"]["indication"] = "palpable"
    assert not T.pet_unassigned(other)
    empty = _report(no_nodules=True)
    assert not T.pet_unassigned(empty)


def test_the_printed_report_names_the_avid_nodule():
    text = T.report_text(_colleague())
    part1, part2 = text.split("Čvor 2", 1) if "Čvor 2" in text else (text, "")
    assert "FDG" in part1 and "FDG" not in part2.split("Čvor 3")[0]


def test_a_report_signed_under_rules_5_keeps_the_exam_level_line(tmp_path):
    d = CaseDB(tmp_path / "nm.db", {})
    store = T.NmStore(d.conn)
    r = _colleague()
    signed = store.finalize(store.save(r, DOC), DOC)
    data = json.loads(d.conn.execute("SELECT data FROM nm_reports WHERE id=?", (signed["id"],)).fetchone()[0])
    assert data["rules"] == T.RULES >= 6 and data["nodules"][0]["values"]["pet"] == ["yes"]
    # as signed before v0.146.0: no tick, rules 5
    data["rules"] = 5
    for f in data["nodules"]:
        f["values"].pop("pet", None)
    d.conn.execute("UPDATE nm_reports SET data=? WHERE id=?", (json.dumps(data), signed["id"]))
    d.conn.commit()
    old = store.get(signed["id"])
    assert old["nodules"][0]["values"]["_rules"] == 5
    ev = T.evaluate(old)
    assert ev[1]["rec_acr"] == ev[2]["rec_acr"] == [(T.FNA, T.PET_LINE)]      # shown as it was signed
    assert not T.pet_unassigned(old) and ("n1.pet", T.PET_MISSING) not in T.missing(old)


def test_an_unsigned_old_draft_asks_for_the_avid_nodule(tmp_path):
    d = CaseDB(tmp_path / "nm.db", {})
    store = T.NmStore(d.conn)
    saved = store.save(_colleague(first_ticked=False), DOC)
    data = json.loads(d.conn.execute("SELECT data FROM nm_reports WHERE id=?", (saved["id"],)).fetchone()[0])
    data["rules"] = 5
    d.conn.execute("UPDATE nm_reports SET data=? WHERE id=?", (json.dumps(data), saved["id"]))
    d.conn.commit()
    draft = store.get(saved["id"])
    assert "_rules" not in draft["nodules"][0]["values"]                        # a draft takes the newest rules
    ev = T.evaluate(draft)
    assert ev[1]["rec_acr"] == ev[2]["rec_acr"] == [NONE_LINE]
    assert ("n1.pet", T.PET_MISSING) in T.missing(draft)


def test_the_window_shows_the_tick_in_each_nodule():
    from PySide6.QtWidgets import QApplication
    from sinoptik.ui import thyroid_window as W
    _app = QApplication.instance() or QApplication([])
    card = W.NoduleCard(T.new_nodule(1))
    try:
        assert "pet" in card.rows
    finally:
        card.deleteLater()
