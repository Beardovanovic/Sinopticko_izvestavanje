"""v0.127.0 – the third reading (ETA, ESMO, ASCO, ATA; tirads-treca-provera.md N1-N5). Bojan, 9 Dec 2026: "Code D12 and
all of what you just suggested", with his fact that earlier cytology and ultrasound are looked up by hand in the old
hospital system. Coordinator's design the same day: pregnancy and breastfeeding ticks, hand-filled earlier Betezda per
nodule, position ticks, TSH „ponoviti određivanje”. Rules version 5; a report signed under rules 1-4 keeps its
calculation."""
import json
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import thyroid as T  # noqa: E402
from sinoptik import thyroid_cytology as C  # noqa: E402
from sinoptik import thyroid_lab as TL  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

DOC = SimpleNamespace(username="nm", can=lambda a: a in (T.PERM_EDIT, T.PERM_SIGN))
PW = "lozinka12345"


def _nod(**values) -> dict:
    v = {"lobe": ["right"], "third": ["lower"], "size_mm": ["18", "12", "10"], "composition": "solid",
         "echogenicity": "isoechoic", "shape": "oval", "margin": "smooth", "foci": ["none"]}
    v.update(values)
    return v


def _report(*nodules, age="34", systems="eu", answers=None, **extra) -> dict:
    r = T.blank("104242", "2026-12-09", "nm", systems)
    r["answers"] = {"age_years": age, "indication": "palpable", "cmp": "none", **(answers or {})}
    r["nodules"] = []
    for i, v in enumerate(nodules, 1):
        f = T.new_nodule(i)
        f["values"] = dict(v)
        r["nodules"].append(f)
    r.update(extra)
    for f in r["nodules"]:
        f["rec"] = T.default_rec(r, f["n"]) or ["Kontrola."]
    return r


PREG = {"pregnancy": ["pregnant"], "trimester": "2"}


def _res(cat, roman):
    return {"category": cat, "roman": roman, "label": "Nalaz"}


def _tsh(value):
    return [dict(TL.row_from({"id": "tsh", "name": "TSH", "unit": "mIU/L", "low": "0,4", "high": "4"}), value=value)]


def test_rules_version_is_5():
    assert T.RULES >= 5 and T.blank()["rules"] == T.RULES          # rules 6: the recheck by test cases (11 Dec 2026)
    assert T._rules5({}) and not T._rules5({"_rules": 4})
    assert T.report_rules5({"status": "draft", "rules": 1}) and not T.report_rules5({"status": "final", "rules": 4})


# ---------------------------------------------------------------- N1: pregnancy and breastfeeding
def test_pregnancy_fields_are_optional_and_print_one_line():
    keys = [f.key for f in T.INDICATION]
    assert keys.index("pregnancy") < keys.index("trimester") < keys.index("clinical")
    assert [o.label for o in T.ALL_FIELDS["pregnancy"].options] == ["Trudnoća", "Dojenje"]
    plain = _report(_nod(), nodes_clear=True)
    assert T.pregnancy_text(plain["answers"]) == "" and "rudnoć" not in T.report_text(plain)
    preg = _report(_nod(), answers=PREG, nodes_clear=True)
    assert T.missing(preg) == T.missing(plain)                                    # never required
    lines = T.report_text(preg).splitlines()
    assert "Trudnoća, II trimestar." in lines
    assert not any(x.startswith("Indikacija:") and "rudno" in x for x in lines)
    assert T.pregnancy_text({"pregnancy": ["pregnant", "breastfeeding"]}) == "Trudnoća; dojenje."
    assert T.pregnancy_text({"pregnancy": ["breastfeeding"], "trimester": "1"}) == "Dojenje."
    assert T.pregnancy_text({"trimester": "3"}) == ""                              # a trimester alone prints nothing


def test_tsh_hint_in_pregnancy_and_breastfeeding():
    normal = T.lab_hints(_report(_nod(), lab=_tsh("0,05")))
    assert normal == ["TSH ispod referentnog opsega: ponoviti određivanje; scintigrafija pre punkcije (ETA 2023; "
                      "ATA 2015)."]                                                  # N5
    preg = T.lab_hints(_report(_nod(), answers=PREG, lab=_tsh("0,05")))
    assert len(preg) == 1 and "kontraindikovana u trudnoći" in preg[0] and "trimestar" in preg[0]
    assert "pre punkcije" not in preg[0] and "ponoviti određivanje" in preg[0]
    bf = T.lab_hints(_report(_nod(), answers={"pregnancy": ["breastfeeding"]}, lab=_tsh("0,05")))
    assert bf[0].startswith(normal[0]) and "36 sati" in bf[0] and "3–4 dana" in bf[0]
    assert T.lab_hints(_report(_nod(), answers=PREG, lab=_tsh("2"))) == []


def test_fna_lines_in_pregnancy_name_the_timing():
    v = _nod(echogenicity="mild_hypo", size_mm=["20", "12", "10"])
    r = _report(v, answers=PREG, systems="both", nodes_clear=True)
    ev = T.evaluate(r)[1]
    fna = [t for k, t in ev["rec_eu"] + ev["rec_acr"] if k == T.FNA]
    assert fna and all(t.endswith(T.PREG_FNA) for t in fna)
    assert T.PREG_FNA in T.report_text(r)
    assert ev["eu"] == T.evaluate(_report(v))[1]["eu"]                             # the category is the same
    follow = T.evaluate(_report(_nod(size_mm=["12", "8", "8"]), answers=PREG))[1]["rec_eu"]
    assert not any(T.PREG_FNA in t for _k, t in follow)
    old = dict(r, status="final", rules=4)
    assert not any(T.PREG_FNA in t for _k, t in T.evaluate(old)[1]["rec_eu"])
    child = _report(v, age="16", answers=PREG)
    assert T.evaluate(child)[1]["rec_eu"] == []


def test_betezda_lines_in_pregnancy():
    r = _report(_nod(echogenicity="marked_hypo", size_mm=["9", "7", "8"]), answers=PREG)
    f = dict(r["nodules"][0], final_eu=5)
    iv = C.management_notes(r, f, [_res("iv", "IV")])
    assert not any("molekularno" in x for x in iv) and iv[-1] == C.PREG_MOLECULAR
    assert iv[0].startswith("Betezda IV: bez obzira na kategoriju EU-TIRADS ponuditi operaciju (ETA 2023).")
    vi = C.management_note(r, f, _res("vi", "VI"))
    assert vi.endswith(C.PREG_SURGERY)
    for cat, roman in (("i", "I"), ("iii", "III")):
        two = C.management_notes(r, f, [_res(cat, roman)] * 2)
        assert not any("molekularno" in x for x in two) and two[-1] == C.PREG_MOLECULAR
    eu3 = dict(f, final_eu=3)
    assert C.management_notes(r, eu3, [_res("iii", "III")] * 2)[0] == (
        "Ponovo Betezda III (EU-TIRADS 3): ponovna procena čvora u roku od godinu dana ili ponuditi operaciju "
        "(ETA 2023).")
    plain = _report(_nod())
    assert "molekularno" in C.management_note(plain, dict(f), _res("iv", "IV"))
    assert C.PREG_MOLECULAR not in C.management_notes(plain, dict(f), [_res("iv", "IV")])
    assert C.management_notes(r, f, [_res("ii", "II")])[-1] != C.PREG_MOLECULAR   # nothing dropped: no note


# ---------------------------------------------------------------- N3: earlier cytology entered by hand
def test_earlier_betezda_field_and_copy_to_next_exam():
    fld = T.NODULE_BY_KEY["prior_bethesda"]
    assert [o.id for o in fld.options] == ["none", "i", "ii", "iii", "iv", "v", "vi"]
    prev = _report(_nod(prior_bethesda="iv"))
    assert T.nodules_from(prev)[0]["values"]["prior_bethesda"] == "iv"
    assert "itologija, Betezda: IV (folikularna neoplazma)." in T.report_text(prev)


@pytest.mark.parametrize("prior", ["iv", "v", "vi"])
def test_known_betezda_iv_to_vi_that_grew_3_mm_gets_surgery(prior):
    v = _nod(echogenicity="marked_hypo", size_mm=["9", "7", "8"], prev_size_mm=["6", "7", "8"],
             prior_bethesda=prior)
    ev = T.evaluate(_report(v, systems="both", nodes_clear=True))[1]
    line = T.surgery_line(v)
    assert f"Betezda {prior.upper()} i rast čvora za 3 mm" in line and "(ATA 2025; ESMO 2019)" in line
    assert ev["rec_eu"] == [(T.SURGERY, line)]
    assert (T.SURGERY, line) in ev["rec_acr"] and not any(k in (T.FNA, T.FOLLOW) for k, _t in ev["rec_acr"])
    assert T.default_rec(_report(v), 1) == ["EU-TIRADS: " + line]
    small = T.evaluate(_report(dict(v, prev_size_mm=["7", "7", "8"])))[1]["rec_eu"]       # 2 mm: no growth line …
    assert not any(t == line for _k, t in small)
    assert not any(t == T.GROWTH_FNA for _k, t in small)                                  # … and no D2 line
    # rules 6 (T3): the earlier Betezda result itself decides the line (ETA 2023 Table 1)
    assert [t for _k, t in small] == [T.PRIOR + C.management_note(_report(v), _report(v)["nodules"][0],
                                                                  {"category": prior, "roman": prior.upper()})]
    assert not any(k == T.SURGERY for k, _t in T.evaluate(_report(dict(v, prev_size_mm=["7", "7", "8"],
                                                                        _rules=5)))[1]["rec_eu"])
    old = T.evaluate(_report(dict(v, _rules=4)))[1]["rec_eu"]
    assert not any(k == T.SURGERY for k, _t in old)


@pytest.mark.parametrize("prior", ["none", "i", "ii", "iii", None])
def test_growth_line_stays_without_a_known_neoplasm(prior):
    v = _nod(echogenicity="marked_hypo", size_mm=["9", "7", "8"], prev_size_mm=["6", "5", "6"])
    if prior:
        v["prior_bethesda"] = prior
    if prior in ("i", "ii", "iii"):
        # rules 6 (T3): a nodule punctured before gets the line of its Betezda result („ponoviti punkciju”), not the
        # line for a nodule "koji do sada nije punktiran"; under rules 5 as signed
        assert T.evaluate(_report(dict(v, _rules=5)))[1]["rec_eu"] == [(T.FNA, T.GROWTH_FNA)]
        recs = T.evaluate(_report(v))[1]["rec_eu"]
        assert len(recs) == 1 and recs[0][0] == T.FNA and recs[0][1].startswith(T.PRIOR)
        return
    assert T.evaluate(_report(v))[1]["rec_eu"] == [(T.FNA, T.GROWTH_FNA)]


def test_growth3_any_diameter():
    assert T.growth3(["6", "7", "8"], ["9", "7", "8"]) and T.growth3(["6", "7", "8"], ["6", "7", "11"])
    assert not T.growth3(["6", "7", "8"], ["8", "9", "10"]) and not T.growth3(None, ["9", "7", "8"])


# ---------------------------------------------------------------- N2: position and foci
@pytest.mark.parametrize("ticks, why", [
    (["trachea_nerve"], "čvor je uz traheju ili povratni nerv"),
    (["multifocal"], "postoji više žarišta"),
    (["trachea_nerve", "multifocal"], "čvor je uz traheju ili povratni nerv i postoji više žarišta"),
])
def test_no_surveillance_after_betezda_v_vi_next_to_the_trachea_or_multifocal(ticks, why):
    r = _report(_nod(echogenicity="marked_hypo", size_mm=["9", "7", "8"], surv_limits=ticks))
    f = dict(r["nodules"][0], final_eu=5)
    text = C.management_note(r, f, _res("v", "V"))
    assert "aktivno praćenje ili minimalno" not in text
    assert text.endswith(f"Aktivno praćenje se ne nudi: {why} (ATA 2025; ESMO 2019).")
    plain = _report(_nod(echogenicity="marked_hypo", size_mm=["9", "7", "8"]))
    assert "aktivno praćenje ili minimalno" in C.management_note(plain, dict(plain["nodules"][0], final_eu=5),
                                                                  _res("v", "V"))


def test_a_report_signed_under_rules_4_keeps_its_lines(tmp_path):
    d = CaseDB(tmp_path / "nm.db", {})
    store = T.NmStore(d.conn)
    v = _nod(echogenicity="marked_hypo", size_mm=["9", "7", "8"], prev_size_mm=["6", "7", "8"], prior_bethesda="v")
    r = _report(v, nodes_clear=True)
    signed = store.finalize(store.save(r, DOC), DOC)
    data = json.loads(d.conn.execute("SELECT data FROM nm_reports WHERE id=?", (signed["id"],)).fetchone()[0])
    assert data["rules"] == T.RULES and data["answers"]["indication"] == "palpable"
    assert data["nodules"][0]["values"]["prior_bethesda"] == "v"                   # in the report JSON, no new column
    data["rules"] = 4
    d.conn.execute("UPDATE nm_reports SET data=? WHERE id=?", (json.dumps(data), signed["id"]))
    d.conn.commit()
    old = store.get(signed["id"])
    assert old["nodules"][0]["values"]["_rules"] == 4
    assert not any(k == T.SURGERY for k, _t in T.evaluate(old)[1]["rec_eu"])
    assert T.evaluate(r)[1]["rec_eu"][0][0] == T.SURGERY


def test_no_new_line_carries_a_percentage():
    for line in (T.PREG_FNA, C.PREG_SURGERY, C.PREG_MOLECULAR, T.surgery_line({"prior_bethesda": "vi"})):
        assert "%" not in line and "MKB" not in line


# ---------------------------------------------------------------- the window: trimester only with „Trudnoća”
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_window_shows_the_trimester_only_in_pregnancy(tmp_path, qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui.thyroid_window import ThyroidWindow
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    db = CaseDB(tmp_path / "nm.db", {})
    user = db.users.create("nm", "Nina Nuklearna", "nuclear", PW, title="dr", must_change=False)
    w = ThyroidWindow(db, user, standalone=False)
    try:
        f = w.form
        assert "pregnancy" in f.rows and "trimester" in f.rows
        w._changed()
        assert f.rows["trimester"].isHidden() and not f.rows["pregnancy"].isHidden()
        f.rows["pregnancy"].set_value(["pregnant"])
        w._changed()
        assert not f.rows["trimester"].isHidden()
        f.rows["pregnancy"].set_value(["breastfeeding"])
        w._changed()
        assert f.rows["trimester"].isHidden()
    finally:
        w.dirty = False
        w.close()
        w.deleteLater()
        db.conn.close()
