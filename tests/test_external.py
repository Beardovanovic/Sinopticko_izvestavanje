"""Spoljašnji materijal: reception of FFPE material from other institutions (sinoptik/external.py, ui/external.py).

Covers: the number check (form, already received, an existing Sinoptik case), the hand-over writing the receipt and
Histolab's card together, the card on the board (kind, sender, counts, marks), the list of senders (seed from the
data file once, a typed sender kept for next time, Administrator edits), the workplace role and permissions, and
the window's steps (each opens after the one before, the marks mirrored, cleared after the hand-over)."""
import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import external as X  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.auth import AuthError, ui_visible  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("ext") / "base.db", protocols)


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


def _hand(db, user, **kw):
    args = dict(number="1234/26", kind="konsultacija", sender="Opšta bolnica Proba", slide_marks="H-55/26",
                block_marks="H-55/26", slides=2, blocks=1)
    args.update(kw)
    return X.hand_over(db.conn, user, **args)


# ---------------------------------------------------------------- the number
def test_number_form_and_duplicates(lab):
    db, u = lab
    k, err, warn = X.check_number(db.conn, "12 34/26")
    assert k is None and err
    k, err, warn = X.check_number(db.conn, "1234 / 26")
    assert k is not None and k.text() == "1234/26" and not err and not warn
    _hand(db, u["his"])
    k, err, _ = X.check_number(db.conn, "1234/26")
    assert k is None and "već dat spoljašnjem materijalu" in err
    k, err, _ = X.check_number(db.conn, "1230-1240/26")          # a range that holds it
    assert k is None and err
    k, err, _ = X.check_number(db.conn, "1234/25")               # another year is another number
    assert k is not None and not err
    with pytest.raises(X.ExternalError):
        _hand(db, u["his"])


def test_existing_case_number_warns_and_needs_confirmation(lab, protocols):
    db, u = lab
    S.new_case(db, u["pat"], number="77/26")
    k, err, warn = X.check_number(db.conn, "77/26")
    assert k is not None and not err and "77/26" in warn
    with pytest.raises(X.ExternalError):
        _hand(db, u["his"], number="77/26")
    r = _hand(db, u["his"], number="77/26", existing_case_ok=True)
    assert r["case_number"] == "77/26"


# ---------------------------------------------------------------- the hand-over and the card
def test_hand_over_writes_receipt_and_histolab_card(lab):
    db, u = lab
    r = _hand(db, u["his"], patient_id=" 123456 ", kind="ihc")
    assert r["handed_by"] == "his" and r["handed_name"] == u["his"].display and r["handed_at"]
    assert (r["slides"], r["blocks"], r["sender"]) == (2, 1, "Opšta bolnica Proba")
    o = db.lab.get(r["order_id"])
    assert o["lab"] == "histo" and o["status"] == "ordered" and o["kind"] == X.ORDER_KIND
    assert o["case_number"] == "1234/26" and o["patient_id"] == "123456" and o["case_id"] is None
    assert o["external"]["id"] == r["id"]
    from sinoptik import lab as L
    assert L.analysis_text(o) == "Spoljašnji materijal: Imunohistohemija"
    html = L.order_html(o)
    assert "Opšta bolnica Proba" in html and "2 pločice, 1 kalup" in html
    board = db.lab.board("histo")
    assert [c["id"] for c in board["ordered"]] == [o["id"]]
    assert db.lab.board("imuno")["ordered"] == []
    # Histolab works it like any card
    db.lab.take(o["id"], u["his"])
    db.lab.finish(o["id"], u["his"])
    assert db.lab.get(o["id"])["status"] == "done"
    assert [x["id"] for x in X.of_day(db.conn)] == [r["id"]]


def test_hand_over_checks(lab):
    db, u = lab
    for bad, why in ((dict(kind=""), "Izaberite vrstu"), (dict(slides=0, blocks=0), "koliko"),
                     (dict(slide_marks="", block_marks=""), "broj pločice"), (dict(sender="  "), "ustanovu"),
                     (dict(slides=X.MAX_COUNT + 1), "mora biti")):
        with pytest.raises(X.ExternalError, match=why):
            _hand(db, u["his"], **bad)
    assert db.conn.execute("SELECT COUNT(*) FROM external_cases").fetchone()[0] == 0
    assert db.conn.execute("SELECT COUNT(*) FROM lab_orders").fetchone()[0] == 0
    with pytest.raises(AuthError):
        _hand(db, u["pat"])                       # a pathologist does not receive external material
    _hand(db, u["admin"])                         # the administrator may


def test_texts():
    assert X.received_text({"slides": 1, "blocks": 0}) == "1 pločica"
    assert X.received_text({"slides": 3, "blocks": 5}) == "3 pločice, 5 kalupa"
    assert X.received_text({"slides": 21, "blocks": 12}) == "21 pločica, 12 kalupa"
    assert X.marks_text({"slide_marks": "A1", "block_marks": "A1"}) == "pločica i kalup: A1"
    assert X.marks_text({"slide_marks": "A1", "block_marks": "B2"}) == "pločice: A1 · kalupi: B2"


# ---------------------------------------------------------------- senders
def test_shipped_data_file_has_sources_for_every_entry():
    data = X.load_data()
    ids = {s["id"] for s in data["izvori"]}
    for s in data["izvori"]:
        assert s.get("naziv") and s.get("url") and s.get("pristupljeno")
    names = [u["naziv"] for u in data["ustanove"]]
    assert len(names) == len({n.casefold() for n in names})
    assert "Institut za onkologiju Vojvodine" in names            # Bojan 30 Nov: IOV stays on the list
    assert sum("Univerzitetski klinički centar" in n for n in names) == 1   # UKCV is one sender
    for u in data["ustanove"]:
        assert u["izvor"] in ids and u.get("mesto") and u.get("vrsta") in X.SENDER_KINDS


def test_seed_once_per_version_and_keep_admin_choices(lab, tmp_path):
    db, u = lab
    f = tmp_path / "u.json"
    data = {"verzija": "t1", "izvori": [{"id": "a", "naziv": "A", "url": "https://x", "pristupljeno": "2026-11-29"}],
            "ustanove": [{"naziv": "Bolnica Jedan", "mesto": "Novi Sad", "vrsta": "opsta_bolnica", "izvor": "a"},
                         {"naziv": "Bolnica Dva", "mesto": "Subotica", "vrsta": "opsta_bolnica", "izvor": "a"}]}
    f.write_text(json.dumps(data), encoding="utf-8")
    assert X.seed_senders(db.conn, f) == 2
    assert X.seed_senders(db.conn, f) == 0                      # the same version: nothing
    one = X.find_sender(db.conn, "bolnica jedan")
    X.set_sender_active(db.conn, one["id"], False, u["admin"])
    data["verzija"] = "t2"
    data["ustanove"].append({"naziv": "Bolnica Tri", "mesto": "Sombor", "vrsta": "opsta_bolnica", "izvor": "a"})
    f.write_text(json.dumps(data), encoding="utf-8")
    assert X.seed_senders(db.conn, f) == 1                      # only the new name
    assert not X.find_sender(db.conn, "Bolnica Jedan")["active"]   # an entry switched off stays off
    with pytest.raises(AuthError):
        X.set_sender_active(db.conn, one["id"], True, u["his"])
    with pytest.raises(AuthError):
        X.edit_sender(db.conn, one["id"], u["his"], name="x")
    X.edit_sender(db.conn, one["id"], u["admin"], name="Bolnica Jedan (ispravljeno)", place="Novi Sad")
    assert X.find_sender(db.conn, "Bolnica Jedan (ispravljeno)")
    with pytest.raises(X.ExternalError):
        X.edit_sender(db.conn, one["id"], u["admin"], name="bolnica dva")
    assert X.sender_label(X.find_sender(db.conn, "Bolnica Dva")) == "Bolnica Dva – Subotica"


def test_typed_sender_is_kept_for_next_time(lab):
    db, u = lab
    _hand(db, u["his"], sender="  Privatna   laboratorija  Test ")
    s = X.find_sender(db.conn, "privatna laboratorija test")
    assert s and s["source"] == X.TYPED_SOURCE and s["active"]
    _hand(db, u["his"], number="1235/26", sender="PRIVATNA LABORATORIJA TEST")
    assert db.conn.execute("SELECT COUNT(*) FROM external_senders WHERE name LIKE 'Privatna%'").fetchone()[0] == 1


# ---------------------------------------------------------------- workplace and permissions
def test_workplace_role(lab):
    db, u = lab
    assert ui_visible(u["his"], "external_material") and ui_visible(u["admin"], "external_material")
    assert not ui_visible(u["pat"], "external_material")
    assert not ui_visible(u["his"], "external_senders") and ui_visible(u["admin"], "external_senders")
    W.set_current(W.EXTERNAL)
    assert W.opens_external(u["his"]) and not W.opens_external(u["admin"])
    assert W.refusal(u["his"]) is None and W.refusal(u["pat"])
    assert not ui_visible(u["his"], "lab_board")
    W.set_current(W.MAKROSKOP)
    assert not ui_visible(u["his"], "external_material") and not W.opens_external(u["his"])


def test_tables_made_on_an_old_database(tmp_path, protocols):
    from sinoptik.db import CaseDB
    db = CaseDB(tmp_path / "o.db", protocols)
    db.conn.execute("DROP TABLE external_cases")
    db.conn.execute("DROP TABLE external_senders")
    db.conn.execute("DELETE FROM settings WHERE key LIKE 'start_ok:%'")   # SU2: an older program left no mark
    db.conn.commit()
    db.conn.close()
    db = CaseDB(tmp_path / "o.db", protocols)
    assert db.conn.execute("SELECT COUNT(*) FROM external_cases").fetchone()[0] == 0
    db.conn.close()


# ---------------------------------------------------------------- the window
def test_window_steps_mirror_and_hand_over(lab, qapp):
    from sinoptik.ui.external import ExternalWindow
    db, u = lab
    X.add_sender(db.conn, "Opšta bolnica Subotica", u["admin"], place="Subotica")
    win = ExternalWindow(db, u["his"], standalone=False)
    assert not win.g2.isEnabled() and not win.g3.isEnabled() and not win.hand_btn.isEnabled()
    win.number.setText("500/26")
    win._check_number()
    assert win.g2.isEnabled() and not win.g3.isEnabled()
    win.kind_buttons["revizija"].setChecked(True)
    assert win.g3.isEnabled() and win.g4.isEnabled()
    win.slide_marks.setText("")
    win.slide_marks.textEdited.emit("S-9/26")                  # what a key press emits
    win.slide_marks.setText("S-9/26")
    assert win.block_marks.text() == "S-9/26"                   # mirrored by default
    win.same.setChecked(False)
    win.block_marks.textEdited.emit("K-1")
    win.block_marks.setText("K-1")
    assert win.slide_marks.text() == "S-9/26"                   # not any more
    win.slides.setValue(3)
    assert not win.hand_btn.isEnabled()                         # no sender yet
    win.sender.setEditText("Opšta bolnica Subotica")
    assert win.hand_btn.isEnabled()
    win.hand_over()
    r = X.of_day(db.conn)[0]
    assert (r["case_number"], r["kind"], r["slides"], r["slide_marks"], r["block_marks"], r["sender"]) == (
        "500/26", "revizija", 3, "S-9/26", "K-1", "Opšta bolnica Subotica")
    assert win.number.text() == "" and not win.g2.isEnabled() and win.same.isChecked()
    assert win.today.rowCount() == 1 and "500/26" in win.done_note.text()
    win.close()


def test_window_number_warning_needs_tick(lab, qapp, protocols):
    from sinoptik.ui.external import ExternalWindow
    db, u = lab
    S.new_case(db, u["pat"], number="88/26")
    win = ExternalWindow(db, u["his"], standalone=False)
    win.number.setText("88/26")
    win._check_number()
    assert not win.number_confirm.isHidden() and not win.g2.isEnabled()
    win.number_confirm.setChecked(True)
    assert win.g2.isEnabled()
    win.close()


def test_board_card_shows_external(lab, qapp):
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    _hand(db, u["his"])
    board = LabWindow(db, u["his"], standalone=True)
    assert board.a_external.isVisible()
    from PySide6.QtWidgets import QLabel
    from sinoptik.ui.lab_window import OrderCard
    card = board.findChildren(OrderCard)[0]
    texts = " ".join(lbl.text() for lbl in card.findChildren(QLabel))
    assert "Spoljašnji materijal" in texts and "Opšta bolnica Proba" in texts and "2 pločice, 1 kalup" in texts
    assert "take" in card.buttons
    board.close()
