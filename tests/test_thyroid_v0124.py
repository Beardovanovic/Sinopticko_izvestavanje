"""v0.124.0 – Nuklearna medicina (Bojan, 7 Dec 2026; coordinator's design 11:04-11:06): a nodule in several thirds,
lobes (up to the whole gland) and positions; the nodule volume in ml and mm³ with the previous one and the change;
„Laboratorijski nalazi” (hormones and antibodies) with the Administrator's reference ranges kept inside the report.
Reports saved before open and print as before; signed reports never change."""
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
ADMIN = SimpleNamespace(username="admin", can=lambda a: True)
PW = "lozinka12345"


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "nm.db", {})
    yield d
    d.conn.close()


def _nod(**values) -> dict:
    v = {"lobe": "right", "third": "lower", "size_mm": ["18", "12", "10"], "composition": "solid",
         "echogenicity": "isoechoic", "shape": "oval", "margin": "smooth", "foci": ["none"]}
    v.update(values)
    return v


def _report(*nodules, **extra) -> dict:
    r = T.blank("104242", "2026-12-07", "nm")
    r["answers"] = {"age_years": "52", "indication": "palpable", "cmp": "none"}
    r["nodules"] = []
    for i, v in enumerate(nodules, 1):
        f = T.new_nodule(i)
        f["values"] = dict(v)
        r["nodules"].append(f)
    for f in r["nodules"]:
        f["rec"] = T.default_rec(r, f["n"]) or ["Kontrola."]
    r.update(extra)
    return r


# ---------------------------------------------------------------- 1. thirds and lobes, several at once
@pytest.mark.parametrize("lobe, third, text", [
    ("right", "lower", "Desni režanj, donja trećina"),                       # saved before v0.124.0: as before
    (["right"], ["lower"], "Desni režanj, donja trećina"),
    ("isthmus", "", "Istmus"),
    (["right"], ["middle", "lower"], "Desni režanj, srednja i donja trećina"),
    (["right"], ["upper", "lower"], "Desni režanj, gornja i donja trećina"),
    (["right"], ["lower", "upper", "middle"], "Ceo desni režanj"),
    (["left", "right"], ["upper"], "Desni i levi režanj, gornja trećina"),
    (["right", "left"], ["upper", "middle", "lower"], "Ceo desni i ceo levi režanj"),
    (["right", "isthmus"], ["lower"], "Desni režanj, donja trećina, i istmus"),
    (["right", "isthmus"], ["upper", "middle", "lower"], "Ceo desni režanj i istmus"),
    (["right", "isthmus", "left"], ["upper", "middle", "lower"], "Cela štitasta žlezda"),
    (["isthmus", "left"], ["middle"], "Levi režanj, srednja trećina, i istmus"),
])
def test_place_text_joins_the_ticked_parts(lobe, third, text):
    assert T.lobe_place_text({"lobe": lobe, "third": third}) == text


def test_position_is_any_combination_printed_joined():
    assert T.position_text({"position": ["lateral", "anterior"]}) == "prednji i lateralni deo"
    assert T.position_text({"position": ["medial", "posterior", "anterior"]}) == "prednji, zadnji i medijalni deo"
    assert T.place_text({"lobe": "left", "third": "upper", "position": ["posterior"]}) == \
        "Levi režanj, gornja trećina, zadnji deo"
    assert [o.id for o in T.NODULE_PLACE[2].options] == ["anterior", "posterior", "lateral", "medial"]
    assert {f.key: f.kind for f in T.NODULE_PLACE[:3]} == {"lobe": "check", "third": "check", "position": "check"}


def test_place_parts_and_what_is_missing():
    assert T.place_parts({"lobe": "right", "third": "lower"}) == [("right", "lower")]
    assert T.place_parts({"lobe": ["left", "isthmus"], "third": ["upper", "middle"]}) == \
        [("isthmus", ""), ("left", "upper"), ("left", "middle")]
    assert T.lobes_of({"lobe": ""}) == [] and T.as_list(None) == [] and T.as_list("x") == ["x"]
    gaps = dict(T.missing(_report(_nod(lobe=["right", "isthmus"], third=[]))))
    assert gaps.get("n1.third") == "Čvor 1: trećina režnja"
    assert "n1.third" not in dict(T.missing(_report(_nod(lobe=["isthmus"], third=[]))))
    assert dict(T.missing(_report(_nod(lobe=[], third=[])))).get("n1.lobe") == "Čvor 1: režanj"


def test_the_report_and_the_order_print_several_parts():
    r = _report(_nod(lobe=["right"], third=["middle", "lower"], position=["anterior", "lateral"]))
    text = T.report_text(r)
    assert "Čvor 1 – Desni režanj, srednja i donja trećina, prednji i lateralni deo: 18 × 12 × 10 mm" in text
    from sinoptik import thyroid_orders as N
    assert "srednja i donja trećina" in N.clinical_default(r, r["nodules"][0])


def test_the_cytology_site_only_for_one_lobe():
    one = _report(_nod(lobe=["left"], third=["upper"]))
    two = _report(_nod(lobe=["left", "isthmus"], third=["upper"]))
    order = {"answers": {}, "nodule_n": 1}
    assert C.prefill(order, one)["specimen_site"] == "left_lobe"
    assert "specimen_site" not in C.prefill(order, two)
    assert C.prefill(order, _report(_nod()))["specimen_site"] == "right_lobe"     # an old single value


def test_no_rule_reads_the_position():
    """Coordinator: keep any rule that reads the position working – none does (the trachea is its own field)."""
    a = _report(_nod(position=["posterior"]))
    b = _report(_nod(position=["posterior", "medial", "anterior"]))
    assert T.evaluate(a)[1]["rec_eu"] == T.evaluate(b)[1]["rec_eu"]
    assert T.evaluate(a)[1]["rec_acr"] == T.evaluate(b)[1]["rec_acr"]


def test_the_diagram_tints_every_part(qapp):
    from sinoptik.ui.thyroid_map import ThyroidMap, gland_point
    r = _report(_nod(lobe=["right"], third=["upper", "middle"]))
    p = gland_point(r, r["nodules"][0])
    assert p["parts"] == [("right", "upper"), ("right", "middle")] and (p["lobe"], p["third"]) == ("right", "upper")
    rect = ThyroidMap.parts_rect(p)
    assert rect == ThyroidMap.third_rect("right", "upper").united(ThyroidMap.third_rect("right", "middle"))
    m = ThyroidMap("gland")
    m.resize(400, 420)
    m.set_points([p, gland_point(r, dict(T.new_nodule(2), values={"lobe": "isthmus"}))])
    m.grab()                                                    # paints the tinted parts and the markers
    assert len(m._hits) == 2


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- 3. volume
def test_volume_in_ml_and_mm3():
    assert T.volume_text(["18", "12", "10"]) == "1,13 ml (1 131 mm³)"                 # coordinator's example
    assert T.volume_mm3(["10", "10", "10"]) == pytest.approx(523.5988, rel=1e-6)       # π/6 · a · b · c
    assert T.volume_ml(["18", "12", "10"]) == 1.1                                      # the growth rule, as before
    assert T.volume_text(["18", "12", ""]) == "" and T.volume_text(None) == ""
    assert T.volume_change(["10", "8", "10"], ["18", "12", "10"]) == 170
    assert T.volume_change(["18", "12", "10"], ["18", "12", "9"]) == -10
    assert T.change_text(170) == "promena zapremine +170 %" and T.change_text(-10) == "promena zapremine -10 %"
    assert T.change_text(0) == "promena zapremine 0 %" and T.change_text(None) == ""


def test_volume_printed_with_the_size_and_the_previous_exam():
    r = _report(_nod(prev_size_mm=["15", "10", "10"], prev_date="01.06.2026."))
    text = T.report_text(r)
    assert "18 × 12 × 10 mm, zapremina 1,13 ml (1 131 mm³)." in text
    assert "Prethodno 15 × 10 × 10 mm (01.06.2026.), zapremina 0,79 ml (785 mm³), promena zapremine +44 %" in text


def test_lobe_volumes_and_the_total():
    lines = T._gland_lines({"lobe_r_mm": ["18", "16", "48"]}, {})
    assert lines == ["Desni režanj 18 × 16 × 48 mm, zapremina 7,24 ml (7 238 mm³)."]       # no total with one lobe


# ---------------------------------------------------------------- 4. laboratory values
def test_parse_and_compare_values():
    assert TL.parse("6,8") == ("", 6.8) and TL.parse("<0,01") == ("<", 0.01) and TL.parse("> 1000") == (">", 1000.0)
    assert TL.parse("≤0,5") == ("<", 0.5) and TL.parse("abc") is None and TL.parse("") is None
    assert TL.flag("6,8", 0.4, 4.0) == "high" and TL.flag("0,1", 0.4, 4.0) == "low" and TL.flag("2", 0.4, 4) is None
    assert TL.flag("<0,01", 0.4, 4.0) == "low"                       # every value under 0,01 is under 0,4
    assert TL.flag("<1", 0.4, 4.0) is None                           # could be inside
    assert TL.flag(">1000", None, 34) == "high" and TL.flag(">10", None, 34) is None
    assert TL.flag("<5", None, 34) is None and TL.flag("50", None, 34) == "high"
    assert TL.flag("5", None, None) is None
    assert TL.value_text("6.8") == "6,8" and TL.value_text("<0.010") == "<0,01" and TL.value_text("neg.") == "neg."
    assert TL.range_text(0.4, 4.0) == "0,4–4" and TL.range_text(None, 34) == "< 34" and TL.range_text(0.4, None) == \
        "> 0,4" and TL.range_text(None, None) == ""


def test_the_default_list_has_no_invented_limits(db):
    rows = TL.ranges(db.setting)
    assert [r["name"] for r in rows] == ["TSH", "fT4", "fT3", "Tireoglobulin", "Kalcitonin", "Anti-TPO", "Anti-Tg",
                                         "TRAb"]
    assert all(r["low"] == "" and r["high"] == "" and r["active"] for r in rows)
    assert rows[0]["unit"] == "mIU/L"


def test_only_the_administrator_saves_the_list_and_it_is_checked(db):
    rows = TL.ranges(db.setting)
    rows[0].update(low="0,4", high="4.0")
    with pytest.raises(TL.LabError):
        TL.save_ranges(db.set_setting, DOC, rows)
    saved = TL.save_ranges(db.set_setting, ADMIN, rows)
    assert saved[0]["low"] == "0,4" and saved[0]["high"] == "4"
    assert TL.ranges(db.setting)[0]["high"] == "4"
    for bad, why in (({"low": "x"}, "nije broj"), ({"low": "5", "high": "4"}, "veća"), ({"name": "fT4"}, "dva puta")):
        r2 = [dict(x) for x in rows]
        r2[0].update(bad)
        with pytest.raises(TL.LabError, match=why):
            TL.validate(r2)
    with pytest.raises(TL.LabError):
        TL.validate([])
    assert TL.new_id(rows) == "x1" and TL.new_id(rows + [{"id": "x1"}]) == "x2"
    db.set_setting(TL.RANGES_KEY, "not json")
    assert TL.ranges(db.setting) == TL.defaults()


def test_form_rows_hide_an_analyte_switched_off_but_keep_it_on_old_reports():
    current = TL.defaults()
    current[2]["active"] = False                                     # fT3 off
    fresh = TL.form_rows([], current)
    assert "ft3" not in [r["id"] for r in fresh] and len(fresh) == 7
    old = [dict(TL.row_from(TL.defaults()[2]), value="5,1", date="01.12.2026.")]
    kept = TL.form_rows(old, current)
    assert [r["id"] for r in kept][:3] == ["tsh", "ft4", "ft3"] and kept[2]["value"] == "5,1"
    gone = [dict(TL.row_from({"id": "x9", "name": "Stari analit", "unit": "U"}), value="3")]
    assert TL.form_rows(gone, current)[-1]["name"] == "Stari analit"     # removed from the list, kept in the report


def test_rows_print_with_unit_range_arrow_and_date():
    tsh = dict(TL.row_from({"id": "tsh", "name": "TSH", "unit": "mIU/L", "low": "0,4", "high": "4"}),
               value="6,8", date="03.12.2026.")
    assert TL.row_text(tsh) == "TSH 6,8 mIU/L (0,4–4) ↑ 03.12.2026."
    tpo = dict(TL.row_from({"id": "tpo", "name": "Anti-TPO", "unit": "IU/mL"}), value="120", out=True, ref="do 34")
    assert TL.row_text(tpo) == "Anti-TPO 120 IU/mL (do 34) – van referentnog opsega"
    assert TL.row_flag(dict(tsh, out=True, value="2")) is None        # the tick counts only without limits
    assert TL.row_text(TL.row_from(TL.defaults()[0])) == ""
    r = _report(_nod(), lab=[tsh, tpo, TL.row_from(TL.defaults()[1])])
    assert ("Laboratorijski nalazi: TSH 6,8 mIU/L (0,4–4) ↑ 03.12.2026.; Anti-TPO 120 IU/mL (do 34) – van "
            "referentnog opsega.") in T.report_text(r)
    assert "Laboratorijski" not in T.report_text(_report(_nod()))


def test_saved_rows_keep_their_range_and_a_signed_report_never_changes(db):
    TL.save_ranges(db.set_setting, ADMIN, [dict(r, low="0,4", high="4") if r["id"] == "tsh" else r
                                           for r in TL.defaults()])
    store = T.NmStore(db.conn)
    rows = TL.form_rows([], TL.ranges(db.setting))
    rows[0].update(value="4,5", date="03.12.2026.")
    r = _report(_nod(), lab=rows)
    r["nodules"][0]["rec"] = ["Kontrola."]
    saved = store.save(r, DOC)
    again = store.get(saved["id"])
    assert len(again["lab"]) == 1 and again["lab"][0]["high"] == "4"         # only the filled row, with its range
    TL.save_ranges(db.set_setting, ADMIN, [dict(r, low="0,4", high="5") if r["id"] == "tsh" else r
                                           for r in TL.defaults()])
    assert TL.form_rows(again["lab"], TL.ranges(db.setting))[0]["high"] == "4"      # the draft keeps its range
    assert "TSH 4,5 mIU/L (0,4–4) ↑" in T.report_text(again)
    signed = store.finalize(again, DOC)
    TL.save_ranges(db.set_setting, ADMIN, TL.defaults())
    later = store.get(signed["id"])
    assert "TSH 4,5 mIU/L (0,4–4) ↑" in later["report_text"] and later["lab"] == again["lab"]
    old = store.get(signed["id"])
    assert json.dumps(old["lab"]) == json.dumps(again["lab"])


def test_a_report_saved_before_has_no_lab_and_prints_as_before(db):
    store = T.NmStore(db.conn)
    r = _report(_nod())
    r["nodules"][0]["rec"] = ["Kontrola."]
    r.pop("lab")
    saved = store.save(r, DOC)
    assert store.get(saved["id"])["lab"] == []
    assert "Čvor 1 – Desni režanj, donja trećina: 18 × 12 × 10 mm" in T.report_text(store.get(saved["id"]))


def test_lab_values_change_no_category_or_recommendation():
    plain = _report(_nod(echogenicity="mild_hypo"))
    rows = [dict(TL.row_from({"id": "tsh", "name": "TSH", "unit": "mIU/L", "low": "0,4", "high": "4"}), value="0,01"),
            dict(TL.row_from({"id": "ctn", "name": "Kalcitonin", "unit": "pg/mL", "high": "10"}), value="150")]
    labs = _report(_nod(echogenicity="mild_hypo"), lab=rows)
    assert T.evaluate(plain) == T.evaluate(labs)


# ---------------------------------------------------------------- the window
def _users(db):
    u = db.users
    return {"admin": u.create("admin", "Ana Admin", "admin", PW, must_change=False),
            "nm": u.create("nm", "Nina Nuklearna", "nuclear", PW, title="dr", must_change=False)}


@pytest.fixture
def win(db, qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    from sinoptik.ui.thyroid_window import ThyroidWindow
    out = []

    def make(user):
        w = ThyroidWindow(db, user, standalone=False)
        out.append(w)
        return w
    yield make
    for w in out:
        w.dirty = False
        w.close()
        w.deleteLater()


def test_window_ticks_several_thirds_and_ctrl_click_adds_parts(db, win):
    u = _users(db)
    w = win(u["nm"])
    w.selected = None
    w._map_placed("right", "upper")
    card = w.form.cards[0]
    assert card.nodule["values"]["lobe"] == ["right"] and card.nodule["values"]["third"] == ["upper"]
    w._map_extended("right", "middle")
    assert card.nodule["values"]["third"] == ["upper", "middle"]
    w._map_extended("right", "lower")
    w._map_extended("isthmus", "")
    w._map_extended("left", "upper")
    assert T.lobe_place_text(card.nodule["values"]) == "Cela štitasta žlezda"
    w._map_extended("left", "upper")                       # a second Ctrl+click takes that third away again
    assert card.nodule["values"]["third"] == ["middle", "lower"]
    assert set(card.nodule["values"]["lobe"]) == {"right", "isthmus", "left"}
    assert len(w.map.points[0]["parts"]) == 5


def test_window_opens_an_old_single_value_with_its_box_ticked(db, win):
    u = _users(db)
    w = win(u["nm"])
    r = _report(_nod(lobe="left", third="middle"))
    w.load(r)
    card = w.form.cards[0]
    assert card.rows["lobe"].choices.buttons["left"].isChecked()
    assert card.rows["third"].choices.buttons["middle"].isChecked()
    assert not card.rows["third"].choices.buttons["upper"].isChecked()
    assert "Levi režanj, srednja trećina" in w.text.toPlainText()


def test_window_shows_volumes(db, win):
    u = _users(db)
    w = win(u["nm"])
    w.load(_report(_nod(prev_size_mm=["15", "10", "10"]), answers={"age_years": "52", "lobe_r_mm": ["18", "16", "48"]}))
    card = w.form.cards[0]
    assert card.rows["size_mm"].extra.text() == "Zapremina: 1,13 ml (1 131 mm³)"
    assert card.rows["prev_size_mm"].extra.text() == "Prethodna zapremina: 0,79 ml (785 mm³); promena zapremine +44 %"
    assert w.form.rows["lobe_r_mm"].extra.text() == "Zapremina: 7,24 ml (7 238 mm³)"
    assert w.form.rows["lobe_l_mm"].extra.isHidden()


def test_window_lab_section_flags_and_prints(db, win):
    u = _users(db)
    TL.save_ranges(db.set_setting, ADMIN, [dict(r, low="0,4", high="4") if r["id"] == "tsh" else r
                                           for r in TL.defaults()])
    w = win(u["nm"])
    w.load(_report(_nod()))
    row = w.form.lab.row("tsh")
    assert row.rng.text() == "(0,4–4)" and row.out.isHidden() and not w.form.lab.row("tpo").out.isHidden()
    row.value.setText("6,8")
    row.date.setText("03.12.2026.")
    row.value.textEdited.emit("6,8")
    assert row.flag.text() == "iznad referentnog opsega" and row.flag.property("tone") == "warn"
    w._changed()
    assert "Laboratorijski nalazi: TSH 6,8 mIU/L (0,4–4) ↑ 03.12.2026." in w.text.toPlainText()
    assert w.report["lab"][0]["value"] == "6,8"


def test_ranges_dialog_is_for_the_administrator(db, win, qapp):
    from sinoptik.ui.thyroid_lab import RangesDialog
    u = _users(db)
    assert not win(u["nm"]).a_ranges.isVisible() or not TL.may_edit(u["nm"])
    assert TL.may_edit(u["admin"]) and not TL.may_edit(u["nm"])
    dlg = RangesDialog(db, u["admin"])
    assert dlg.table.rowCount() == 8
    dlg.table.item(0, 2).setText("0,4")
    dlg.table.item(0, 3).setText("4,0")
    dlg.add()
    dlg.table.item(8, 0).setText("Anti-TSH receptor (brzi)")
    dlg.table.setCurrentCell(8, 0)
    dlg.move(-1)
    dlg.table.item(1, 4).setCheckState(__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.Unchecked)
    dlg.save()
    rows = TL.ranges(db.setting)
    assert rows[0]["low"] == "0,4" and rows[0]["high"] == "4" and rows[7]["name"] == "Anti-TSH receptor (brzi)"
    assert rows[1]["active"] is False
