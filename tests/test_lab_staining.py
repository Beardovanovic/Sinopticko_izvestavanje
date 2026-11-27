"""v0.49 (schema 12): „Na bojenju” – one tick per antibody of an IHC card in „U radu” (Bojan, 27 Nov 2026:
„Separate tick for each antibody”).

Covers: ticking and unticking lines (who and when kept on the line, one lab_log row per change, nothing written
when nothing changes); permissions and the card's state; „Vrati u naručene” clears the ticks, „Završeno i predato”
never needs them; the card's „Na bojenju: x/y” and its „Na bojenju…” dialog; what the pathologist's report form
makes of it (red „U procesu IHC bojenja” only on a ticked line, grey „Preuzeto u rad” on the others) is in
test_lab_ihc.py and test_ihc_results.py."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import ihc as IHC  # noqa: E402
from sinoptik import lab as L  # noqa: E402
from sinoptik.auth import ui_visible  # noqa: E402
import test_lab_devices as D  # noqa: E402

protocols, base, clock, lab, ihc, qapp, board = D.protocols, D.base, D.clock, D.lab, D.ihc, D.qapp, D.board
_card, _texts = D._card, D._texts


def ticked(o) -> list[str]:
    return [a["name"] for a in o["antibodies"] if a["staining_at"]]


def staining_log(db, oid) -> list[str]:
    return [h["detail"] for h in db.lab.history(oid) if h["action"] == L.STAINING_ACTION]


def test_ticks_are_kept_per_antibody_line_and_can_be_taken_back(ihc):
    db, u, oid, *_ = ihc
    o = db.lab.get(oid)
    assert ticked(o) == [] and L.staining_text(o) == "Na bojenju: 0/3"
    db.lab.set_staining(oid, u["imu"], {1: True, 3: True})
    o = db.lab.get(oid)
    assert ticked(o) == ["ER", "Ki-67"] and L.staining_text(o) == "Na bojenju: 2/3"
    er = o["antibodies"][0]
    assert er["staining_by"] == "imu" and er["staining_name"] == u["imu"].display and er["staining_at"]
    assert IHC.states([o])[oid] == {"state": IHC.STAINING, "reason": "", "staining": {1, 3}}
    db.lab.set_staining(oid, u["imu"], {1: True, 3: True})              # nothing changes: nothing written
    db.lab.set_staining(oid, u["imu"], {2: True, 3: False})
    o = db.lab.get(oid)
    assert ticked(o) == ["ER", "PR"] and o["antibodies"][2]["staining_at"] is None
    assert staining_log(db, oid) == ["ER, Ki-67", "PR; skinuto: Ki-67"]


def test_who_may_tick_and_when(ihc, lab):
    db, u, oid, *_ = ihc
    for who in ("pat", "rez"):
        with pytest.raises(L.LabError, match="nivo naloga"):
            db.lab.set_staining(oid, u[who], {1: True})
    with pytest.raises(L.LabError, match="drugoj laboratoriji"):
        db.lab.set_staining(oid, u["his"], {1: True})
    with pytest.raises(L.LabError, match="promenjena"):
        db.lab.set_staining(oid, u["imu"], {9: True})                   # no such antibody line
    db.lab.set_staining(oid, u["admin"], {1: True})
    # a card given back and taken by a colleague is not changed from the old card
    seen = db.lab.get(oid)
    db.lab.give_back(oid, u["imu"])
    db.lab.take(oid, u["oba"])
    with pytest.raises(L.LabConflict):
        db.lab.set_staining(oid, u["imu"], {2: True}, seen=seen)
    # a card still in „Naručene”, and an order that is not IHC
    abs_ = S.antibodies(db)
    waiting = S.order(db, u["pat"], S.IHC, None, block="B1", antibodies=[abs_["CD3"]])
    with pytest.raises(L.LabConflict):
        db.lab.set_staining(waiting, u["imu"], {1: True})
    view = S.order(db, u["pat"], ("imuno", S.BLOCK_VIEW), None, block="A1")
    db.lab.take(view, u["imu"])
    with pytest.raises(L.LabError, match="samo za imunohistohemiju"):
        db.lab.set_staining(view, u["imu"], {1: True})
    assert L.staining_text(db.lab.get(view)) == ""


def test_back_to_ordered_clears_the_ticks_and_finish_does_not_need_them(ihc):
    db, u, oid, *_ = ihc
    db.lab.set_staining(oid, u["imu"], {1: True, 2: True})
    db.lab.give_back(oid, u["imu"])
    o = db.lab.get(oid)
    assert ticked(o) == [] and all(a["staining_by"] is None for a in o["antibodies"])
    assert L.staining_text(o) == ""                                     # not in work: no counter
    db.lab.take(oid, u["imu"])
    db.lab.finish(oid, u["imu"])                                        # nothing ticked: finishes all the same
    o = db.lab.get(oid)
    assert o["status"] == "done" and IHC.states([o])[oid]["state"] == IHC.DONE
    with pytest.raises(L.LabConflict):
        db.lab.set_staining(oid, u["imu"], {1: True})                   # green: no more ticks


def test_card_shows_the_count_and_the_button(ihc, board):
    db, u, oid, *_ = ihc
    assert ui_visible(u["imu"], "lab_staining") and not ui_visible(u["pat"], "lab_staining")
    db.lab.set_staining(oid, u["imu"], {2: True})
    w = board(db, u["imu"])
    key, card = _card(w, oid)
    assert key == "working" and "Na bojenju: 1/3" in _texts(card)
    assert card.buttons["staining"].text() == "Na bojenju…"
    db.lab.finish(oid, u["imu"])
    w.reload(force=True)
    key, card = _card(w, oid)
    assert key == "done" and "staining" not in card.buttons
    assert not any(t.startswith("Na bojenju") for t in _texts(card))


def test_staining_dialog_ticks_every_antibody_or_one(ihc, board, monkeypatch):
    import sinoptik.ui.lab_window as LW
    db, u, oid, *_ = ihc
    db.lab.set_staining(oid, u["imu"], {3: True})
    w = board(db, u["imu"])
    shown = {}

    def run(dlg):
        shown["ticks"] = {n: c.isChecked() for n, c in dlg.ticks.items()}
        shown["all"] = dlg.all.isChecked()
        dlg.all.click()                                                 # every antibody
        shown["after_all"] = dlg.all.isChecked() and all(c.isChecked() for c in dlg.ticks.values())
        dlg.ticks[2].setChecked(False)                                  # one taken back: „Sva” goes off
        shown["all_off"] = not dlg.all.isChecked()
        return 1
    monkeypatch.setattr(LW.StainingDialog, "exec", run)
    w.edit_staining(oid, db.lab.get(oid))
    assert shown == {"ticks": {1: False, 2: False, 3: True}, "all": False, "after_all": True, "all_off": True}
    assert ticked(db.lab.get(oid)) == ["ER", "Ki-67"]
    assert "Na bojenju: 2/3" in _texts(_card(w, oid)[1])
