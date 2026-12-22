"""Retired template options (engine.Option.retired, 22 Dec 2026). Bojan's card of 22 Dec: „Adekvatan, ograničen” is
removed from new salivary, urine, serous and other-fluid reports (none of Milan, Paris or the International System
has that grade). A retired option is no longer offered for a new answer; a case that already holds it keeps it, sees
it in the form and prints it as before, and search and export still know it. Its id stays in the template."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import research, template_versions as T  # noqa: E402
from sinoptik.engine import CHOICE, MULTI, Item, Option, format_value, load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FLUIDS = ["cy_salivary", "cy_urine", "cy_serous", "cy_other_fluid"]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _item(kind: str, n: int = 3) -> Item:
    opts = [Option(id=f"o{i}", label=f"Opcija {i}") for i in range(n)]
    opts[1].retired = True
    return Item(id="x", label="Stavka", type=kind, options=opts)


def test_offered_leaves_out_retired_unless_held():
    it = _item(CHOICE)
    assert [o.id for o in it.offered()] == ["o0", "o2"]
    assert [o.id for o in it.offered("o1")] == ["o0", "o1", "o2"]
    assert [o.id for o in it.offered(["o1", "o2"])] == ["o0", "o1", "o2"]
    assert [o.id for o in it.options] == ["o0", "o1", "o2"]          # reading keeps every option
    assert it.option("o1").label == "Opcija 1"


@pytest.mark.parametrize("pid", FLUIDS)
def test_limited_adequacy_is_retired_in_the_fluid_templates(protocols, pid):
    it = protocols[pid].item("adequacy")
    assert it.option("limited").retired
    assert [o.id for o in it.offered()] == ["adequate", "inadequate"]
    assert "dodatak" not in (it.hint or "")


def test_only_the_four_fluid_options_are_retired(protocols):
    retired = sorted((p.id, it.id, o.id) for p in protocols.values() for it in p.items() for o in it.options
                     if o.retired)
    assert retired == sorted((pid, "adequacy", "limited") for pid in FLUIDS)


@pytest.mark.parametrize("pid", FLUIDS)
def test_form_offers_it_only_to_a_case_that_holds_it(protocols, qapp, pid):
    from sinoptik.ui.form import ProtocolForm
    p = protocols[pid]
    new = ProtocolForm(p, {})
    radios = new.widgets["adequacy"].radios
    assert radios["limited"].isHidden() and not radios["adequate"].isHidden() and not radios["inadequate"].isHidden()
    held = {"adequacy": "limited", "adequacy:limited": "zgrušana krv"}
    old = ProtocolForm(p, held)
    w = old.widgets["adequacy"]
    assert not w.radios["limited"].isHidden() and w.radios["limited"].isChecked()
    assert not w.inputs["limited"].isHidden() and w.inputs["limited"].text() == "zgrušana krv"
    if new.reusable():                                   # the reused form hides it again for the next case
        old.reuse({})
        assert w.radios["limited"].isHidden()
    new.deleteLater()
    old.deleteLater()


def _widget(item, answers):
    from sinoptik.ui.form import ItemWidget
    w = ItemWidget(item, answers)
    w.load()                                             # as ProtocolForm does for each of its widgets
    return w


def test_form_drop_down_and_multi(qapp):
    from sinoptik.ui.form import COMBO_THRESHOLD
    big = _item(CHOICE, COMBO_THRESHOLD + 1)
    w = _widget(big, {})
    assert w.combo is not None and w.combo.view().isRowHidden(2) and not w.combo.view().isRowHidden(1)  # 0 = „odaberite”
    w2 = _widget(big, {"x": "o1"})
    assert not w2.combo.view().isRowHidden(2) and w2.combo.currentData() == "o1"
    multi = _item(MULTI)
    m = _widget(multi, {})
    assert m.checks["o1"].isHidden() and not m.checks["o0"].isHidden()
    m2 = _widget(multi, {"x": ["o1"]})
    assert not m2.checks["o1"].isHidden() and m2.checks["o1"].isChecked()
    for x in (w, w2, m, m2):
        x.deleteLater()


@pytest.mark.parametrize("pid", FLUIDS)
def test_an_existing_answer_prints_and_is_searchable(protocols, pid):
    p = protocols[pid]
    answers = {"adequacy": "limited", "adequacy:limited": "zgrušana krv"}
    assert "Adekvatan, ograničen" in format_value(p.item("adequacy"), answers)
    assert "Adekvatan, ograničen" in p.render_text(answers)
    adequacy = next(it for it in research.choice_items(p) if it.id == "adequacy")
    assert "limited" in [o.id for o in adequacy.options]        # search filters still know it


def test_template_version_hash_unchanged_without_retired(protocols):
    canon = T.canonical(protocols["cy_thyroid"])
    assert all("retired" not in o for s in canon["sections"] for it in s["items"] for o in it["options"])
    opts = {o["id"]: o for s in T.canonical(protocols["cy_urine"])["sections"] for it in s["items"]
            if it["id"] == "adequacy" for o in it["options"]}
    assert opts["limited"]["retired"] is True and "retired" not in opts["adequate"]
