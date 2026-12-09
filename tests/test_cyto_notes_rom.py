"""v0.126.0 (D12 of the second thyroid check; Bojan, 9 Dec 2026: "Code D12"): the explanatory notes of the cytology
templates follow the Administrator setting cyto_print_rom like the ROM section – off (the default): no risk of
malignancy column and no percentage in the note; on: the original note text."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import cyto  # noqa: E402
from sinoptik.engine import Protocol  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent / "protocols"
WITH_ROM = ["cy_thyroid", "cy_breast", "cy_lymph_node", "cy_pancreatobiliary", "cy_salivary", "cy_serous"]


@pytest.fixture
def rom_off():
    before = cyto.ENABLED[cyto.ROM_KEY]
    cyto.ENABLED[cyto.ROM_KEY] = False
    yield
    cyto.ENABLED[cyto.ROM_KEY] = before


def _load(pid: str) -> Protocol:
    return Protocol.load(str(ROOT / f"{pid}.json"))


@pytest.mark.parametrize("pid", WITH_ROM)
def test_note_b_hides_the_risk_column_unless_the_setting_is_on(pid, rom_off):
    p = _load(pid)
    b = p.notes["B"]
    assert "rizik maligniteta" not in (b["title"] + b["text"]).lower() and "%" not in b["text"]
    assert b["title"].startswith("Kategorije i preporuke")
    rows = [line for line in b["text"].splitlines() if line.startswith("|")]
    assert rows[0] == "| Kategorija | Uobičajen postupak |" and rows[1] == "|---|---|"
    assert all(len(cyto._cells(r)) == 2 for r in rows)                     # every row lost the same column
    panel_dict = p.notes                                                      # what an open notes panel holds
    cyto.ENABLED[cyto.ROM_KEY] = True
    cyto.apply(p)
    assert panel_dict is p.notes and "Rizik maligniteta" in p.notes["B"]["text"] and "%" in p.notes["B"]["text"]
    assert p.notes["B"]["title"].startswith("Kategorije, rizik maligniteta i preporuke")
    cyto.ENABLED[cyto.ROM_KEY] = False
    cyto.apply(p)
    assert p.notes["B"] == b


def test_other_notes_and_templates_are_unchanged(rom_off):
    thyroid = _load("cy_thyroid")
    cyto.ENABLED[cyto.ROM_KEY] = True
    full = _load("cy_thyroid")
    assert {k: n for k, n in thyroid.notes.items() if k != "B"} == {k: n for k, n in full.notes.items() if k != "B"}
    cyto.ENABLED[cyto.ROM_KEY] = False
    note = {"title": "Adekvatnost", "text": "- Više od 75 % zaklonjenih ćelija: nezadovoljavajući."}
    assert cyto.note_without_rom(note) == note                                # a percentage that is not a risk stays
    assert "Rasponi su" not in _load("cy_breast").notes["B"]["text"]
    assert "rizik maligniteta nije utvrđen" not in _load("cy_lymph_node").notes["B"]["text"]
