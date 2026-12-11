"""„Stope pozitivnosti” (positivity.py, ui/positivity.py) and HER2-ultralow (Bojan 4 Dec 2026): results of signed
cases only, from protocol answers and from the IHC rows, one per case and marker (the protocol wins), ER and PR
apart, Ki-67 in 5 % bands, MMR each and together, the HER2 categories, MYC + BCL2, the Administrator's settings and
the expected range, the trend, the Excel export, the window; HER2-ultralow in the breast protocols and as an optional
HER2 score on the HER2 row of a breast case."""
import os
from datetime import date
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import auth, calculators, workplace  # noqa: E402
from sinoptik import ihc as IHC  # noqa: E402
from sinoptik import positivity as P  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _month():
    """The current month as a period, read when a test runs (never at import: a run across midnight UTC at a month's
    end would count in one month and look in the other)."""
    today = date.today()
    return P.period_of("month", today.year, today.month)


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "p.db", protocols)
    mk = lambda n, role: db.users.create(n, n.title(), role, "lozinka-1234", title="dr", must_change=False)
    return db, {"admin": mk("admin", "admin"), "pat": mk("pat", "pathologist")}


def _case(db, protocols, pid, answers, status="final", number=None, user=None, rows=None):
    _case.n = getattr(_case, "n", 0) + 1
    if rows is not None:
        answers = {**answers, "_ihc": IHC.value(rows)}
    meta = {"case_number": number or f"{_case.n}/26", "patient_id": f"P-{_case.n}", "pathologist": ""}
    return db.save(None, meta, protocols[pid], answers, "tekst", status, user=user)


def _row(antibody, result, percent=None, intensity="", score=None):
    r = {"block": "A1", "antibody": antibody, "clone": "", "result": result, "percent": percent,
         "intensity": intensity, "note": ""}
    if score:
        r["her2_score"] = score
    return r


def _breast(**a):
    done = [k for k in ("er", "pr", "her2_ihc", "her2_ish", "ki67") if k in a or f"{k}:exact" in a]
    return {"biomarkers_done": done, **a}


def _res(db):
    return P.results(db.conn)


# ---------------------------------------------------------------- HER2-ultralow in the protocols
def test_her2_ultralow_option_in_breast_protocols_ids_unchanged(protocols):
    it = protocols["breast_invasive_res"].item("her2_ihc")
    assert it.option("0plus").label == "Negativan (skor 0, ultranizak – HER2-ultralow)"
    assert it.option("0").label == "Negativan (skor 0 – bez bojenja)"
    bmk = protocols["breast_bmk"].item("her2_by_immunohistochemistry_status")
    assert "HER2-ultralow" in bmk.option("negative_membrane_staining_tha").label
    assert "HER2-ultralow" in bmk.option("negative_other_2").label
    assert "bez bojenja" in bmk.option("negative_no_membrane_staining").label


def test_old_saved_value_reads_as_ultralow(env, protocols):
    db, u = env
    cid = _case(db, protocols, "breast_invasive_res", _breast(her2_ihc="0plus"), user=u["pat"])
    p = protocols["breast_invasive_res"]
    assert "HER2-ultralow" in p.render_text(db.get(cid)["answers"] if isinstance(db.get(cid)["answers"], dict)
                                            else __import__("json").loads(db.get(cid)["answers"]), {})
    assert _res(db)["her2_breast"][cid].cat == "ultralow"


def test_summary_line_names_ultralow():
    src = (ROOT / "sinoptik" / "calculators.py").read_text(encoding="utf-8")
    assert '"0plus": "HER2-ultralow"' in src and "HER2 0+" not in src
    assert calculators is not None


# ---------------------------------------------------------------- the HER2 score on the IHC row
def test_her2_score_kept_only_on_a_her2_row():
    assert IHC.clean_row(_row("HER2 (4B5)", "negativan", score="ultralow"))["her2_score"] == "ultralow"
    assert "her2_score" not in IHC.clean_row(_row("ER", "negativan", score="ultralow"))
    assert "her2_score" not in IHC.clean_row(_row("HER2", "negativan", score="bogus"))
    for name in ("HER2", "her-2/neu", "c-erbB-2", "HER2 4B5", "HercepTest"):
        assert IHC.is_her2(name), name
    for name in ("ER", "Her", "CK20", "PHER2X"):
        assert not IHC.is_her2(name), name


def test_her2_score_is_optional_and_printed():
    row = _row("HER2", "negativan", score="ultralow")
    assert IHC.complete(IHC.clean_row(row))
    assert IHC.complete(IHC.clean_row(_row("HER2", "negativan")))           # never required
    line = IHC.report_line([row, _row("CK20", "negativan")])
    assert "HER2 negativan (skor 0, ultranizak – HER2-ultralow)" in line and "CK20 negativan" in line
    assert IHC.export_rows([IHC.clean_row(row)])[0]["her2_score"] == "ultralow"


def test_her2_score_follows_the_order_rows():
    order = {"id": 7, "kind": "antibodies", "status": "done", "block": "A1",
             "antibodies": [{"n": 1, "name": "HER2"}]}
    value = IHC.value([{**IHC.order_lines(order)[0], "result": "pozitivan", "intensity": "jak", "her2_score": "3+"}])
    rows = IHC.rows_for(value, [order])
    assert rows[0]["her2_score"] == "3+"


def test_breast_check():
    class Pr:
        def __init__(self, i, c):
            self.id, self.category = i, c
    assert IHC.is_breast(Pr("breast_invasive_res", "Dojka")) and IHC.is_breast(Pr("breast_bmk", "Dojka"))
    assert not IHC.is_breast(Pr("stomach", "Gastrointestinalni trakt")) and not IHC.is_breast(None)


# ---------------------------------------------------------------- reading the results
def test_no_schema_bump_and_trigger(env):
    db, _ = env
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master")}
    assert "positivity_settings" in names and "live_positivity_settings_insert" in names


def test_only_signed_cases_count(env, protocols):
    db, u = env
    signed = _case(db, protocols, "breast_invasive_res", _breast(er="positive", pr="negative"), user=u["pat"])
    draft = _case(db, protocols, "breast_invasive_res", _breast(er="negative"), status="draft", user=u["pat"])
    res = _res(db)
    assert signed in res["er_breast"] and draft not in res["er_breast"]
    assert res["er_breast"][signed].cat == "pos" and res["pr_breast"][signed].cat == "neg"


def test_er_and_pr_separate_with_low_positive(env, protocols):
    db, u = env
    for er in ("positive", "low", "negative", "negative"):
        _case(db, protocols, "breast_invasive_res", _breast(er=er, pr="positive"), user=u["pat"])
    res = _res(db)
    s = P.stat(P.BY_KEY["er_breast"], res["er_breast"], _month(), None, protocols)
    assert (s.n, s.evaluable, s.positive, s.rate) == (4, 4, 2, 50.0)
    assert {c: k for c, _l, k, _p in s.cats} == {"pos": 1, "low": 1, "neg": 2, P.ND: 0}
    s = P.stat(P.BY_KEY["pr_breast"], res["pr_breast"], _month(), None, protocols)
    assert (s.n, s.rate) == (4, 100.0)


def test_ki67_in_5_percent_bands_and_median(env, protocols):
    db, u = env
    for v in (3, 14, 17, 40):
        _case(db, protocols, "breast_invasive_res", _breast(ki67="exact", **{"ki67:exact": v}), user=u["pat"])
    s = P.stat(P.BY_KEY["ki67_breast"], _res(db)["ki67_breast"], _month(), None, protocols)
    counts = {c: k for c, _l, k, _p in s.cats if k}
    assert counts == {"0-4": 1, "10-14": 1, "15-19": 1, "40-44": 1}
    assert s.median == 15.5 and P.headline_text(s) == "medijana 15,5 %"
    assert len(P.BANDS5) == 20 and P.BANDS5[-1][0] == "95-100"


def test_her2_categories_low_ultralow_positive(env, protocols):
    db, u = env
    cases = {
        "3+": _breast(her2_ihc="3plus"), "low1": _breast(her2_ihc="1plus"),
        "low2": _breast(her2_ihc="2plus", her2_ish="negative"), "pos2": _breast(her2_ihc="2plus", her2_ish="positive"),
        "noish": _breast(her2_ihc="2plus"), "ul": _breast(her2_ihc="0plus"), "null": _breast(her2_ihc="0")}
    ids = {k: _case(db, protocols, "breast_invasive_res", a, user=u["pat"]) for k, a in cases.items()}
    res = _res(db)
    st = res["her2_status_breast"]
    assert st[ids["3+"]].cat == st[ids["pos2"]].cat == "positive"
    assert st[ids["low1"]].cat == st[ids["low2"]].cat == "low"
    assert st[ids["noish"]].cat == "2plus_noish" and st[ids["ul"]].cat == "ultralow" and st[ids["null"]].cat == "null"
    s = P.stat(P.BY_KEY["her2_breast"], res["her2_breast"], _month(), None, protocols)
    assert {c: k for c, _l, k, _p in s.cats}["ultralow"] == 1 and s.positive == 1


def test_mmr_each_and_together(env, protocols):
    db, u = env
    a = {"mmr_done": "done", "mlh1": "loss", "pms2": "loss", "msh2": "intact", "msh6": "intact"}
    lost = _case(db, protocols, "colorectal_res", a, user=u["pat"])
    kept = _case(db, protocols, "colorectal_res", {**a, "mlh1": "intact", "pms2": "intact"}, user=u["pat"])
    part = _case(db, protocols, "colorectal_res", {"mmr_done": "done", "mlh1": "intact"}, user=u["pat"])
    res = _res(db)
    assert res["mlh1"][lost].cat == "loss" and res["msh2"][lost].cat == "intact"
    assert res["mmr_any"][lost].cat == "dmmr" and res["mmr_any"][kept].cat == "pmmr"
    assert res["mmr_any"][part].cat == "incomplete"
    s = P.stat(P.BY_KEY["mlh1"], res["mlh1"], _month(), None, protocols)
    assert (s.n, s.positive) == (3, 1)


def test_biomarker_addendum_counts_with_its_date(env, protocols):
    db, u = env
    cid = _case(db, protocols, "lung", {}, user=u["pat"])
    db.add_addendum(cid, "ALK pozitivan", u["pat"], "Pat", kind="biomarker", protocol_id="lung_bmk",
                    answers={"alk_immunohistochemistry": "positive", "pd_l1_22c3_ihc_interpretation": "negative"})
    res = _res(db)
    assert res["alk"][cid].cat == "pos" and res["alk"][cid].source == "p"
    assert res["pdl1_tps"][cid].cat == "neg_nonum"
    assert res["alk"][cid].day == date.today().isoformat()


def test_ihc_rows_feed_markers_without_a_protocol_field(env, protocols):
    db, u = env
    rows = [_row("CD20", "pozitivan", intensity="jak"), _row("Ki-67", "pozitivan", 85, "jak"),
            _row("MYC", "pozitivan", 50, "jak"), _row("BCL-2", "pozitivan", 70, "umeren"),
            _row("Claudin 18.2", "pozitivan", 80, "umeren"), _row("SSTR2", "negativan")]
    cid = _case(db, protocols, "heme_lymphoid_bx_res", {}, user=u["pat"], rows=rows)
    res = _res(db)
    assert res["cd20"][cid].cat == "pos" and res["cd20"][cid].source == "i"
    assert res["ki67_lymphoma"][cid].cat == "85-89"
    assert res["double_expressor"][cid].cat == "de"
    assert res["claudin"][cid].cat == "pos" and res["sstr2"][cid].cat == "neg"
    assert cid not in res["ki67_breast"]                                    # breast only
    other = _case(db, protocols, "heme_lymphoid_bx_res", {}, user=u["pat"],
                  rows=[_row("MYC", "pozitivan", 30, "jak"), _row("BCL2", "pozitivan", 90, "jak")])
    assert _res(db)["double_expressor"][other].cat == "not_de"


def test_protocol_answer_wins_over_ihc_row(env, protocols):
    db, u = env
    cid = _case(db, protocols, "breast_invasive_res", _breast(er="negative"), user=u["pat"],
                rows=[_row("ER", "pozitivan", 90, "jak")])
    f = _res(db)["er_breast"][cid]
    assert f.cat == "neg" and f.source == "p"
    only_row = _case(db, protocols, "breast_invasive_res", _breast(), user=u["pat"],
                     rows=[_row("ER", "pozitivan", 5, "slab"), _row("Ki-67", "pozitivan", 22, "jak")])
    res = _res(db)
    assert res["er_breast"][only_row].cat == "low" and res["ki67_breast"][only_row].cat == "20-24"


def test_her2_score_from_row_only_when_no_protocol_item(env, protocols):
    db, u = env
    rows = [_row("HER2", "negativan", score="ultralow")]
    from_row = _case(db, protocols, "breast_invasive_bx", {}, user=u["pat"], rows=rows)
    both = _case(db, protocols, "breast_invasive_res", _breast(her2_ihc="1plus"), user=u["pat"], rows=rows)
    res = _res(db)
    assert res["her2_breast"][from_row].cat == "ultralow" and res["her2_breast"][from_row].source == "i"
    assert res["her2_breast"][both].cat == "1+"
    gastric = _case(db, protocols, "stomach", {}, user=u["pat"], rows=[_row("HER2", "pozitivan", 50, "jak")])
    res = _res(db)
    assert gastric not in res["her2_breast"] and gastric not in res["her2_gastric"]
    assert res["her2_other"].get(gastric) is None or res["her2_other"][gastric].cat == "pos"


def test_loss_markers_from_rows_and_p53_never_from_rows(env, protocols):
    db, u = env
    cid = _case(db, protocols, "uterus", {}, user=u["pat"],
                rows=[_row("MLH1", "negativan"), _row("PMS2", "pozitivan", None, "jak"), _row("p53", "pozitivan", 90, "jak")])
    res = _res(db)
    assert res["mlh1"][cid].cat == "loss" and res["pms2"][cid].cat == "intact"
    assert cid not in res["p53_gyn"]
    assert "samo iz protokola" in P.BY_KEY["p53_gyn"].note.lower()


def test_admin_names_match_more_antibodies(env, protocols):
    db, u = env
    cid = _case(db, protocols, "heme_lymphoid_bx_res", {}, user=u["pat"], rows=[_row("L26 klon X", "pozitivan", None, "jak")])
    assert cid in _res(db)["cd20"]                                          # L26 is a built-in CD20 name
    other = _case(db, protocols, "heme_lymphoid_bx_res", {}, user=u["pat"], rows=[_row("Pan-B marker", "pozitivan", None, "jak")])
    assert other not in _res(db)["cd20"]
    P.save_settings(db.conn, {"cd20": {"enabled": True, "aliases": "Pan-B marker"}}, u["admin"])
    assert other in _res(db)["cd20"]


def test_site_filter_and_period(env, protocols):
    db, u = env
    _case(db, protocols, "colorectal_res", {"mmr_done": "done", "mlh1": "loss"}, user=u["pat"])
    _case(db, protocols, "uterus", {}, user=u["pat"], rows=[_row("MLH1", "pozitivan", None, "jak")])
    res = _res(db)
    m = P.BY_KEY["mlh1"]
    assert P.stat(m, res["mlh1"], _month(), None, protocols).n == 2
    assert P.stat(m, res["mlh1"], _month(), "p:colorectal_res", protocols).positive == 1
    assert P.stat(m, res["mlh1"], _month(), "cat:Ginekologija", protocols).n == 1
    old = P.period_of("year", date.today().year - 3)
    assert P.stat(m, res["mlh1"], old, None, protocols).n == 0
    keys = [k for k, _l in P.sites_with_results(res, protocols)]
    assert "p:colorectal_res" in keys and "cat:Ginekologija" in keys


def test_settings_admin_only_range_and_flag(env, protocols):
    db, u = env
    with pytest.raises(P.SettingsError):
        P.save_settings(db.conn, {"er_breast": {"enabled": True, "low": "60"}}, u["pat"])
    with pytest.raises(P.SettingsError):
        P.save_settings(db.conn, {"er_breast": {"enabled": True, "low": "90", "high": "70"}}, u["admin"])
    P.save_settings(db.conn, {"er_breast": {"enabled": True, "low": "70", "high": "90"},
                              "cd20": {"enabled": False}}, u["admin"])
    conf = P.settings(db.conn)
    assert conf["er_breast"]["low"] == 70 and not conf["cd20"]["enabled"] and conf["alk"]["enabled"]
    assert "cd20" not in [m.key for m in P.enabled_markers(conf)]
    for er in ("positive", "negative"):
        _case(db, protocols, "breast_invasive_res", _breast(er=er), user=u["pat"])
    s = P.stat(P.BY_KEY["er_breast"], _res(db)["er_breast"], _month(), None, protocols, conf)
    assert s.rate == 50.0 and s.flag == "low" and P.range_text(s) == "70–90 %"


def test_defaults_all_on_no_range(env):
    db, _ = env
    conf = P.settings(db.conn)
    assert all(c["enabled"] and c["low"] is None and c["high"] is None for c in conf.values())
    assert len(conf) == len(P.SHOWN) >= 30


def test_every_marker_bojan_named_is_there():
    labels = " ".join(m.label for m in P.SHOWN)
    for name in ("ER (dojka)", "PR (dojka)", "Ki-67 (dojka)", "MLH1", "PMS2", "MSH2", "MSH6", "MMR zajedno", "HER2 (dojka)",
                 "HER2 (želudac", "HER2 (ostala", "PD-L1 TPS", "PD-L1 CPS", "ALK", "ROS1", "pan-TRK", "BRAF V600E",
                 "Claudin 18.2", "FRα", "c-MET", "CD20", "CD30", "SSTR2", "ER (endometrijum)", "PR (endometrijum)",
                 "Ki-67 (NET)", "Ki-67 (limfomi)", "p53", "p16", "MYC + BCL2", "IDH1 R132H", "ATRX", "H3 K27M",
                 "BAP1", "SDHB", "INI1"):
        assert name in labels, name


def test_trend_periods():
    p = P.period_of("month", 2026, 2)
    labels = [P.short_label("month", x) for x in P.previous("month", p, 3)]
    assert labels == ["12/25", "01/26", "02/26"]
    assert [x.label for x in P.previous("quarter", P.period_of("quarter", 2026, 1), 2)] == ["4. kvartal 2025.",
                                                                                            "1. kvartal 2026."]
    c = P.custom_period(date(2026, 3, 10), date(2026, 3, 1))
    assert c.start < c.end and len(P.previous("custom", c, 2)) == 2


def test_numbers_and_bands():
    assert P.tps_band(0.5) == "<1" and P.tps_band(1) == "1-49" and P.tps_band(50) == ">=50"
    assert P.cps_band(9) == "1-9" and P.cps_band(10) == ">=10"
    assert P.net_grade(2.9) == "G1" and P.net_grade(20) == "G2" and P.net_grade(21) == "G3"
    assert P.number_in("TPS 45 %") == 45 and P.number_in("< 1") == 0.5 and P.number_in("nema") is None


def test_net_ki67_grade_from_option(env, protocols):
    db, u = env
    a = _case(db, protocols, "stomach_net", {"ki_67_labeling_index": "3_to_20"}, user=u["pat"])
    b = _case(db, protocols, "stomach_net", {"ki_67_labeling_index": "specify_ki_67_percentage",
                                             "ki_67_labeling_index:specify_ki_67_percentage": "25"}, user=u["pat"])
    res = _res(db)
    assert res["ki67_net_grade"][a].cat == "G2" and res["ki67_net_grade"][b].cat == "G3"
    assert a not in res["ki67_net"] and res["ki67_net"][b].cat == "25-29"


def test_excel_export(env, protocols, tmp_path):
    from openpyxl import load_workbook
    db, u = env
    _case(db, protocols, "breast_invasive_res", _breast(er="positive", her2_ihc="0plus"), user=u["pat"])
    path = tmp_path / "s.xlsx"
    P.export_xlsx(path, db.conn, protocols, "month", _month(), None)
    wb = load_workbook(path)
    assert wb.sheetnames == ["Pregled", "Kategorije", "Trend"]
    rows = list(wb["Pregled"].iter_rows(values_only=True))
    er = next(r for r in rows if r and r[0] == "ER (dojka)")
    assert er[2] == 1 and er[5] == 100.0
    cats = list(wb["Kategorije"].iter_rows(values_only=True))
    assert ("HER2 (dojka)", "0 ultranizak (HER2-ultralow)", 1, 100.0) in cats
    assert len(next(wb["Trend"].iter_rows(values_only=True))) == 13
    assert not any("Pat" in str(c) for r in rows for c in r if c)            # no names of people


def test_permission_and_workplace():
    assert auth.PERMISSIONS["positivity"] == {"admin", "pathologist"}
    assert auth.UI_OPTIONS["positivity"] == ("positivity",)
    assert "positivity" in workplace.ROLE_OPTIONS[workplace.PATHOLOGIST]


# ---------------------------------------------------------------- the window
@pytest.fixture()
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_window_shows_rates_and_trend(qapp, env, protocols):
    from sinoptik.ui.positivity import PositivityDialog
    db, u = env
    for er in ("positive", "positive", "negative"):
        _case(db, protocols, "breast_invasive_res", _breast(er=er), user=u["pat"])
    d = PositivityDialog(db, u["pat"], protocols)
    try:
        assert not d.settings_btn.isVisibleTo(d)                          # the pathologist: no settings
        labels = [d.table.item(r, 0).text() for r in range(d.table.rowCount())]
        r = labels.index("ER (dojka)")
        assert d.table.item(r, 1).text() == "3" and d.table.item(r, 3).text() == "66,7 %"
        d.table.selectRow(r)
        assert "ER (dojka)" in d.m_title.text() and d.cats.rowCount() == 4
        assert len(d.bars.points) == 12 and d.bars.points[-1][1] == 66.7
        d.kind.setCurrentIndex(2)                                          # Godina
        assert d.period().label == f"{date.today().year}."
        d.bars.resize(600, 200)
        d.bars.repaint()
    finally:
        d.close()
        d.deleteLater()


def test_window_settings_for_admin(qapp, env, protocols):
    from sinoptik.ui.positivity import PositivityDialog, SettingsDialog
    db, u = env
    d = PositivityDialog(db, u["admin"], protocols)
    s = SettingsDialog(db, u["admin"], d)
    try:
        assert d.settings_btn.isVisibleTo(d)
        m, box, low, high, names = next(x for x in s.rows if x[0].key == "alk")
        box.setChecked(False)
        s._save()
        assert not P.settings(db.conn)["alk"]["enabled"]
        d.reload()
        assert "ALK" not in [d.table.item(r, 0).text() for r in range(d.table.rowCount())]
        p53 = next(x for x in s.rows if x[0].key == "p53_gyn")
        assert not p53[4].isEnabled()                                      # protocol only: no antibody names
    finally:
        s.close()
        d.close()
        d.deleteLater()


def test_ihc_row_widget_her2_score_on_breast_only(qapp):
    from sinoptik.ui.lab_results import IhcRow
    w = IhcRow(_row("HER2", ""))
    w.set_state(IHC.DONE, "", True)
    assert not w.her2.isVisibleTo(w)
    w.set_breast(True)
    assert w.her2.isVisibleTo(w)
    w.result.setCurrentIndex(w.result.findData("negativan"))
    w.her2.setCurrentIndex(w.her2.findData("ultralow"))
    assert w.value()["her2_score"] == "ultralow"
    er = IhcRow(_row("ER", ""))
    er.set_breast(True)
    assert not er.her2.isVisibleTo(er) and "her2_score" not in er.value()
    for x in (w, er):
        x.deleteLater()


def test_button_in_the_laboratorija_window(qapp, env, protocols, tmp_path, monkeypatch):
    """Laboratorija (one click for a pathologist, as before) → „Stope pozitivnosti…”; a resident does not see it."""
    from PySide6.QtCore import QSettings
    from sinoptik.ui import positivity as PU
    from sinoptik.ui.lab_orders import LabOverviewDialog
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    db, u = env
    rez = db.users.create("rez", "Rez", "resident", "lozinka-1234", title="dr", must_change=False)
    opened = []
    monkeypatch.setattr(PU.PositivityDialog, "exec", lambda self: opened.append(self.user.username) or 0)
    for user, shown in ((u["pat"], True), (u["admin"], True), (rez, False)):
        w = MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"{user.username}.ini"), QSettings.IniFormat)
        d = LabOverviewDialog(w)
        try:
            assert d.b_positivity.isVisibleTo(d) is shown, user.username
            if shown:
                d.b_positivity.click()
        finally:
            d._timer.stop()
            d.close()
            w.dirty = False
            w.close()
            for f in w.findChildren(_ActivityFilter):
                qapp.removeEventFilter(f)
    assert opened == ["pat", "admin"]
