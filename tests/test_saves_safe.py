"""Fix group 3, third C of the code review of v0.152.1 (safe saves of orders and reports): RO3, ORD1, C42, C43, C45,
RF1, C26, ARCH1, C5. The coordinator's decisions: (1) receiving a sample from an order, its card and its case link
are one transaction, all or nothing; (2) a save over a newer draft or order from another PC is refused, never a
silent overwrite; (3) signing either signs and logs „finalized” or does nothing and logs nothing; (4) the result
badge at the centres shows only the diagnosis of a SIGNED report, while it changes only that a change is in progress;
(5) „Uneto u BIRPIS” stores exactly the codes the technician saw; (6) a shared gross description is taken into an
open case by itself only when the user did not edit it there, otherwise the conflict message stays.
Made-up data only."""
import json
import os
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import archive as A  # noqa: E402
from sinoptik import dbmerge, storage  # noqa: E402
from sinoptik import imaging as I  # noqa: E402
from sinoptik import imaging_orders as IO  # noqa: E402
from sinoptik import lirads as LR  # noqa: E402
from sinoptik import lirads_orders as LRO  # noqa: E402
from sinoptik import orads as OR  # noqa: E402
from sinoptik import orads_orders as ORO  # noqa: E402
from sinoptik import order_links as L  # noqa: E402
from sinoptik import rfzo as RF  # noqa: E402
from sinoptik import rfzo_unos as RU  # noqa: E402
from sinoptik import thyroid as T  # noqa: E402
from sinoptik import thyroid_orders as N  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402
from tests.test_engine import BREAST  # noqa: E402
from tests.test_imaging import _complete as birads  # noqa: E402
from tests.test_lirads_orders import report_of as lirads_report  # noqa: E402
from tests.test_lirads_orders import sign  # noqa: E402
from tests.test_orads import complete as orads_complete  # noqa: E402
from tests.test_orads import rep as orads_rep  # noqa: E402
from tests.test_thyroid import _complete as nm_complete  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PW = "lozinka12345"
PROTO = "breast_invasive_res"
EARLIER = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture
def db(tmp_path, protocols):
    d = CaseDB(tmp_path / "safe.db", protocols)
    yield d
    d.conn.close()


def _users(db):
    u = db.users
    mk = lambda name, full, role, **kw: u.create(name, full, role, PW, must_change=False, **kw)  # noqa: E731
    return {"admin": mk("admin", "Ana Admin", "admin"),
            "rad": mk("rad", "Ivana Ivić", "radiologist", title="dr"),
            "rad2": mk("rad2", "Marko Marić", "radiologist", title="dr"),
            "gin": mk("gin", "Gina Ginić", "gynecologist", title="dr"),
            "nm": mk("nm", "Nina Nuklearna", "nuclear", title="dr"),
            "pat": mk("pat", "Petar Patolog", "pathologist", title="dr"),
            "teh": mk("teh", "Tea Tehničar", "technician", lab="cyto"),
            "histo": mk("histo", "Hana Histolab", "technician", lab="histo")}


def _stale_once(monkeypatch, store, stale: dict):
    """store.get gives the version another PC read a moment ago once (both PCs passed the checks before writing),
    then the stored one again."""
    real, calls = store.get, []

    def get(rid):
        if not calls and rid == stale["id"]:
            calls.append(rid)
            return dict(stale)
        return real(rid)
    monkeypatch.setattr(store, "get", get)


def _cards(db, number):
    return [dict(r) for r in db.conn.execute("SELECT * FROM lab_orders WHERE lab='cyto' AND case_number=?",
                                             (number,))]


def _nm_order(db, u):
    rep = nm_complete()
    report = T.NmStore(db.conn).save(rep, u["nm"])
    s = N.NmOrderStore(db.conn)
    o = s.new_for(report["id"], 1)
    o["answers"].update({"o_needle": "25 G", "o_passes": 2, "o_smears": 4, "o_smear_fix": ["Alkohol 95 %"]})
    return s, s.save(o, u["nm"])


def _img_order(db, u):
    r = I.ImagingStore(db.conn).save(birads(), u["rad"])
    s = IO.OrderStore(db.conn)
    o = s.new_for(r["id"], 1)
    o["answers"].update({"o_needle": "14 G", "o_cores": 4, "o_clip": "Da", "o_calc": "Nije rađeno"})
    return s, s.save(o, u["rad"])


# ================================================================ RO3: one reception, one transaction
def test_ro3_a_failing_bench_card_leaves_the_order_unreceived_and_unlinked(db, monkeypatch):
    from sinoptik import cyto_bench as CB
    u = _users(db)
    s, a = _nm_order(db, u)

    def boom(*_a, **_k):
        raise CB.CytoError("kartica nije napravljena")
    monkeypatch.setattr(CB, "receive", boom)
    with pytest.raises(N.OrderError, match="Prijem nije sačuvan"):
        s.receive(a["id"], db.users, "teh", PW, 4, case_number="779/26")
    got = s.get(a["id"])
    assert got["received_at"] is None and got["stage"] != "received"
    assert L.case_of(db.conn, L.NM, a["id"]) is None and _cards(db, "779/26") == []
    assert [x["action"] for x in s.log(a["id"])] == ["created"]
    monkeypatch.undo()
    got = s.receive(a["id"], db.users, "teh", PW, 4, case_number="779/26")     # the next try goes through whole
    assert got["stage"] == "received" and L.case_of(db.conn, L.NM, a["id"])["case_number"] == "779/26"
    assert len(_cards(db, "779/26")) == 1


def test_ro3_a_database_error_is_an_order_error_and_writes_nothing(db, monkeypatch):
    u = _users(db)
    s, a = _nm_order(db, u)

    def locked(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(L, "link", locked)
    with pytest.raises(N.OrderError, match="baza trenutno nije dostupna"):
        s.receive(a["id"], db.users, "teh", PW, 4, case_number="780/26")
    assert s.get(a["id"])["received_at"] is None and _cards(db, "780/26") == []
    assert [x["action"] for x in s.log(a["id"])] == ["created"]


def test_ro3_a_reception_on_another_pc_at_the_same_moment_wins(db, monkeypatch):
    u = _users(db)
    s, a = _img_order(db, u)
    _stale_once(monkeypatch, s, a)                       # this PC still sees the order waiting
    s.conn.execute("UPDATE imaging_orders SET received_at='2026-12-23T08:00:00', received_by='teh' WHERE id=?",
                   (a["id"],))
    s.conn.commit()
    with pytest.raises(IO.OrderError, match="u međuvremenu primljen"):
        s.receive(a["id"], db.users, "histo", PW, 4, case_number="781/26")
    assert L.case_of(db.conn, L.IMG, a["id"]) is None
    assert "received" not in [x["action"] for x in s.log(a["id"])]


# ================================================================ ORD1: the undo takes the link and the card too
def test_ord1_undo_removes_the_link_and_cancels_the_waiting_card(db):
    u = _users(db)
    s, a = _nm_order(db, u)
    s.receive(a["id"], db.users, "teh", PW, 4, case_number="782/26")
    back = s.undo_receive(a["id"], u["admin"], "pogrešna uputnica")
    assert back["stage"] == "ordered" and L.case_of(db.conn, L.NM, a["id"]) is None
    card = _cards(db, "782/26")[0]
    assert card["status"] == "cancelled" and card["reason"].endswith("pogrešna uputnica")
    assert db.conn.execute("SELECT action FROM lab_log WHERE order_id=? ORDER BY id DESC",
                           (card["id"],)).fetchone()[0] == "otkazano"
    s.receive(a["id"], db.users, "teh", PW, 4, case_number="783/26")          # received again, on the right number
    assert [c["status"] for c in _cards(db, "783/26")] == ["ordered"]


def test_ord1_undo_is_refused_once_the_bench_took_the_card(db):
    u = _users(db)
    s, a = _nm_order(db, u)
    s.receive(a["id"], db.users, "teh", PW, 4, case_number="784/26")
    db.conn.execute("UPDATE lab_orders SET status='working' WHERE case_number='784/26'")
    db.conn.commit()
    with pytest.raises(N.OrderError, match="Citologija je već preuzela"):
        s.undo_receive(a["id"], u["admin"], "pogrešna uputnica")
    assert s.get(a["id"])["stage"] == "received" and L.case_of(db.conn, L.NM, a["id"]) is not None
    assert _cards(db, "784/26")[0]["status"] == "working"


def test_ord1_undo_of_an_imaging_order_unlinks_the_ph_number(db):
    u = _users(db)
    s, a = _img_order(db, u)
    s.receive(a["id"], db.users, "histo", PW, 4, case_number="785/26")
    assert L.case_of(db.conn, L.IMG, a["id"])["case_number"] == "785/26"
    s.undo_receive(a["id"], u["admin"], "pogrešan broj")
    assert L.case_of(db.conn, L.IMG, a["id"]) is None


def test_ord1_a_cancel_never_lands_on_an_order_received_at_the_same_moment(db, monkeypatch):
    u = _users(db)
    s = LRO.LiradsOrderStore(db.conn)
    a = s.save(s.new_for(lirads_report(db, u["rad"])["id"], 1), u["rad"])
    s.receive(a["id"], db.users, "histo", PW, 1, case_number="786/26")
    _stale_once(monkeypatch, s, a)                       # the radiologist's PC still shows it waiting
    with pytest.raises(LRO.OrderError, match="u međuvremenu primila"):
        s.cancel(a["id"], u["rad"], "pacijent odustao")
    got = s.get(a["id"])
    assert got["stage"] == "received" and got["cancel_reason"] is None
    assert "cancelled" not in [x["action"] for x in s.log(a["id"])]


# ================================================================ C42: no silent overwrite
def test_c42_an_order_saved_on_another_pc_at_the_same_moment_is_not_overwritten(db, monkeypatch):
    u = _users(db)
    s = LRO.LiradsOrderStore(db.conn)
    a = s.save(s.new_for(lirads_report(db, u["rad"])["id"], 1), u["rad"])
    b = s.save(dict(a), u["admin"])                       # the other PC's save: version 2
    _stale_once(monkeypatch, s, a)
    with pytest.raises(LRO.OrderConflict, match="sačuvao admin"):
        s.save(dict(a), u["rad"])
    assert s.get(a["id"])["version"] == b["version"]


def test_c42_an_order_received_at_the_same_moment_is_not_changed(db, monkeypatch):
    u = _users(db)
    s, a = _img_order(db, u)
    s.receive(a["id"], db.users, "histo", PW, 4)
    _stale_once(monkeypatch, s, a)
    with pytest.raises(IO.OrderConflict, match="primila uzorak"):
        s.save(dict(a, taken_at=EARLIER), u["rad"])
    assert s.get(a["id"])["taken_at"] != EARLIER


@pytest.mark.parametrize("kind", ["birads", "nm", "lirads", "orads"])
def test_c42_a_draft_saved_on_another_pc_at_the_same_moment_is_refused(db, monkeypatch, kind):
    u = _users(db)
    store, report, who, err = {
        "birads": lambda: (I.ImagingStore(db.conn), birads(), u["rad"], I.ConflictError),
        "nm": lambda: (T.NmStore(db.conn), nm_complete(), u["nm"], T.ConflictError),
        "lirads": lambda: (LR.LiradsStore(db.conn), None, u["rad"], LR.ConflictError),
        "orads": lambda: (OR.OradsStore(db.conn), orads_complete(orads_rep()), u["gin"], OR.ConflictError)}[kind]()
    first = lirads_report(db, who) if kind == "lirads" else store.save(report, who)
    second = store.save(dict(first), u["admin"])          # the other PC
    _stale_once(monkeypatch, store, first)
    with pytest.raises(err, match="sačuvao admin"):
        store.save(dict(first), who)
    assert store.get(first["id"])["version"] == second["version"]
    assert [x["action"] for x in store.log(first["id"])].count("saved") == 1


def test_c42_the_order_dialog_offers_the_newer_version(db, qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from sinoptik.ui import order_base as UI          # DUP1: the one take_newer of the four order dialogs
    u = _users(db)
    s, a = _img_order(db, u)
    newer = s.save(dict(a, taken_at=EARLIER), u["rad2"])
    seen, pick = [], []

    class Box:
        Warning, AcceptRole, RejectRole = QMessageBox.Warning, QMessageBox.AcceptRole, QMessageBox.RejectRole

        def __init__(self, _icon, _title, text, parent=None):
            seen.append(text)
            self.buttons = []

        def setInformativeText(self, text):
            seen.append(text)

        def addButton(self, text, _role):
            self.buttons.append(text)
            return text

        def exec(self):
            return 0

        def clickedButton(self):
            return self.buttons[pick[-1]]
    monkeypatch.setattr(UI, "QMessageBox", Box)
    pick.append(0)                                           # „Učitaj noviju verziju”
    fresh = UI.take_newer(None, "Uputnica", "Uputnicu je u međuvremenu sačuvao rad2", s, a)
    assert fresh["version"] == newer["version"] and fresh["taken_at"] == EARLIER
    assert "rad2" in seen[0] and "Učitati noviju verziju" in seen[1]
    pick.append(1)                                           # „Zadrži moj unos”: the screen stays as typed
    assert UI.take_newer(None, "Uputnica", "Uputnicu je u međuvremenu sačuvao rad2", s, a) is None


# ================================================================ C43: a signature is all or nothing
def test_c43_a_change_between_the_save_and_the_signature_signs_nothing(db, monkeypatch):
    u = _users(db)
    st = I.ImagingStore(db.conn)
    r = st.save(birads(), u["rad"])
    real = st.save

    def save_then_other_pc(report, user=None):
        out = real(report, user)
        db.conn.execute("UPDATE imaging_reports SET version=version+1 WHERE id=?", (out["id"],))
        db.conn.commit()
        return out
    monkeypatch.setattr(st, "save", save_then_other_pc)
    with pytest.raises(I.ConflictError, match="potpis nije sačuvan"):
        st.finalize(r, u["rad"])
    assert st.get(r["id"])["status"] == "draft" and st.get(r["id"])["report_text"] is None
    assert "finalized" not in [x["action"] for x in st.log(r["id"])]


def test_c43_a_report_reopened_twice_at_once_is_logged_once(db, monkeypatch):
    u = _users(db)
    st = I.ImagingStore(db.conn)
    fin = st.finalize(st.save(birads(), u["rad"]), u["rad"])
    st.reopen(fin["id"], u["rad"], "pogrešna strana")
    _stale_once(monkeypatch, st, fin)                  # the other PC still saw it signed
    with pytest.raises(I.ConflictError, match="već otvoren za izmenu"):
        st.reopen(fin["id"], u["admin"], "dopuna")
    assert [x["action"] for x in st.log(fin["id"])].count("reopened") == 1


# ================================================================ C45: no draft diagnosis on the badge
def test_c45_the_badge_shows_only_a_signed_diagnosis(db, protocols):
    u = _users(db)
    s = LRO.LiradsOrderStore(db.conn)
    a = s.save(s.new_for(lirads_report(db, u["rad"])["id"], 1), u["rad"])
    s.receive(a["id"], db.users, "histo", PW, 1, case_number="1601/26")
    db.save(None, {"case_number": "1601/26", "patient_id": "104242"}, protocols["liver_hcc"], {}, "tekst", "draft")
    cid = sign(db, "1601/26")
    signed = LRO.result_line(db.conn, a["id"], protocols)
    assert signed.startswith("PH 1601/26: ") and LRO.CHANGING_TEXT not in signed
    db.reopen(cid, u["admin"], "dopuna")
    db.conn.execute("UPDATE cases SET answers=? WHERE id=?", (json.dumps({"dx": "NACRT DIJAGNOZE"}), cid))
    db.conn.commit()
    assert L.signed_report(db.conn, LRO.LIRADS, a["id"])["state"] == "changing"
    assert LRO.result_line(db.conn, a["id"], protocols) == "PH 1601/26: " + LRO.CHANGING_TEXT


def test_c45_the_ovary_badge_follows_the_same_rule(db, monkeypatch):
    monkeypatch.setattr(L, "signed_report", lambda conn, src, oid: {"state": "changing", "case_number": "9/26"})
    assert ORO.result_line(db.conn, 1) == "PH 9/26: " + ORO.CHANGING_TEXT
    monkeypatch.setattr(L, "signed_report", lambda conn, src, oid: {"state": "work", "case_number": "9/26"})
    assert ORO.result_line(db.conn, 1) == ""


# ================================================================ RF1: what was seen is what is stored
@pytest.fixture(scope="module")
def lab_base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("safe") / "base.db", protocols)


@pytest.fixture
def lab(lab_base, protocols, tmp_path):
    d, u = S.fresh(lab_base, tmp_path, protocols)
    yield d, u
    try:
        d.conn.close()
    except Exception:  # noqa: BLE001
        pass


def _ihc(db, u, names):
    ids = S.add_antibodies(db, u["imu"])
    oid = S.order(db, u["pat"], S.IHC, block="A1", antibodies=[ids[n] for n in names])
    db.lab.take(oid, u["imu"])
    db.lab.finish(oid, u["imu"])


def test_rf1_a_code_added_on_another_pc_after_the_sheet_was_read_stays_a_correction(lab):
    db, u = lab
    _ihc(db, u, ("ER", "CD3"))
    day = date.today().isoformat()
    row = RF.sheet(db.conn, "imunolab", day, day)[0]
    seen = row["seen"]
    assert seen == {c["code"]: c["count"] for c in row["codes"]}
    _ihc(db, u, ("CD3", "CK7"))                          # another PC, while the technician types into BIRPIS
    assert RF.mark_entered(db.conn, u["imu"], "imunolab", {row["case_number"]: seen}) == 1
    assert RF.entered(db.conn, "imunolab")[row["case_number"]]["codes"] == seen
    fix = RF.corrections(db.conn, "imunolab")
    assert fix and all(f["was"] == seen.get(f["code"], 0) for f in fix)
    RF.mark_entered(db.conn, u["imu"], "imunolab", {f["case_number"]: f["seen"] for f in fix})
    assert RF.corrections(db.conn, "imunolab") == []


def test_rf1_the_paste_panel_stores_its_own_target(lab):
    db, u = lab
    _ihc(db, u, ("ER",))
    day = date.today().isoformat()
    row = RF.sheet(db.conn, "imunolab", day, day)[0]
    q = RU.queue_for(row, True)
    assert q.target == {c["code"]: c["count"] for c in row["codes"]}
    RF.mark_entered(db.conn, u["imu"], "imunolab", {q.case_number: q.target})
    assert RF.entered(db.conn, "imunolab")[q.case_number]["codes"] == q.target


# ================================================================ ARCH1: one block on one loan
def _places(db, u):
    room = A.add_place(db.conn, u["admin"], "Arhiva 1")
    return A.add_place(db.conn, u["admin"], "Kutija 7", room)


def _blk(mark="000002"):
    return A.Entry("1234/26", A.BLOCK, mark, 0)


def test_arch1_a_block_is_never_out_on_two_loans(lab, monkeypatch):
    db, u = lab
    box = _places(db, u)
    A.file_item(db.conn, u["imu"], box, _blk())
    assert db.conn.execute("SELECT 1 FROM sqlite_master WHERE name='uq_archive_loan_items_open'").fetchone()
    A.create_loan(db.conn, u["imu"], [_blk()], "KC Srbija", "drugo_misljenje")
    real, calls = A._open_loan_item, []

    def first_check_misses(conn, item_id):              # the second PC checked before the first one wrote
        calls.append(item_id)
        return None if len(calls) == 1 else real(conn, item_id)
    monkeypatch.setattr(A, "_open_loan_item", first_check_misses)
    with pytest.raises(A.ArchiveError, match="upravo izdat"):
        A.create_loan(db.conn, u["imu"], [_blk()], "Neko drugi", "ostalo")
    assert db.conn.execute("SELECT COUNT(*) FROM archive_loans").fetchone()[0] == 1
    it = A.find_item(db.conn, _blk())
    lid = db.conn.execute("SELECT loan_id FROM archive_loan_items").fetchone()[0]
    with pytest.raises(sqlite3.IntegrityError):         # the rule of the database itself
        db.conn.execute("INSERT INTO archive_loan_items (loan_id, item_id) VALUES (?,?)", (lid, it["id"]))
    db.conn.rollback()


def test_arch1_an_older_double_loan_comes_back_whole_on_one_scan(lab):
    db, u = lab
    box = _places(db, u)
    A.file_item(db.conn, u["imu"], box, _blk())
    lid = A.create_loan(db.conn, u["imu"], [_blk()], "KC Srbija", "drugo_misljenje")
    it = A.find_item(db.conn, _blk())
    db.conn.execute("DROP INDEX uq_archive_loan_items_open")      # a database from before the rule
    db.conn.execute("INSERT INTO archive_loan_items (loan_id, item_id) VALUES (?,?)", (lid, it["id"]))
    db.conn.commit()
    A.create(db.conn)                                   # the start does not fail on it
    A.return_scanned(db.conn, u["imu"], _blk())
    assert db.conn.execute("SELECT COUNT(*) FROM archive_loan_items WHERE outcome IS NULL").fetchone()[0] == 0
    A.create(db.conn)                                   # and the rule comes back
    assert db.conn.execute("SELECT 1 FROM sqlite_master WHERE name='uq_archive_loan_items_open'").fetchone()


# ================================================================ C26: one bad case does not stop the import
@pytest.fixture
def dbs(lab_base, protocols, tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "machine_dir", lambda: tmp_path / "programdata")
    (tmp_path / "server").mkdir()
    (tmp_path / "pc").mkdir()
    shared, su = S.fresh(lab_base, tmp_path / "server", protocols, "sinoptik.db")
    local, lu = S.fresh(lab_base, tmp_path / "pc", protocols, "sinoptik.db")
    yield shared, su, local, lu
    shared.conn.close()


def _final(db, user, number):
    case = S.new_case(db, user, number=number)
    db.save(case["case_id"], {"case_number": number, "patient_id": case["patient_id"], "assigned_to": "pat",
                              "pathologist": case["pathologist"]}, db.protocols[PROTO], {}, "tekst", "final", user=user)
    return case


def _run(shared, admin, path):
    with dbmerge.Source(path, None, shared.protocols, target=shared) as src:
        return dbmerge.run(shared, src, admin)


def test_c26_the_ex_tempore_link_is_made_by_the_next_run(dbs, monkeypatch):
    shared, su, local, lu = dbs
    et = _final(local, lu["pat"], "100/26")
    reg = _final(local, lu["pat"], "101/26")
    local.conn.execute("UPDATE cases SET et_case=? WHERE id=?", (et["case_id"], reg["case_id"]))
    local.conn.commit()
    local.conn.close()
    real = dbmerge._index

    def boom(db, case_id, row):
        if row["case_number"] == "100/26":
            raise RuntimeError("prekid")
        return real(db, case_id, row)
    monkeypatch.setattr(dbmerge, "_index", boom)
    res = _run(shared, su["admin"], local.path)
    assert res.imported == 1 and [r.number for r in res.failed] == ["100/26"]
    ids = {r[0]: r[1] for r in shared.conn.execute("SELECT case_number, id FROM cases")}
    assert shared.conn.execute("SELECT et_case FROM cases WHERE id=?", (ids["101/26"],)).fetchone()[0] is None
    monkeypatch.setattr(dbmerge, "_index", real)
    res = _run(shared, su["admin"], local.path)
    assert res.imported == 1 and res.failed == []
    ids = {r[0]: r[1] for r in shared.conn.execute("SELECT case_number, id FROM cases")}
    assert shared.conn.execute("SELECT et_case FROM cases WHERE id=?", (ids["101/26"],)).fetchone()[0] == ids["100/26"]


# ================================================================ C5: the shared gross text and an open case
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, protocols, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    import sinoptik.ui.main_window as MW
    from sinoptik.ui import communications as comm_ui
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[1]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[1]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[1]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: asked.append(a[1]))
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)
    made = []

    def make(db, user):
        w = MW.MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        w.asked = asked
        made.append(w)
        return w
    yield make
    for w in made:
        comm_ui.close_offer(w)
        w.dirty = False


def _gross_id(p):
    from sinoptik import gross
    return next(it.id for sec in p.sections if sec.id == gross.SECTION_ID for it in sec.items if it.type == "text")


def test_c5_a_shared_gross_change_comes_into_the_open_case_when_it_was_not_edited_there(window, db, protocols):
    from sinoptik.ui import live as live_ui
    u = _users(db)
    p = protocols[PROTO]
    gid = _gross_id(p)
    meta = {"case_number": "590/26", "patient_id": "P-5"}
    cid = db.save(None, meta, p, dict(BREAST), "nacrt", "draft", user=u["pat"])
    w = window(db, u["pat"])
    w.open_case(cid)
    w._drop_lock()
    w.answers["pt"] = "pT2"                                # typed here, not saved yet
    w.dirty = True
    c = db.get(cid)
    db.save(cid, meta, p, {**c["answers"], gid: "NOV OPIS"}, "x", "draft", user=u["admin"], expected_rev=c["rev"])
    live_ui._open_case(w, set())
    assert w.answers[gid] == "NOV OPIS" and w.answers["pt"] == "pT2" and w.dirty
    assert w.case_row["rev"] == db.rev(cid) and getattr(w, "_live_noticed", None) is None
    assert "Makroskopski opis" in w.statusBar().currentMessage()
    assert w.save("draft")                                  # no conflict: both changes are kept
    row = db.get(cid)
    assert row["answers"][gid] == "NOV OPIS" and row["answers"]["pt"] == "pT2"


def test_c5_when_the_user_edited_the_gross_text_too_nothing_is_written_and_the_conflict_stays(window, db, protocols):
    from sinoptik.ui import live as live_ui
    u = _users(db)
    p = protocols[PROTO]
    gid = _gross_id(p)
    meta = {"case_number": "591/26", "patient_id": "P-5"}
    cid = db.save(None, meta, p, dict(BREAST), "nacrt", "draft", user=u["pat"])
    w = window(db, u["pat"])
    w.open_case(cid)
    w._drop_lock()
    w.answers[gid] = "MOJ OPIS"
    w.dirty = True
    c = db.get(cid)
    db.save(cid, meta, p, {**c["answers"], gid: "TREĆI"}, "x", "draft", user=u["admin"], expected_rev=c["rev"])
    live_ui._open_case(w, set())
    assert w.answers[gid] == "MOJ OPIS" and w._live_noticed[0] == db.rev(cid)     # the notice, not a take-over
    assert db.get(cid)["answers"][gid] == "TREĆI"
    w._save_conflict = lambda *a: w.asked.append("sukob")
    assert not w.save("draft") and "sukob" in w.asked
    assert db.get(cid)["answers"][gid] == "TREĆI"

