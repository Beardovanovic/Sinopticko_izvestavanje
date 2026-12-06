"""L2: verification of a new antibody lot (coordinator's plan, 4 Dec 2026).

Covers: a lot this antibody never had starts „Nije verifikovan” (Podaci antitela, import, the receipt in
Potrošnja), the lots in use before the table came are „Ranije u upotrebi”; the record (who may enter it, required
fields, no future date, „ne zadovoljava” = „Ne koristiti” at once, changed until confirmed); confirmation by a
pathologist or the Administrator who did not enter it; the Administrator's „Zahteva verifikaciju lota”; the
warnings of a line in work and of a finished line, the board's count, „Na bojenju…”, the card and the pathologist's
IHC row; the period list and its Excel file; the live-refresh trigger."""
import os
import re
from datetime import date, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import lab as L  # noqa: E402
from sinoptik import live  # noqa: E402
from sinoptik import lot_checks as C  # noqa: E402
import test_lab_devices as D  # noqa: E402

protocols, base, clock, lab, qapp, board = D.protocols, D.base, D.clock, D.lab, D.qapp, D.board
_card, _texts = D._card, D._texts


def set_lot(db, user, name, lot, expires=""):
    a = db.lab.antibody(S.antibodies(db)[name])
    db.lab.set_antibody_details(a["id"], user, clone=a.get("clone") or "", maker=a.get("maker") or "", lot=lot,
                                expires=expires)
    return a["id"]


def enter(db, user, abid, lot, result="pass", **kw):
    fields = {"checked_on": L.today(), "tissue": "tonzila", "compared": True, "previous": "", "result": result}
    fields.update(kw)
    return C.record(db.lab, abid, lot, user, **fields)


@pytest.fixture
def abs_(lab):
    db, u = lab
    return S.add_antibodies(db, u["imu"])


@pytest.fixture
def ihc(lab, abs_):
    """ER with lot A1 (not verified), an IHC order for ER and PR taken by Imunolab."""
    db, u = lab
    set_lot(db, u["imu"], "ER", "A1")
    case = S.new_case(db, u["pat"], "1234/26", "0012345")
    oid = S.order(db, u["pat"], S.IHC, case, block="A1", antibodies=[abs_["ER"], abs_["PR"]])
    db.lab.take(oid, u["imu"])
    return db, u, oid


# ---------------------------------------------------------------- a new lot
def test_a_new_lot_starts_not_verified_and_a_known_one_keeps_its_state(lab, abs_):
    db, u = lab
    er = set_lot(db, u["imu"], "ER", "A1")
    assert C.check(db.conn, er, "A1")["status"] == C.PENDING
    assert C.status_of(db.conn, er, "A1") == C.PENDING
    enter(db, u["imu"], er, "A1")
    C.confirm(db.lab, er, "A1", u["pat"])
    assert C.status_of(db.conn, er, "A1") is None
    set_lot(db, u["imu"], "ER", "B2")                       # the next lot
    set_lot(db, u["imu"], "ER", "a1")                       # back to the first one (letter case does not count)
    assert C.check(db.conn, er, "A1")["status"] == C.OK
    assert C.check(db.conn, er, "B2")["status"] == C.PENDING
    assert C.previous_lot(db.conn, er, "B2") == "A1"
    assert C.status_of(db.conn, abs_["PR"], "") is None     # no lot: nothing to say


def test_import_and_the_receipt_bring_new_lots_too(lab, abs_):
    db, u = lab
    db.lab.import_antibodies([{"name": "ER", "lot": "IMP-7"}, {"name": "Novo", "lot": "N1"}],
                             u["imu"])
    ids = S.antibodies(db)
    assert C.check(db.conn, ids["ER"], "IMP-7")["status"] == C.PENDING
    assert C.check(db.conn, ids["Novo"], "N1")["status"] == C.PENDING


def test_lots_in_use_before_the_table_came_are_old(lab, abs_):
    db, u = lab
    set_lot(db, u["imu"], "CD3", "OLD-1")
    db.conn.execute("DROP TABLE ab_lot_checks")             # a database of the version before L2
    db.conn.execute("UPDATE lab_antibodies SET lot='OLD-2' WHERE id=?", (abs_["CD20"],))
    db.conn.commit()
    C.create(db.conn)
    assert C.check(db.conn, abs_["CD3"], "OLD-1")["status"] == C.OLD
    assert C.check(db.conn, abs_["CD20"], "OLD-2")["status"] == C.OLD
    assert C.status_of(db.conn, abs_["CD3"], "OLD-1") is None
    C.create(db.conn)                                       # the next start changes nothing
    set_lot(db, u["imu"], "CD3", "NEW-1")
    assert C.status_of(db.conn, abs_["CD3"], "NEW-1") == C.PENDING
    assert C.waiting_count(db.conn) == 1


# ---------------------------------------------------------------- the record and its confirmation
def test_the_record_who_enters_it_and_what_it_needs(lab, abs_):
    db, u = lab
    er = set_lot(db, u["imu"], "ER", "A1")
    for who in ("pat", "rez", "his"):
        with pytest.raises(C.LotError):
            enter(db, u[who], er, "A1")
    with pytest.raises(C.LotError, match="kontrolno tkivo"):
        enter(db, u["imu"], er, "A1", tissue="  ")
    with pytest.raises(C.LotError, match="rezultat"):
        enter(db, u["imu"], er, "A1", result="")
    with pytest.raises(C.LotError, match="budućnosti"):
        enter(db, u["imu"], er, "A1", checked_on=(date.today() + timedelta(days=1)).isoformat())
    assert enter(db, u["imu"], er, "A1", previous="Z9", protocol="1:100", comment="ok") == C.WAITING
    r = C.check(db.conn, er, "A1")
    assert (r["tissue"], r["compared"], r["previous_lot"], r["protocol"], r["done_by"]) == \
        ("tonzila", 1, "Z9", "1:100", "imu")
    assert C.status_of(db.conn, er, "A1") == C.WAITING     # still a warning until it is confirmed
    assert enter(db, u["admin"], er, "A1", compared=False, previous="Z9") == C.WAITING      # changed
    assert C.check(db.conn, er, "A1")["previous_lot"] is None
    with pytest.raises(C.LotError, match="izmenio"):
        enter(db, u["imu"], er, "A1", seen_status=C.PENDING)
    assert db.conn.execute("SELECT COUNT(*) FROM lab_log WHERE action=?", (C.ACTION,)).fetchone()[0] == 2


def test_confirmation_by_a_second_person_only(lab, abs_):
    db, u = lab
    er = set_lot(db, u["imu"], "ER", "A1")
    with pytest.raises(C.LotError, match="još nije upisana"):
        C.confirm(db.lab, er, "A1", u["pat"])
    enter(db, u["admin"], er, "A1")
    with pytest.raises(C.LotError, match="patolog ili administrator"):
        C.confirm(db.lab, er, "A1", u["imu"])
    with pytest.raises(C.LotError, match="druga osoba"):
        C.confirm(db.lab, er, "A1", u["admin"])
    assert not C.may_confirm(u["admin"], C.check(db.conn, er, "A1"))
    assert C.may_confirm(u["pat"], C.check(db.conn, er, "A1"))
    assert C.confirm(db.lab, er, "A1", u["pat"]) == C.OK
    r = C.check(db.conn, er, "A1")
    assert r["confirmed_by"] == "pat" and r["confirmed_at"]
    with pytest.raises(C.LotError, match="već potvrđena"):
        C.confirm(db.lab, er, "A1", u["pat2"])
    with pytest.raises(C.LotError, match="ne menja"):
        enter(db, u["imu"], er, "A1")


def test_a_failed_lot_is_not_to_be_used_at_once(lab, abs_):
    db, u = lab
    er = set_lot(db, u["imu"], "ER", "A1")
    assert enter(db, u["imu"], er, "A1", result="fail") == C.BAD
    assert C.status_of(db.conn, er, "A1") == C.BAD
    assert "ne koristiti" in C.warning_text(C.BAD, "A1")
    assert C.confirm(db.lab, er, "A1", u["pat"]) == C.BAD
    C.set_required(db.lab, er, False, u["admin"])
    assert C.status_of(db.conn, er, "A1") == C.BAD          # a failed lot warns whatever the rule


def test_the_administrator_switches_the_rule_per_antibody(lab, abs_):
    db, u = lab
    er = set_lot(db, u["imu"], "ER", "A1")
    with pytest.raises(C.LotError, match="administrator"):
        C.set_required(db.lab, er, False, u["imu"])
    assert C.required(db.conn, er)
    C.set_required(db.lab, er, False, u["admin"])
    assert not C.required(db.conn, er) and C.status_of(db.conn, er, "A1") is None
    assert C.waiting_count(db.conn) == 0 and C.lots(db.conn, only_open=True) == []
    C.set_required(db.lab, er, True, u["admin"])
    assert C.status_of(db.conn, er, "A1") == C.PENDING and C.waiting_count(db.conn) == 1


# ---------------------------------------------------------------- the lines of IHC orders
def test_a_line_in_work_uses_the_lot_now_and_a_finished_line_its_own(ihc, abs_):
    db, u, oid = ihc
    o = db.lab.get(oid)
    states = C.line_states(db.conn, [o])
    assert states == {(oid, 1): (C.PENDING, "A1")}          # ER; PR has no lot
    db.lab.finish(oid, u["imu"])
    o = db.lab.get(oid)
    assert o["antibodies"][0]["lot"] == "A1"
    set_lot(db, u["imu"], "ER", "B2")                       # a later lot does not change the finished line
    enter(db, u["imu"], abs_["ER"], "B2")
    C.confirm(db.lab, abs_["ER"], "B2", u["pat"])
    assert C.line_states(db.conn, [db.lab.get(oid)]) == {(oid, 1): (C.PENDING, "A1")}
    assert C.slides(db.conn, abs_["ER"], "A1") == 1 and C.slides(db.conn, abs_["ER"], "B2") == 0


def test_board_count_card_and_staining_dialog(ihc, board, abs_):
    db, u, oid = ihc
    w = board(db, u["imu"])
    assert w.a_lots.isVisible()
    assert not w.lot_line.isHidden() and "Verifikacija lotova: 1 lot čeka" in w.lot_line.text()
    _key, card = _card(w, oid)
    assert any("ER – lot A1 nije verifikovan" in t for t in _texts(card))
    from sinoptik.ui import lot_checks as lot_ui
    from sinoptik.ui.lab_window import StainingDialog
    o = db.lab.get(oid)
    d = StainingDialog({**o, "lot_lines": lot_ui.line_warnings(db.conn, o)}, w)
    texts = [re.sub(r"<[^>]+>", "", lb.text()) for lb in d.findChildren(type(w.lot_line))]
    assert "lot A1 nije verifikovan" in texts
    d.deleteLater()
    enter(db, u["imu"], abs_["ER"], "A1")
    C.confirm(db.lab, abs_["ER"], "A1", u["admin"])
    w.reload(force=True)
    assert w.lot_line.isHidden()
    _key, card = _card(w, oid)
    assert not any("nije verifikovan" in t for t in _texts(card))
    his = board(db, u["his"])
    assert not his.a_lots.isVisible() and his.lot_line.isHidden()


def test_board_count_words():
    assert C.board_text(0) == ""
    assert C.board_text(1) == "Verifikacija lotova: 1 lot čeka"
    assert C.board_text(3) == "Verifikacija lotova: 3 lota čekaju"
    assert C.board_text(5) == "Verifikacija lotova: 5 lotova čeka"
    assert C.board_text(12) == "Verifikacija lotova: 12 lotova čeka"
    assert C.board_text(21) == "Verifikacija lotova: 21 lot čeka"


def test_the_pathologist_sees_the_line_under_the_ihc_row(ihc, qapp, abs_):
    db, u, oid = ihc
    from sinoptik.ui import lot_checks as lot_ui
    from sinoptik.ui.lab_results import IhcSection
    section = IhcSection()
    rows = [{"order": oid, "n": 1, "block": "A1", "antibody": "ER", "clone": "", "result": "", "percent": None,
             "intensity": "", "note": ""},
            {"order": oid, "n": 2, "block": "A1", "antibody": "PR", "clone": "", "result": "", "percent": None,
             "intensity": "", "note": ""}]
    section.set_rows(rows, {}, True)
    lot_ui.mark_section(section, db, [db.lab.get(oid)])
    er, pr = section.list.widgets
    assert er.lot_label.text() == "lot A1 nije verifikovan" and not er.lot_label.isHidden()
    assert getattr(pr, "lot_label", None) is None
    enter(db, u["imu"], abs_["ER"], "A1", result="fail")
    lot_ui.mark_section(section, db, [db.lab.get(oid)])
    assert "ne koristiti" in er.lot_label.text() and er.lot_label.property("tone") == "alarm"
    C.confirm(db.lab, abs_["ER"], "A1", u["pat"])
    C.set_required(db.lab, abs_["ER"], False, u["admin"])
    db.conn.execute("UPDATE ab_lot_checks SET status=? WHERE antibody_id=?", (C.OK, abs_["ER"]))
    db.conn.commit()
    lot_ui.mark_section(section, db, [db.lab.get(oid)])
    assert er.lot_label.isHidden()
    section.deleteLater()


# ---------------------------------------------------------------- the window, the list and Excel
def test_window_enters_confirms_and_exports(ihc, qapp, abs_, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui import lot_checks as lot_ui
    db, u, oid = ihc
    said = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: said.append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    tech = lot_ui.LotChecksDialog(db, u["imu"])
    assert not tech.b_enter.isHidden() and tech.b_confirm.isHidden() and tech.b_export.isHidden()
    assert [r["lot"] for r in tech.rows] == ["A1"]
    tech.table.selectRow(0)
    assert tech.b_enter.isEnabled()

    def fill(dialog):
        dialog.tissue.setText("tonzila, kalup 99/26")
        dialog.ok.setChecked(True)
        return True
    monkeypatch.setattr(lot_ui.RecordDialog, "exec", lambda self: fill(self))
    tech.enter()
    assert C.check(db.conn, abs_["ER"], "A1")["status"] == C.WAITING
    tech.deleteLater()
    doc = lot_ui.LotChecksDialog(db, u["pat"])
    assert doc.b_enter.isHidden() and not doc.b_confirm.isHidden()
    doc.table.selectRow(0)
    assert doc.b_confirm.isEnabled()
    doc.confirm()
    assert C.check(db.conn, abs_["ER"], "A1")["status"] == C.OK and doc.rows == []
    doc.deleteLater()
    admin = lot_ui.LotChecksDialog(db, u["admin"])
    admin.only_open.setChecked(False)
    assert [r["lot"] for r in admin.rows] == ["A1"]
    path = admin.export(str(tmp_path / C.export_name(*admin.period())))
    assert path and said[-1].startswith("Sačuvano (1 lotova)")
    from openpyxl import load_workbook
    ws = load_workbook(path).active
    assert [c.value for c in ws[2]] == C.HEADER
    row = [c.value for c in ws[3]]
    assert row[0] == "ER" and row[3] == "A1" and row[6] == "Verifikovan" and row[8] == "tonzila, kalup 99/26"
    assert row[13] == u["imu"].display and row[14] == u["pat"].display and row[19] == "da"
    admin.deleteLater()


def test_period_list_takes_lots_seen_or_verified_in_it(lab, abs_):
    db, u = lab
    er = set_lot(db, u["imu"], "ER", "A1")
    pr = set_lot(db, u["imu"], "PR", "P1")
    db.conn.execute("UPDATE ab_lot_checks SET seen_at='2026-01-10T08:00:00' WHERE antibody_id=?", (pr,))
    db.conn.commit()
    today = L.today()
    assert {r["lot"] for r in C.lots(db.conn, today, today)} == {"A1"}
    assert {r["lot"] for r in C.lots(db.conn, "2026-01-01", "2026-01-31")} == {"P1"}
    enter(db, u["imu"], pr, "P1")                           # verified today: in today's list too
    assert {r["lot"] for r in C.lots(db.conn, today, today)} == {"A1", "P1"}
    rows = C.export_rows(db.conn, today, today)
    assert {r[3] for r in rows} == {"A1", "P1"}
    assert er


def test_receipt_with_a_new_lot_in_potrosnja(lab, abs_, qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui import ab_usage as AU
    db, u = lab
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    set_lot(db, u["imu"], "ER", "A1")
    dialog = AU.UsageDialog(db, u["imu"])
    row = next(i for i, r in enumerate(dialog.rows) if r["name"] == "ER")
    dialog.table.selectRow(row)

    def fill(d):
        d.add.setChecked(True)
        d.amount.setText("500")
        d.lot.setText("A2")
        d.expires.setText("31.03.2028.")
        return True
    calls = []
    monkeypatch.setattr(AU.StockDialog, "exec", lambda self: (not calls) and (calls.append(1) or fill(self)))
    dialog.edit_stock()
    a = db.lab.antibody(abs_["ER"])
    assert a["lot"] == "A2" and a["expires"] == "2028-03-31"
    assert C.check(db.conn, abs_["ER"], "A2")["status"] == C.PENDING
    assert db.conn.execute("SELECT COUNT(*) FROM lab_stock_moves WHERE antibody_id=?", (abs_["ER"],)).fetchone()[0] == 1
    dialog.deleteLater()


def test_live_trigger_counts_a_change(lab, abs_):
    db, u = lab
    before = live.counters(db.conn)[live.LAB]
    set_lot(db, u["imu"], "ER", "A1")
    assert live.counters(db.conn)[live.LAB] > before
    n = live.counters(db.conn)[live.LAB]
    db.conn.execute("UPDATE ab_lot_checks SET comment='x'")
    db.conn.commit()
    assert live.counters(db.conn)[live.LAB] == n + 1


def test_main_window_menu_for_the_pathologist_only_while_something_waits(lab, abs_, qapp, protocols, tmp_path):
    from PySide6.QtCore import QSettings
    from sinoptik.ui import lot_checks as lot_ui
    from sinoptik.ui.main_window import MainWindow
    db, u = lab
    made = []

    def window(user):
        w = MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        made.append(w)
        return w
    try:
        pat = window(u["pat"])
        assert not pat.a_lot_checks.isVisible() and pat.lab_btn.menu() is None
        admin = window(u["admin"])
        assert admin.a_lot_checks.isVisible() and admin.lab_btn.menu() is not None
        er = set_lot(db, u["imu"], "ER", "A1")
        enter(db, u["imu"], er, "A1")
        lot_ui.refresh_menu(pat)
        assert pat.a_lot_checks.isVisible() and pat.lab_btn.menu() is not None
        assert pat.a_lot_checks.text() == "Verifikacija lotova (1)…"
        C.confirm(db.lab, er, "A1", u["pat2"])
        lot_ui.refresh_menu(pat)
        assert not pat.a_lot_checks.isVisible() and pat.lab_btn.menu() is None
    finally:
        for w in made:
            S.close_window(w)
