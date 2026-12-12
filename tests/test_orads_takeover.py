"""O-RADS ultrasound: lesions taken over from an earlier signed report, three dimensions and the average linear
dimension (Bojan 12 Dec 2026, card "Build it now"). ACR O-RADS US v2022 GC 7: "Single largest diameter of a lesion is
used for risk stratification (scoring) and management. Reporting three dimensions is helpful to assess interval change,
for which average linear dimension ([L+W+H]/3) should be used"; Report Template: "Size: [# x # x #]; average linear
dimension: [#], previously [#]". The percent change is shown on screen only; no grown/shrunk verdict is printed (ACR
gives a 10-15 % band, not one number)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import orads as O  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

PW = "lozinka12345"


def rep(exam="2026-12-10", **answers) -> dict:
    r = O.blank("104242", exam, "gin")
    r["answers"] = dict({"age": "40", "lmp": "05.2026", "technique": "tv", "adequacy": "adequate", "ascites": "none",
                         "peritoneal": "no"}, **answers)
    return r


def lesion(r, **values):
    x = O.new_lesion(len(r["lesions"]) + 1)
    x["values"] = dict({"side": "L"}, **values)
    x["rec"] = O.default_rec(O.offered(r, x))
    r["lesions"].append(x)
    return x


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "o.db", {})
    yield d
    d.conn.close()


def gin(db):
    return db.users.create("gin", "Gina Ginić", "gynecologist", PW, title="dr", must_change=False)


# ---------------------------------------------------------------- the rules
def test_average_linear_dimension_needs_all_three():
    assert O.average_linear({"dims_mm": ["40", "30", "20"]}) == 30.0
    assert O.average_linear({"dims_mm": ["41", "30", "20"]}) == 30.3
    assert O.average_linear({"dims_mm": ["40,5", "30", "20"]}) == 30.2
    assert O.average_linear({"dims_mm": ["40", "", "20"]}) is None and O.average_linear({}) is None


def test_dimensions_are_optional_but_all_three_or_none():
    r = rep()
    lesion(r, kind="uni", fluid="simple", wall="smooth", size_mm="40")
    assert not O.missing(r)
    r["lesions"][0]["values"]["dims_mm"] = ["40", "30", ""]
    assert ("l1.dims_mm", "Promena 1: sve tri dimenzije (ili nijedna)") in O.missing(r)
    r["lesions"][0]["values"]["dims_mm"] = ["40", "30", "20"]
    assert not O.missing(r)


def test_the_largest_diameter_alone_decides_the_category():
    r = rep()
    x = lesion(r, kind="uni", fluid="simple", wall="smooth", size_mm="29", dims_mm=["120", "110", "100"])
    assert O.final_category(x, r) == 1                   # follicle by the 29 mm largest diameter


def test_printed_line_follows_the_acr_template_without_percent_or_verdict():
    r = rep()
    x = lesion(r, kind="multi", wall="smooth", colour="2", size_mm="44", dims_mm=["44", "30", "29"])
    x["prior"] = {"report_id": 7, "exam_date": "2026-06-10", "n": 2, "size_mm": 40.0, "dims_mm": [40, 28, 22],
                  "ald": 30.0}
    text = O.report_text(r)
    assert "najveći prečnik: 44 mm" in text
    assert "dimenzije: 44 × 30 × 29 mm; prosečna linearna dimenzija: 34,3 mm, ranije 30 mm (10.06.2026)" in text
    line = next(ln for ln in text.splitlines() if "prosečna linearna" in ln)
    assert "%" not in line and "uvećan" not in line and "smanjen" not in line and "porast" not in line
    # on screen: the change in percent and the months between
    g = O.growth(r, x)
    assert g == {"measure": "ald", "was": 30.0, "now": 34.3, "pct": 14, "months": 6}
    assert "+14 %" in O.growth_text(r, x) and "posle 6 mes." in O.growth_text(r, x)


def test_earlier_report_without_dimensions_compares_the_largest_diameter():
    r = rep()
    x = lesion(r, kind="multi", wall="smooth", colour="2", size_mm="36")
    x["prior"] = {"report_id": 7, "exam_date": "2026-06-10", "n": 1, "size_mm": 40.0, "dims_mm": None, "ald": None}
    assert "najveći prečnik ranije: 40 mm (10.06.2026)" in O.report_text(r)
    assert O.growth(r, x)["measure"] == "size" and O.growth(r, x)["pct"] == -10
    x["values"]["dims_mm"] = ["36", "30", "20"]          # three dimensions now, none then: the diameter still compares
    text = O.report_text(r)
    assert "prosečna linearna dimenzija: 28,7 mm" in text and "najveći prečnik ranije: 40 mm" in text
    assert O.growth(r, x)["measure"] == "size"


def test_a_lesion_without_take_over_prints_as_before():
    r = rep()
    lesion(r, kind="multi", wall="smooth", colour="2", size_mm="44")
    text = O.report_text(r)
    assert "najveći prečnik: 44 mm" in text and "dimenzij" not in text and "ranije" not in text


def test_take_over_copies_the_description_and_keeps_the_earlier_size():
    old = rep("2026-06-10")
    old["id"], old["status"] = 7, "final"
    a = lesion(old, kind="multi", wall="smooth", colour="2", size_mm="40", dims_mm=["40", "28", "22"])
    a["pos"] = [120, 80]
    lesion(old, side="R", kind="dermoid", size_mm="25")
    new = rep()
    lesion(new, side="R", kind="uni", fluid="simple", wall="smooth", size_mm="20")
    taken = O.take_over(new, old)
    assert [x["n"] for x in taken] == [2, 3]
    assert taken[0]["values"] == {"side": "L", "kind": "multi", "wall": "smooth", "colour": "2"}
    assert taken[0]["prior"] == {"report_id": 7, "exam_date": "2026-06-10", "n": 1, "size_mm": 40.0,
                                 "dims_mm": [40.0, 28.0, 22.0], "ald": 30.0}
    assert taken[0]["pos"] == [120, 80] and taken[0]["final"] is None and taken[0]["rec"] == []
    assert taken[1]["prior"]["ald"] is None and taken[1]["prior"]["size_mm"] == 25.0
    # the earlier report is not changed
    assert old["lesions"][0]["values"]["size_mm"] == "40" and "prior" not in old["lesions"][0]
    # the size must be measured again before signing
    new["lesions"] += taken
    assert ("l2.size_mm", "Promena 2: najveći prečnik") in O.missing(new)
    # only from a signed ultrasound report
    assert O.take_over(new, dict(old, status="draft")) == []
    assert O.take_over(new, dict(old, modality=O.MR)) == []


# ---------------------------------------------------------------- the store
def test_store_offers_only_signed_earlier_ultrasound_reports_of_the_same_patient(db):
    u = gin(db)
    s = O.OradsStore(db.conn)
    old = rep("2026-06-10")
    lesion(old, kind="dermoid", size_mm="40", dims_mm=["40", "30", "20"])
    signed = s.finalize(old, u, {"gin": "dr Gina Ginić"})
    draft = rep("2026-08-01")
    lesion(draft, kind="dermoid", size_mm="40")
    s.save(draft, u)
    other = dict(rep("2026-05-01"), patient_id="555")
    lesion(other, kind="dermoid", size_mm="40")
    s.finalize(other, u)
    later = rep("2027-01-05")
    lesion(later, kind="dermoid", size_mm="40")
    s.finalize(later, u)
    now = rep()
    assert [e["id"] for e in s.earlier_for(now)] == [signed["id"]]
    assert s.earlier_for(dict(now, patient_id="")) == []
    # the taken-over lesion is saved with its earlier size, and the signed text carries the ACR line
    now["lesions"] = O.take_over(now, s.earlier_for(now)[0])
    now["lesions"][0]["values"].update(size_mm="44", dims_mm=["44", "30", "29"])
    now["lesions"][0]["rec"] = O.default_rec(O.offered(now, now["lesions"][0]))
    done = s.finalize(now, u, {"gin": "dr Gina Ginić"})
    assert done["lesions"][0]["prior"]["report_id"] == signed["id"]
    assert "prosečna linearna dimenzija: 34,3 mm, ranije 30 mm (10.06.2026)" in done["report_text"]
    assert s.get(signed["id"])["report_text"] == signed["report_text"]          # the earlier one is unchanged


# ---------------------------------------------------------------- the window
@pytest.fixture
def window(db, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    QApplication.instance() or QApplication([])
    said = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: said.append(a[2])))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: said.append(a[2])))
    from sinoptik.ui.orads_window import OradsWindow
    u = gin(db)
    w = OradsWindow(db, u, standalone=False)
    w.said = said
    w.user_ = u
    yield w
    w.dirty = False
    w.close()
    w.deleteLater()


def _fill(w):
    w.f_patient.setText("104242")
    for key, value in (("age", "40"), ("lmp", "05.2026"), ("technique", "tv"), ("adequacy", "adequate"),
                       ("ascites", "none"), ("peritoneal", "no")):
        w.form.rows[key].set_value(value)
    w._changed()


def test_window_takes_lesions_over_and_shows_the_change_on_screen_only(db, window, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    s = O.OradsStore(db.conn)
    old = rep("2026-06-10")
    lesion(old, kind="multi", wall="smooth", colour="2", size_mm="40", dims_mm=["40", "28", "22"])
    signed = s.finalize(old, window.user_, {"gin": "dr Gina Ginić"})
    w = window
    assert w.form.take_btn.isVisible() or not w.isVisible()
    assert w.take_over_lesions() == 0 and w.said and "nema ranijeg" in w.said[-1]      # no patient ID yet
    _fill(w)
    picked = []

    def pick(_parent, _title, _label, items, *_a):
        picked.extend(items)
        return items[0], True
    monkeypatch.setattr(QInputDialog, "getItem", staticmethod(pick))
    assert w.take_over_lesions() == 1
    assert picked == ["10.06.2026 – O-RADS 3 – promena: 1"]
    card = w.form.cards[0]
    assert card.rows["kind"].value() == "multi" and card.rows["size_mm"].value() == ""
    assert "Ranije: nalaz od 10.06.2026, promena 1" in card.prior_line.text()
    card.rows["size_mm"].set_value("44")
    card.rows["dims_mm"].set_value(["44", "30", "29"])
    card.collect()
    w._changed()
    assert "+14 %" in card.prior_line.text()
    text = w.text.toPlainText()
    assert "prosečna linearna dimenzija: 34,3 mm, ranije 30 mm (10.06.2026)" in text and "+14" not in text
    assert w.save()
    assert O.OradsStore(db.conn).get(w.report["id"])["lesions"][0]["prior"]["report_id"] == signed["id"]
    # the same report again asks first (answered Yes here), by id without the list
    assert w.take_over_lesions(signed["id"]) == 1 and len(w.form.cards) == 2


def test_mri_form_has_no_take_over(window):
    from sinoptik.ui.orads_window import ReportForm
    form = ReportForm(kind=O.MR)
    assert form.take_btn.isHidden() and not ReportForm(kind="us").take_btn.isHidden()
    window.report = O.blank("104242", "2026-12-10", "gin", kind=O.MR)
    assert window.take_over_lesions() == 0
    form.deleteLater()
