"""RFZO 4c: the „Pregled” code of every PH number (sinoptik/rfzo_pregled.py, ui/rfzo_pregled.py).

Covers: the search over all codes (any word or part of a word, case and diacritics ignored), the suggestions from the
template, the procedure and the text on the container (and from earlier picks), the shipped data file (every
histology Pregled code has an organ), the new RFZO workplace „Patohistološki pregled” and its ticks, several codes on
one number, a whole-range line entered once under the first number with the range shown, the lines in the sheet and
the paste queue, a change after „uneto u BIRPIS” as a correction, the list „bez šifre pregleda”, who may set a code,
the Administrator's changes over the shipped list, the strip of a case, the pick dialog and the sheet."""
import os
from datetime import date

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import rfzo as R  # noqa: E402
from sinoptik import rfzo_pregled as P  # noqa: E402
from sinoptik import rfzo_unos as U  # noqa: E402
from sinoptik.auth import AuthError  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402


@pytest.fixture
def today():
    """Today's date when the test runs (not when the file is imported: a run that crosses midnight UTC saved the rows
    under the new day and looked them up under the old one – v0.136.0 main build, 11 Dec 2026)."""
    return date.today().isoformat()


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("rfzo_pregled") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    try:
        db.conn.close()
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _case(db, u, number, protocol_id, answers=None, patient="0099"):
    protocol = db.protocols[protocol_id]
    cid = db.save(None, {"case_number": number, "patient_id": patient, "assigned_to": "pat", "pathologist": "dr P"},
                  protocol, answers or {}, "tekst", "draft", user=u["pat"])
    return cid, P.context(protocol, answers or {})


class Nobody:
    username, display = "nm", "NM"

    def can(self, action):
        return False


# ---------------------------------------------------------------- search and suggestions
def test_search_ignores_case_and_diacritics():
    assert P.fold("Štitnjača Đ") == "stitnjaca dj"
    assert P.matches("stit cel", "L027524", "Pregled cele štitnjače")
    assert P.matches("l0275", "L027524", "Pregled cele štitnjače")
    assert not P.matches("stit deo", "L027524", "Pregled cele štitnjače")
    assert P.matches("", "L1", "x")


def test_shipped_data_covers_every_pregled_code(lab):
    db, _u = lab
    d = P.shipped()
    histo = [r[0] for r in db.conn.execute("SELECT code FROM rfzo_codes WHERE grp LIKE ?", (P.HISTO_GROUP + "%",))]
    assert len(histo) == 282 and set(histo) == set(d["sifre"])
    organs = {o["organ"] for o in d["organi"]}
    assert all(v["organ"] and set(v["organ"]) <= organs for v in d["sifre"].values())
    cyto = {r[0] for r in db.conn.execute("SELECT code FROM rfzo_codes WHERE grp='citološke analize'")}
    assert {e["sifra"] for e in d["citologija"]} >= cyto
    templates = set(db.protocols)
    assert all(set(o["sabloni"]) <= templates for o in d["organi"])     # no template id that does not exist


@pytest.mark.parametrize("protocol_id,answers,expected", [
    ("hn_larynx", {"procedure": "total_laryngectomy"}, {"L026807", "L026815"}),
    ("nt_skin", {"procedure": "punch"}, {"L027938"}),
    ("breast_invasive_bx", {"gross_label": "core biopsija leve dojke"}, {"L027391"}),
    ("colorectal_bx", {"gross_label": "polip sigmoidnog kolona"}, {"L027631", "L027607"}),
    ("cy_thyroid", {"gross_label": "FNA desni lobus"}, {"L029488"}),
    ("nt_gallbladder", {}, {"L027854"}),
    ("nt_endometrium", {"gross_label": "kiretman endometrijuma"}, {"L028746"}),
])
def test_suggestions_from_template_procedure_and_label(lab, protocol_id, answers, expected):
    db, _u = lab
    ctx = P.context(db.protocols[protocol_id], answers)
    top = [c for c, _p in P.suggest(db.conn, ctx)[:2]]
    assert set(top) & expected, (protocol_id, top)


def test_only_with_words_and_learning(lab):
    db, u = lab
    ctx = P.context(db.protocols["nt_colon_bx"], {})
    assert "L027763" not in dict(P.suggest(db.conn, ctx, 50))           # megakolon only with its word
    ctx2 = P.context(db.protocols["nt_colon_bx"], {"gross_label": "sukciona biopsija megakolon"})
    assert "L027763" in dict(P.suggest(db.conn, ctx2, 50))
    before = [c for c, _p in P.suggest(db.conn, ctx)]
    assert before[0] != "L027805"
    for n in ("1/26", "2/26"):                                           # the department picks it twice
        _case(db, u, n, "nt_colon_bx")
        P.add(db.conn, u["pat"], n, "L027805", ctx=ctx)
    assert P.suggest(db.conn, ctx)[0][0] == "L027805"
    ch = P.choices(db.conn, ctx)
    assert ch[0]["code"] == "L027805" and ch[0]["suggested"] and len(ch) == 361
    assert len({c["code"] for c in ch}) == 361


# ---------------------------------------------------------------- lines, sheet and paste queue
def test_workplace_and_ticks(lab):
    db, _u = lab
    assert "pregled" in {w["key"] for w in R.workplaces(db.conn)}
    t = R.ticks(db.conn, "pregled")
    assert len(t) == 282 and "L026773" in t and "L029488" not in t
    assert "L029488" in R.ticks(db.conn, "citologija")


def test_several_codes_range_line_sheet_and_queue(lab, today):
    db, u = lab
    _cid, ctx = _case(db, u, "11123-11125/26", "colorectal_res", patient="0042")
    with pytest.raises(P.PregledError):
        P.add(db.conn, u["his"], "11123-11125/26", "L999999")
    with pytest.raises(P.PregledError):
        P.add(db.conn, u["his"], "11123-11125/26", "L027748", num="500/26")
    a = P.add(db.conn, u["his"], "11123-11125/26", "L027748", num="11124/26", ctx=ctx)
    P.add(db.conn, u["his"], "11123-11125/26", "L027375", scope=P.RANGE, ctx=ctx)
    P.add(db.conn, u["pat"], "11123-11125/26", "L027748", num="11124/26", ctx=ctx)        # the same code twice
    lines = P.case_lines(db.conn, "11123-11125/26")
    assert [(x["num"], x["scope"], x["code"]) for x in lines] == [
        ("11124/26", "num", "L027748"), ("11123/26", "range", "L027375"), ("11124/26", "num", "L027748")]
    assert P.line_text(lines[1]).endswith("(ceo raspon 11123-11125/26)")
    rows = {r["case_number"]: r for r in R.sheet(db.conn, "pregled", today, today)}
    assert set(rows) == {"11123/26", "11124/26"}                          # never once per number of the range
    assert rows["11123/26"]["range"] == "11123-11125/26" and rows["11123/26"]["patient_id"] == "0042"
    assert rows["11124/26"]["codes"] == [dict(code="L027748", name=R.code_names(db.conn)["L027748"], count=2)]
    flat = R.flat(R.sheet(db.conn, "pregled", today, today))
    assert flat[0][1] == "11123/26 (raspon 11123-11125/26)"
    qs = {q.case_number: q for q in U.day_queues(db.conn, "pregled", today, today, True)}
    assert qs["11123/26"].range == "11123-11125/26"
    assert [s.text() for s in qs["11124/26"].todo] == ["L027748", "2"]
    # entered, then one line removed: a correction
    R.mark_entered(db.conn, u["his"], "pregled", ["11124/26"])
    P.remove(db.conn, u["his"], a)
    fix = R.corrections(db.conn, "pregled")
    assert [(f["case_number"], f["code"], f["was"], f["now"]) for f in fix] == [("11124/26", "L027748", 2, 1)]
    q = [q for q in U.day_queues(db.conn, "pregled", today, today, True) if q.case_number == "11124/26"][0]
    assert q.todo == [] and q.remove[0][0] == "L027748"


def test_cytology_code_goes_to_citologija(lab, today):
    db, u = lab
    _cid, ctx = _case(db, u, "55/26", "cy_thyroid")
    P.add(db.conn, u["pat"], "55/26", "L029488", ctx=ctx)
    assert [r["case_number"] for r in R.sheet(db.conn, "citologija", today, today)] == ["55/26"]
    assert R.sheet(db.conn, "pregled", today, today) == []


def test_missing_list_and_permissions(lab, today):
    db, u = lab
    _case(db, u, "70/26", "nt_skin")
    _case(db, u, "71-72/26", "nt_skin")
    _case(db, u, "73/26", "breast_bmk")                                  # a biomarker case: no Pregled line
    miss = [m["num"] for m in P.missing(db.conn, today, today)]
    assert miss == ["70/26", "71/26", "72/26"]
    P.add(db.conn, u["rez"], "71-72/26", "L027938", scope=P.RANGE)
    P.add(db.conn, u["imu"], "70/26", "L027938")
    assert P.missing(db.conn, today, today) == []
    with pytest.raises(AuthError):
        P.add(db.conn, Nobody(), "70/26", "L027938")
    with pytest.raises(AuthError):
        P.remove(db.conn, Nobody(), 1)


def test_admin_overrides_win(lab):
    db, u = lab
    ctx = P.context(db.protocols["tumor"], {"gross_label": "lipom podlaktice"})
    with pytest.raises(AuthError):
        P.save_overrides(db.conn, u["pat"], {"sifre": {"L027987": dict(organ=["meka tkiva"], vrsta=[])}})
    with pytest.raises(P.PregledError):
        P.save_overrides(db.conn, u["admin"], {"samo_uz": {"LXXXX": ["x"]}})
    P.save_overrides(db.conn, u["admin"], {"organi": {"meka tkiva": dict(reci=["lipom"], sabloni=["tumor"])},
                                           "samo_uz": {"L028001": ["nikadsenepise"]}})
    assert "L028001" not in dict(P.suggest(db.conn, ctx, 50))
    d = P.data(db.conn)
    assert next(o for o in d["organi"] if o["organ"] == "meka tkiva")["reci"] == ["lipom"]
    P.save_overrides(db.conn, u["admin"], {"samo_uz": {"L028001": []}})
    assert "L028001" in dict(P.suggest(db.conn, ctx, 50))


# ---------------------------------------------------------------- windows
class Win:
    def __init__(self, db, user):
        self.db, self.user = db, user


def test_strip_and_pick_dialog(lab, qapp):
    from sinoptik.ui import rfzo_pregled as UP
    db, u = lab
    cid, _ctx = _case(db, u, "80-81/26", "hn_larynx", {"procedure": "total_laryngectomy"})
    strip = UP.CaseStrip(Win(db, u["his"]))
    strip.set_case(cid)
    assert not strip.isHidden() and strip.suggestion in ("L026807", "L026815")
    assert "predlog" in strip.text.text() and P.case_lines(db.conn, "80-81/26") == []   # nothing saved by itself
    assert strip.confirm()
    assert [x["code"] for x in P.case_lines(db.conn, "80-81/26")] == [strip.lines[0]["code"]]
    assert strip.b_confirm.isHidden()
    d = strip.dialog()
    d._filter("limfn grupe")
    assert d.visible_codes() == ["L027375"]
    assert d.scope.count() == 3                                           # 80/26, 81/26, the whole range
    d.scope.setCurrentIndex(2)
    assert d.save() is not None
    strip.refresh()
    assert "ceo raspon 80-81/26" in strip.text.text() and len(strip.lines) == 2
    assert strip.remove(strip.lines[0]["id"]) and len(strip.lines) == 1
    nobody = UP.CaseStrip(Win(db, Nobody()))
    nobody.set_case(cid)
    assert nobody.isHidden()
    bmk, _c = _case(db, u, "82/26", "breast_bmk")
    strip.set_case(bmk)
    assert strip.isHidden()


def test_sheet_missing_list_and_admin_tab(lab, qapp):
    from sinoptik.ui import rfzo as RU
    db, u = lab
    _case(db, u, "90/26", "nt_gallbladder")
    d = RU.SheetDialog(db, u["his"])
    d.wp.setCurrentIndex(d.wp.findData("pregled"))
    assert [m["num"] for m in d.miss_rows] == ["90/26"] and not d.missing.isHidden()
    d.missing.selectRow(0)
    assert d.pick_missing("L027854")
    assert d.miss_rows == [] and d.missing.isHidden()
    assert [r["case_number"] for r in d.rows] == ["90/26"]
    d.close()
    a = RU.AdminDialog(db, u["admin"])
    tab = a.suggestions
    tab.code.setCurrentIndex(tab.code.findData("L027854"))
    assert tab.c_organ.text() == "žučna kesa / žučni putevi"
    tab.c_only.setText("holecist")
    assert tab.save_code()
    assert P.data(db.conn)["samo_uz"]["L027854"] == ["holecist"]
    row = next(i for i, o in enumerate(tab.data["organi"]) if o["organ"] == "slezina")
    tab.organs.item(row, 1).setText("slezin, splen, Lien")
    assert tab.save_organs()
    assert next(o for o in P.data(db.conn)["organi"] if o["organ"] == "slezina")["reci"] == ["slezin", "splen", "lien"]
    a.close()
