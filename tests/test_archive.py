"""„Arhiva kalupa i pločica”: the Administrator's tree of storage places, filing blocks and slides by a scanned label
or by hand (old material without a BRPIS label), moving, the lookup of a case (also labels printed but never filed),
loans with one or more items, return per item (by scan or by selection), „ne vraća se”, overdue loans, the receipt
(„Revers”, PH numbers only), the log and the case audit, rights (technician and Administrator work, doctors only look),
live counters; in the windows: the board's action and its counter, Laboratorija ▾ in the reporting window, the tabs."""
import os
from datetime import date, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import archive as A  # noqa: E402
from sinoptik import live  # noqa: E402
from sinoptik.auth import ui_visible  # noqa: E402
from sinoptik.db import SCHEMA_VERSION  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("archive") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    try:
        db.conn.close()
    except Exception:  # noqa: BLE001
        pass


def _day(n: int) -> str:
    return (date.today() + timedelta(days=n)).isoformat()


def _places(db, u):
    """Arhiva 1 › Ormar A › Fioka 1 › Kutija 7, and Fioka 2 beside Fioka 1."""
    room = A.add_place(db.conn, u["admin"], "Arhiva 1")
    cab = A.add_place(db.conn, u["admin"], "Ormar A", room)
    d1 = A.add_place(db.conn, u["admin"], "Fioka 1", cab)
    box = A.add_place(db.conn, u["admin"], "Kutija 7", d1)
    d2 = A.add_place(db.conn, u["admin"], "Fioka 2", cab)
    return {"room": room, "cab": cab, "d1": d1, "box": box, "d2": d2}


def _blk(case="1234/26", mark="000002"):
    return A.Entry(case, A.BLOCK, mark, 0)


# ---------------------------------------------------------------- the core (no Qt)
def test_tables_without_a_new_schema_number_and_live_triggers(lab):
    db, _ = lab
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"archive_places", "archive_items", "archive_loans", "archive_loan_items", "archive_log"} <= tables
    triggers = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    for t in A.LIVE_TABLES:
        assert f"live_{t}_insert" in triggers and f"live_{t}_update" in triggers
    before = live.counters(db.conn)[live.LAB]
    A.add_place(db.conn, None, "Arhiva 1")
    assert live.counters(db.conn)[live.LAB] > before


def test_places_tree_levels_names_and_retiring(lab):
    db, u = lab
    p = _places(db, u)
    rows = A.places(db.conn)
    assert [r["path"] for r in rows] == ["Arhiva 1", "Arhiva 1 › Ormar A", "Arhiva 1 › Ormar A › Fioka 1",
                                         "Arhiva 1 › Ormar A › Fioka 1 › Kutija 7", "Arhiva 1 › Ormar A › Fioka 2"]
    assert [r["level_name"] for r in rows][:4] == list(A.LEVELS)
    with pytest.raises(A.ArchiveError, match="Kutija je najmanje"):
        A.add_place(db.conn, u["admin"], "Pregrada", p["box"])
    with pytest.raises(A.ArchiveError, match="već postoji"):
        A.add_place(db.conn, u["admin"], "fioka 1", p["cab"])
    with pytest.raises(A.ArchiveError, match="naziv"):
        A.add_place(db.conn, u["admin"], "   ")
    for who in ("imu", "pat", "rez"):
        with pytest.raises(A.ArchiveError, match="administrator"):
            A.add_place(db.conn, u[who], "Arhiva 2")
    A.rename_place(db.conn, u["admin"], p["box"], "Kutija 8")
    assert A.place_path(db.conn, p["box"]).endswith("Fioka 1 › Kutija 8")
    A.file_item(db.conn, u["imu"], p["box"], _blk())
    with pytest.raises(A.ArchiveError, match="čuva se materijal"):
        A.set_place_active(db.conn, u["admin"], p["cab"], False)       # something is kept below it
    A.set_place_active(db.conn, u["admin"], p["d2"], False)
    assert p["d2"] not in {r["id"] for r in A.places(db.conn)}
    assert not A.place(db.conn, p["d2"])["active"]
    with pytest.raises(A.ArchiveError, match="u upotrebi"):
        A.file_item(db.conn, u["imu"], p["d2"], _blk(mark="000003"))
    A.set_place_active(db.conn, u["admin"], p["d2"], True)
    assert p["d2"] in {r["id"] for r in A.places(db.conn)}
    actions = [r["text"] for r in A.log_rows(db.conn)]
    assert any("Preimenovano" in t for t in actions) and any("Izbačeno iz upotrebe" in t for t in actions)


def test_scanned_labels_and_typed_entries():
    assert A.parse_scan("10926/26-000001") == A.Entry("10926/26", A.BLOCK, "000001", 0)
    assert A.parse_scan("10926/26-000001-2") == A.Entry("10926/26", A.SLIDE, "000001", 2)
    assert A.parse_scan("10926'26'EXT1") == A.Entry("10926/26", A.BLOCK, "EXT1", 0)    # Serbian keyboard layout
    with pytest.raises(A.ArchiveError, match="samo broj slučaja"):
        A.parse_scan("10926/26")
    with pytest.raises(A.ArchiveError, match="nije nalepnica"):
        A.parse_scan("zdravo")
    assert A.entry("01234/2015", A.BLOCK, " a1 ") == A.Entry("1234/15", A.BLOCK, "A1", 0)   # old material
    assert A.entry("1234/26", A.BLOCK, "2") == _blk()
    assert A.entry("1234/26", A.SLIDE, "e1", "3") == A.Entry("1234/26", A.SLIDE, "EXT1", 3)
    with pytest.raises(A.ArchiveError, match="jedan broj"):
        A.entry("110-114/26", A.BLOCK, "1")
    with pytest.raises(A.ArchiveError, match="broj pločice"):
        A.entry("1234/26", A.SLIDE, "1", 0)
    with pytest.raises(A.ArchiveError, match="oznaku kalupa"):
        A.entry("1234/26", A.BLOCK, "")
    with pytest.raises(A.ArchiveError, match="nije razumljiva"):
        A.entry("1234/26", A.BLOCK, "kalup #2?")
    assert A.material_text(A.SLIDE, "000002", 1) == "Pločica 1 (kalup 2)"
    assert _blk().text() == "1234/26 · Kalup 2"


def test_filing_moving_lookup_and_rights(lab):
    db, u = lab
    p = _places(db, u)
    case = S.new_case(db, u["pat"], "1234/26")
    assert A.file_item(db.conn, u["imu"], p["box"], _blk())[1] == "new"
    assert A.file_item(db.conn, u["imu"], p["box"], _blk())[1] == "same"
    iid, how = A.file_item(db.conn, u["admin"], p["d2"], _blk())
    assert how == "moved" and A.item(db.conn, iid)["place_id"] == p["d2"]
    A.file_item(db.conn, u["his"], p["box"], A.parse_scan("1234/26-000002-1"))
    for who in ("pat", "rez"):
        with pytest.raises(A.ArchiveError, match="samo da pregledate"):
            A.file_item(db.conn, u[who], p["box"], _blk(mark="000005"))
    # labels printed in BRPIS but never filed are listed too (RFZO 4b label_prints)
    db.conn.execute("INSERT INTO label_prints (number, kind, code, slide, stain, at) VALUES"
                    " ('1234/26', 'kasetica', '000001', 0, '', '2026-12-10'),"
                    " ('1234/26', 'plocica', '000001', 1, 'HE', '2026-12-10'),"
                    " ('1234/26', 'kasetica', '000002', 0, '', '2026-12-10')")
    rows = A.case_items(db.conn, "1234/26")
    assert [(r["material"], r["state"]) for r in rows] == [
        ("Kalup 1", A.S_NOT_FILED), ("Pločica 1 (kalup 1)", A.S_NOT_FILED), ("Kalup 2", A.S_IN),
        ("Pločica 1 (kalup 2)", A.S_IN)]
    assert rows[2]["place"] == "Arhiva 1 › Ormar A › Fioka 2" and rows[2]["filed_name"] == "dr Ana Admin"
    with pytest.raises(A.ArchiveError):
        A.case_items(db.conn, "nije broj")
    # every action is in the archive log and, since 1234/26 is a case in BRPIS, in its audit trail
    audit = [r[0] for r in db.conn.execute("SELECT action FROM audit WHERE case_id=? ORDER BY id",
                                           (case["case_id"],))]
    assert audit.count("arhiva: arhivirano") == 2 and "arhiva: premešteno" in audit
    assert [r["action"] for r in A.log_rows(db.conn, "1234/26")][:2] == ["arhivirano", "premešteno"]
    assert db.conn.execute("SELECT COUNT(*) FROM archive_log WHERE case_number IS NULL").fetchone()[0] == 5
    with pytest.raises(Exception, match="append-only"):
        db.conn.execute("DELETE FROM archive_log")
    # a wrong scan can be taken out again; a place's contents
    wrong, _ = A.file_item(db.conn, u["imu"], p["box"], _blk("999/26", "000001"))
    with pytest.raises(A.ArchiveError, match="razlog"):
        A.remove_item(db.conn, u["imu"], wrong, "")
    A.remove_item(db.conn, u["imu"], wrong, "pogrešno skenirano")
    assert A.item(db.conn, wrong) is None
    assert [r["material"] for r in A.place_items(db.conn, p["cab"])] == ["Kalup 2", "Pločica 1 (kalup 2)"]


def test_loans_return_not_returning_overdue_and_receipt(lab):
    db, u = lab
    p = _places(db, u)
    for e in (_blk(), _blk(mark="000003"), A.Entry("1234/26", A.SLIDE, "000002", 1)):
        A.file_item(db.conn, u["imu"], p["box"], e)
    with pytest.raises(A.ArchiveError, match="primaoca"):
        A.create_loan(db.conn, u["imu"], [_blk()], "", "drugo_misljenje")
    with pytest.raises(A.ArchiveError, match="razlog"):
        A.create_loan(db.conn, u["imu"], [_blk()], "KC Srbija", "")
    with pytest.raises(A.ArchiveError, match="pre datuma izdavanja"):
        A.create_loan(db.conn, u["imu"], [_blk()], "KC Srbija", "drugo_misljenje", _day(0), _day(-1))
    with pytest.raises(A.ArchiveError, match="bar jedan"):
        A.create_loan(db.conn, u["imu"], [], "KC Srbija", "drugo_misljenje")
    with pytest.raises(A.ArchiveError, match="samo da pregledate"):
        A.create_loan(db.conn, u["pat"], [_blk()], "KC Srbija", "drugo_misljenje")
    old = A.Entry("77/15", A.BLOCK, "A1", 0)                 # never filed: entered without a place
    lid = A.create_loan(db.conn, u["imu"], [_blk(), _blk(mark="000003"), old, _blk()], "KC Srbija, patologija",
                        "drugo_misljenje", _day(-40), _day(-10), "za konzilijum")
    d = A.loan(db.conn, lid)
    assert len(d["items"]) == 3 and d["overdue"] and d["cases"] == ["77/15", "1234/26"]
    assert A.overdue_count(db.conn) == 1
    with pytest.raises(A.ArchiveError, match="već izdat"):
        A.create_loan(db.conn, u["imu"], [_blk()], "Neko", "ostalo")
    with pytest.raises(A.ArchiveError, match="prvo evidentirajte povraćaj"):
        A.file_item(db.conn, u["imu"], p["d2"], _blk())
    rows = {r["material"]: r for r in A.case_items(db.conn, "1234/26")}
    assert rows["Kalup 2"]["state"] == A.S_OVERDUE and rows["Kalup 2"]["loan"]["recipient"].startswith("KC Srbija")
    assert rows["Pločica 1 (kalup 2)"]["state"] == A.S_IN
    page = A.revers_html(db.conn, lid)
    assert "REVERS" in page and "KC Srbija, patologija" in page and "1234/26" in page and "77/15" in page
    assert "Drugo mišljenje" in page and "Preuzeo:" in page and "ID pacijenta" not in page
    # return by scan, then per item; „ne vraća se” needs a reason
    out = A.return_scanned(db.conn, u["his"], A.parse_scan("1234/26-000002"))
    assert out["loan_id"] == lid
    with pytest.raises(A.ArchiveError, match="nije izdat"):
        A.return_scanned(db.conn, u["his"], _blk())
    assert A.case_items(db.conn, "1234/26")[0]["state"] == A.S_IN          # back at its place
    items = {x["material"]: x["id"] for x in A.loan(db.conn, lid)["items"]}
    with pytest.raises(A.ArchiveError, match="zašto"):
        A.mark_not_returning(db.conn, u["imu"], [items["Kalup 3"]], "")
    assert A.mark_not_returning(db.conn, u["imu"], [items["Kalup 3"]], "potrošen za molekularnu analizu") == 1
    assert {r["material"]: r["state"] for r in A.case_items(db.conn, "1234/26")}["Kalup 3"] == A.S_GONE
    with pytest.raises(A.ArchiveError, match="ne vraća se"):
        A.create_loan(db.conn, u["imu"], [_blk(mark="000003")], "Neko", "ostalo")
    assert A.loan(db.conn, lid)["closed_at"] is None
    assert A.return_items(db.conn, u["imu"], [items["Kalup A1"], items["Kalup A1"]]) == 1
    d = A.loan(db.conn, lid)
    assert d["closed_at"] and not d["overdue"] and A.overdue_count(db.conn) == 0
    assert A.loans(db.conn) == [] and [x["id"] for x in A.loans(db.conn, open_only=False)] == [lid]
    assert A.case_items(db.conn, "77/15")[0]["state"] == A.S_NO_PLACE         # returned, still to be filed
    assert [x["id"] for x in A.loans(db.conn, open_only=False, text="77/15")] == [lid]
    assert A.loans(db.conn, open_only=False, text="nema") == []
    with pytest.raises(A.ArchiveError, match="bio izdat"):
        A.remove_item(db.conn, u["imu"], A.find_item(db.conn, old)["id"], "greška")
    # a material marked „ne vraća se” that comes back after all is filed again
    iid, how = A.file_item(db.conn, u["imu"], p["d2"], _blk(mark="000003"))
    assert how == "moved" and A.item(db.conn, iid)["status"] == A.IN_ARCHIVE
    actions = [r["action"] for r in A.log_rows(db.conn, "1234/26")]
    assert {"izdato", "vraćeno", "ne vraća se"} <= set(actions)


def test_loan_to_the_patient_keeps_the_hospital_id_never_a_name(lab):
    """C49 (v0.157.0): „Zahtev pacijenta” has no free-text recipient: the hospital patient ID of the case and the
    required tick „identitet proveren”; the Revers prints the fixed text with the ID. Other reasons keep the field."""
    db, u = lab
    p = _places(db, u)
    S.new_case(db, u["pat"], "1234/26", patient="0012345")
    S.new_case(db, u["pat"], "1300/26", patient="777")
    for e in (_blk(), _blk(mark="000003"), _blk("1300/26")):
        A.file_item(db.conn, u["imu"], p["box"], e)
    assert A.case_patient_ids(db.conn, [_blk(), _blk(mark="000003"), A.Entry("9/15", A.BLOCK, "A1", 0)]) == ["12345"]
    with pytest.raises(A.ArchiveError, match="identitet"):
        A.create_loan(db.conn, u["imu"], [_blk()], "", A.PATIENT_REASON)
    with pytest.raises(A.ArchiveError, match="različitim pacijentima"):
        A.create_loan(db.conn, u["imu"], [_blk(), _blk("1300/26")], "", A.PATIENT_REASON, identity_checked=True)
    with pytest.raises(A.ArchiveError, match="nije ID pacijenta"):
        A.create_loan(db.conn, u["imu"], [_blk()], "", A.PATIENT_REASON, patient_id="999", identity_checked=True)
    # a name typed into the recipient is not kept: the loan holds the fixed text and the ID of the case
    lid = A.create_loan(db.conn, u["imu"], [_blk(), _blk(mark="000003")], "Petar Petrović", A.PATIENT_REASON,
                        identity_checked=True)
    row = dict(db.conn.execute("SELECT * FROM archive_loans WHERE id=?", (lid,)).fetchone())
    assert row["recipient"] == A.PATIENT_RECIPIENT and row["patient_id"] == "12345" and row["identity_checked"] == 1
    d = A.loan(db.conn, lid)
    assert d["recipient_text"] == "Pacijent (hospitalni ID 12345)" and [x["id"] for x in A.loans(db.conn, text="12345")]
    page = A.revers_html(db.conn, lid)
    assert "Petar" not in page and "hospitalni ID pacijenta: <b>12345</b>" in page and "proveren pri izdavanju" in page
    logged = " ".join(r["text"] for r in A.log_rows(db.conn, "1234/26"))
    assert "Petar" not in logged and "Pacijent (hospitalni ID 12345)" in logged and "identitet proveren" in logged
    assert not db.conn.execute("SELECT 1 FROM archive_loans WHERE recipient LIKE '%Petar%'").fetchone()
    assert A.case_items(db.conn, "1234/26")[0]["loan"]["recipient"] == "Pacijent (hospitalni ID 12345)"
    # old material that is not a case in BRPIS: the ID is typed, by the hospital rule (a number, never a name)
    old = A.Entry("9/15", A.BLOCK, "A1", 0)
    with pytest.raises(A.ArchiveError, match="upišite hospitalni ID"):
        A.create_loan(db.conn, u["imu"], [old], "", A.PATIENT_REASON, identity_checked=True)
    with pytest.raises(A.ArchiveError, match="ID pacijenta je broj"):
        A.create_loan(db.conn, u["imu"], [old], "", A.PATIENT_REASON, patient_id="Petar", identity_checked=True)
    lid2 = A.create_loan(db.conn, u["imu"], [old], "", A.PATIENT_REASON, patient_id="0042", identity_checked=True)
    assert A.loan(db.conn, lid2)["patient_id"] == "42"
    # the other reasons keep the recipient (an institution or a staff member) and store no patient ID
    lid3 = A.create_loan(db.conn, u["imu"], [_blk("1300/26")], "KC Srbija", "drugo_misljenje",
                         patient_id="777", identity_checked=True)
    d3 = A.loan(db.conn, lid3)
    assert d3["patient_id"] is None and d3["identity_checked"] == 0 and d3["recipient_text"] == "KC Srbija"
    assert "hospitalni ID" not in A.revers_html(db.conn, lid3)


def test_loans_saved_before_c49_stay_as_they_were(tmp_path):
    """A database from before v0.157.0 gets the two columns; its loans keep their recipient text."""
    import sqlite3
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.row_factory = sqlite3.Row
    old_schema = A.SCHEMA.replace("    closed_at   TEXT,                            -- every item has its outcome\n"
                                  "    patient_id  TEXT,                            -- C49: „Zahtev pacijenta” only: the"
                                  " hospital patient ID\n"
                                  "    identity_checked INTEGER NOT NULL DEFAULT 0  -- C49: „identitet proveren” ticked"
                                  " at the issue\n", "    closed_at   TEXT\n")
    assert old_schema != A.SCHEMA
    conn.executescript(old_schema)
    conn.execute("INSERT INTO archive_loans (recipient, reason, out_day, created_at) VALUES"
                 " ('stari primalac', 'zahtev_pacijenta', '2026-12-01', '2026-12-01T10:00:00')")
    conn.commit()
    A.create(conn)
    A.create(conn)                                           # every start: the columns are added once
    cols = {r[1] for r in conn.execute("PRAGMA table_info(archive_loans)")}
    assert {"patient_id", "identity_checked"} <= cols
    d = A.loan(conn, 1)
    assert d["recipient"] == d["recipient_text"] == "stari primalac" and d["patient_id"] is None
    assert "stari primalac" in A.revers_html(conn, 1)
    conn.close()


def test_rights_and_options(lab):
    db, u = lab
    assert all(A.may_view(u[n]) for n in ("admin", "pat", "rez", "imu", "his"))
    assert A.may_work(u["imu"]) and A.may_work(u["admin"]) and not A.may_work(u["pat"]) and not A.may_work(u["rez"])
    assert A.may_places(u["admin"]) and not A.may_places(u["imu"])
    assert all(ui_visible(u[n], "archive") for n in ("admin", "pat", "rez", "imu"))


# ---------------------------------------------------------------- the windows
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ui(qapp, monkeypatch):
    from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox
    said = []
    reply = {"question": QMessageBox.No, "save": ("", ""), "text": ("", False)}
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: said.append(("information", a[2])))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said.append(("warning", a[2])) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **k: said.append(("question", a[2])) or reply["question"])
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: reply["save"])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: reply["text"])
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.Rejected)     # no dialog ever waits for a hand
    return said, reply


def test_board_action_and_its_overdue_counter(lab, ui):
    from sinoptik.ui import archive as AU
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    p = _places(db, u)
    A.file_item(db.conn, u["imu"], p["box"], _blk())
    w = LabWindow(db, u["imu"], standalone=False)
    try:
        assert w.a_archive.isVisible() and w.a_archive.text() == A.BUTTON and w.archive_timer.isActive()
        A.create_loan(db.conn, u["imu"], [_blk()], "KC Srbija", "istrazivanje", _day(-5), _day(-1))
        AU.update_board(w)
        assert w.a_archive.text() == "Arhiva kalupa i pločica (1)…" and "prošao rok" in w.a_archive.toolTip()
        w._set_user(u["his"])
        assert w.a_archive.isVisible()
    finally:
        w.close()


def test_reporting_window_admin_menu_and_case_right_click(lab, ui, protocols, monkeypatch):
    """Laboratorija ▾ → „Arhiva…” only for the Administrator (a doctor's „Laboratorija” stays a plain button);
    the case list's right-click „Kalupi i pločice u arhivi…” for everyone who may look, filled with the case."""
    from sinoptik.ui import archive as AU
    from sinoptik.ui.main_window import MainWindow
    db, u = lab
    case = S.new_case(db, u["pat"], "110-112/26", assigned="pat")
    opened = []
    monkeypatch.setattr(AU, "open_archive", lambda win, db, user, case_text="", after=None:
                        opened.append((user.username, case_text)))
    for who, menu in (("pat", False), ("rez", False), ("admin", True)):
        w = MainWindow(protocols, db, u[who])
        try:
            assert w.a_archive in w.lab_menu.actions() and w.a_archive.isVisible() is menu
            assert (w.lab_btn.menu() is None) is (not menu)
            [(text, slot, shown)] = [e for e in w.case_menu_entries if e[0] == AU.CASE_MENU_TEXT]
            assert shown() and w.case_list.contextMenuPolicy() == AU.Qt.CustomContextMenu
            if who != "admin":
                slot(case["case_id"])
        finally:
            S.close_window(w)
    assert opened == [("pat", "110-112/26"), ("rez", "110-112/26")]


def test_window_filing_lookup_and_places(lab, ui):
    from sinoptik.ui import archive as AU
    said, reply = ui
    db, u = lab
    p = _places(db, u)
    d = AU.ArchiveDialog(db, u["imu"])
    assert d.tabs.isTabVisible(d.tabs.indexOf(d.filing_tab)) and d.b_room.isHidden()
    assert d.f_place.count() == 5
    d.f_place.setCurrentIndex(d.f_place.findData(p["box"]))
    d.f_scan.setText("1234/26-000002")
    d._file_scanned()
    assert d.f_done.count() == 1 and "arhivirano" in d.f_done.item(0).text()
    d.f_scan.setText("1234/26")                         # a case code names no block: said in the line, no pop-up
    d._file_scanned()
    assert "samo broj slučaja" in d.f_status.text() and not said
    d.f_manual.case.setText("77/15")
    d.f_manual.mark.setText("a1")
    d._file_manual()
    assert d.f_done.count() == 2 and d.f_manual.mark.text() == ""
    d.f_manual.kind.setCurrentIndex(d.f_manual.kind.findData(A.SLIDE))
    d.f_manual.mark.setText("A1")
    d.f_manual.slide.setValue(2)
    d._file_manual()
    assert "Pločica 2 (kalup A1)" in d.f_done.item(0).text()
    # lookup by scan selects the scanned block
    assert d.lookup("1234/26-000002")
    assert d.l_table.rowCount() == 1 and d.l_table.item(0, 2).text() == A.S_IN
    assert _sel(d.l_table) == [0] and "Fioka 1 › Kutija 7" in d.l_table.item(0, 3).text()
    assert "arhivirano" in d.l_history.toPlainText()
    assert d.lookup("77/15") and d.l_table.rowCount() == 2
    assert not d.lookup("nije broj") and "nije broj" in d.l_info.text()
    # places tab: what a place holds
    _pick_place(d, p["cab"])
    assert d.p_items.rowCount() == 3 and "3 stavki" in d.p_info.text()
    d.close()
    # a doctor only looks; the Administrator edits places
    v = AU.ArchiveDialog(db, u["pat"])
    assert not v.tabs.isTabVisible(v.tabs.indexOf(v.filing_tab)) and v.b_new_loan.isHidden()
    assert v.b_return.isHidden() and v.b_issue_sel.isHidden()
    v.close()
    a = AU.ArchiveDialog(db, u["admin"])
    assert not a.b_room.isHidden()
    reply["text"] = ("Arhiva 2", True)
    a._add_place(None)
    assert "Arhiva 2" in [r["name"] for r in A.places(db.conn)]
    reply["text"] = ("Ormar B", True)
    a._add_place(a._tree_place())
    assert A.place_path(db.conn, a._tree_place()) == "Arhiva 2 › Ormar B"
    a._toggle_place()
    assert not A.place(db.conn, A.places(db.conn, active_only=False)[-1]["id"])["active"]
    a.close()


def _sel(t):
    return sorted(r.row() for r in t.selectionModel().selectedRows())


def _pick_place(d, pid):
    from PySide6.QtCore import Qt
    for it in d.p_tree.findItems("*", Qt.MatchWildcard | Qt.MatchRecursive):
        if it.data(0, Qt.UserRole) == pid:
            d.p_tree.setCurrentItem(it)
            return
    raise AssertionError(pid)


def test_window_loans_return_and_receipt_pdf(lab, ui, tmp_path):
    from sinoptik.ui import archive as AU
    said, reply = ui
    db, u = lab
    p = _places(db, u)
    for e in (_blk(), _blk(mark="000003")):
        A.file_item(db.conn, u["imu"], p["box"], e)
    # „Novo izdavanje”: scanned and typed, recipient, reason, dates
    ld = AU.LoanDialog(db, u["imu"])
    ld.scan.setText("1234/26-000002")
    ld._scanned()
    ld.scan.setText("1234/26-000002")
    ld._scanned()
    assert ld.list.count() == 1 and "već na spisku" in ld.status.text()
    ld.manual.case.setText("1234/26")
    ld.manual.mark.setText("3")
    ld._typed()
    ld.save()
    assert ld.loan_id is None and "primaoca" in said[-1][1]
    ld.recipient.setText("Institut za onkologiju")
    ld.reason.setCurrentIndex(ld.reason.findData("molekularna"))
    ld.save()
    assert ld.loan_id is not None and len(A.loan(db.conn, ld.loan_id)["items"]) == 2
    lid = ld.loan_id
    ld2 = AU.LoanDialog(db, u["imu"], [_blk()])
    assert ld2.list.count() == 0 and "već izdat" in ld2.status.text()
    # „Izdato”: the loan, return by scan, „ne vraća se”, receipt as PDF
    d = AU.ArchiveDialog(db, u["imu"])
    d.tabs.setCurrentWidget(d.loans_tab)
    assert d.o_table.rowCount() == 1 and d.o_items.rowCount() == 2 and d.o_table.item(0, 7).text() == "Izdato"
    d.o_scan.setText("1234/26-000002")
    d._return_scanned()
    assert "vraćeno" in d.o_status.text() and d.o_table.item(0, 6).text() == "1/2"
    d.o_items.selectRow(1)
    reply["text"] = ("potrošen za molekularnu analizu", True)
    d._not_returning()
    d.o_all.setChecked(True)
    assert d.o_table.item(0, 7).text() == "Zatvoreno"
    out = tmp_path / "revers.pdf"
    reply["save"] = (str(out), "PDF (*.pdf)")
    d.o_table.selectRow(0)
    d._revers(pdf=True)
    assert out.read_bytes().startswith(b"%PDF")
    # an overdue loan is marked with the alarm tone; issuing from „Pretraga” prefills the list
    A.create_loan(db.conn, u["imu"], [_blk()], "Sud", "sudski", _day(-9), _day(-2))
    d.o_all.setChecked(False)
    assert d.o_table.item(0, 7).text() == "Rok je prošao" and "rok povraćaja je prošao: 1" in d.o_info.text()
    assert AU.theme.TONE_ROLE and d.o_table.item(0, 7).data(AU.theme.TONE_ROLE) == "alarm"
    assert lid != A.loans(db.conn)[0]["id"]
    d.close()


def test_window_loan_to_the_patient(lab, ui):
    """C49: choosing „Zahtev pacijenta” hides the recipient and shows the case's hospital patient ID (read only) and
    the tick „identitet proveren”; other reasons ask for an institution or a staff member."""
    from sinoptik.ui import archive as AU
    said, _reply = ui
    db, u = lab
    S.new_case(db, u["pat"], "1234/26", patient="0012345")
    A.create_loan(db.conn, u["imu"], [_blk(mark="000009")], "Pera Perić", "ostalo")
    ld = AU.LoanDialog(db, u["imu"], [_blk()])
    assert "ne upisujte ime pacijenta" in ld.recipient.placeholderText()
    assert ld.form.isRowVisible(ld.recipient) and not ld.form.isRowVisible(ld.patient_id)
    ld.reason.setCurrentIndex(ld.reason.findData(A.PATIENT_REASON))
    assert not ld.form.isRowVisible(ld.recipient) and ld.form.isRowVisible(ld.identity)
    assert ld.patient_id.text() == "12345" and ld.patient_id.isReadOnly()
    ld.recipient.setText("Ime Prezime")                       # hidden: never stored
    ld.save()
    assert ld.loan_id is None and "identitet" in said[-1][1]
    ld.identity.setChecked(True)
    ld.save()
    d = A.loan(db.conn, ld.loan_id)
    assert d["recipient"] == "Pacijent" and d["patient_id"] == "12345"
    # names typed for „Zahtev pacijenta” before v0.157.0 are not offered again; the list shows the fixed text
    db.conn.execute("INSERT INTO archive_loans (recipient, reason, out_day, created_at) VALUES"
                    " ('Marko Marković', 'zahtev_pacijenta', '2026-12-01', '2026-12-01T10:00:00')")
    db.conn.commit()
    ld2 = AU.LoanDialog(db, u["imu"])
    offered = ld2.recipient.completer().model()
    names = {offered.index(i, 0).data() for i in range(offered.rowCount())}
    assert "Pera Perić" in names and "Marko Marković" not in names and "Pacijent" not in names
    # old material without a case: the ID field is free to type
    ld2.reason.setCurrentIndex(ld2.reason.findData(A.PATIENT_REASON))
    ld2.manual.case.setText("9/15")
    ld2.manual.mark.setText("A1")
    ld2._typed()
    assert not ld2.patient_id.isReadOnly() and ld2.patient_id.text() == ""
    d2 = AU.ArchiveDialog(db, u["imu"])
    d2.tabs.setCurrentWidget(d2.loans_tab)
    texts = {d2.o_table.item(i, 1).text() for i in range(d2.o_table.rowCount())}
    assert "Pacijent (hospitalni ID 12345)" in texts
    d2.close()
