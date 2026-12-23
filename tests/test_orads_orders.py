"""O-RADS orders to pathology (v0.143.0, plan step 8, O-RADS half): from a saved O-RADS report a biopsy of the ovary /
adnexa (received at Histolab) or the cyst fluid / ascites (received at the Citologija bench). Numbers GIN-nnnn/yy on
the Ginekolog workplace and IMG-nnnn/yy (the imaging centre's series, counted together) for the radiologist; stages,
the reception with the technician's password and the PH number, cancel and undo with a reason, „Hitno”, the log, the
paper; the case answering the order may have only the templates the order allows; the signed report comes back with
a short result line (the case's diagnosis line). One source in order_sources. No names, no MKB, no risk."""
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import hitno as H  # noqa: E402
from sinoptik import imaging_orders as IO  # noqa: E402
from sinoptik import orads as O  # noqa: E402
from sinoptik import orads_orders as R  # noqa: E402
from sinoptik import order_links as L  # noqa: E402
from sinoptik import order_sources as OS  # noqa: E402
from sinoptik.auth import PERMISSIONS, UI_OPTIONS  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PW = "lozinka12345"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture
def db(tmp_path, protocols):
    d = CaseDB(tmp_path / "oro.db", protocols)
    yield d
    d.conn.close()


def users(db):
    u = db.users
    return {"admin": u.create("admin", "Ana Admin", "admin", PW, must_change=False),
            "gin": u.create("gin", "Gina Ginić", "gynecologist", PW, title="dr", must_change=False),
            "rad": u.create("rad", "Rada Radić", "radiologist", PW, title="dr", must_change=False),
            "pat": u.create("pat", "Petar Patolog", "pathologist", PW, title="dr", must_change=False),
            "res": u.create("res", "Sava Specijalizant", "resident", PW, title="dr", must_change=False),
            "cyto": u.create("cyto", "Tea Citolog", "technician", PW, must_change=False, lab="cyto"),
            "histo": u.create("histo", "Hana Histolab", "technician", PW, must_change=False, lab="histo")}


def saved_report(db, user, mri=False):
    r = O.blank("104242", "2026-12-10", user.username, kind=O.MR if mri else "us")
    if mri:
        r["answers"] = {"age": "58", "lmp": "01.2019", "contrast": "dce", "adequacy": "adequate"}
        x = O.new_lesion(1)
        x["values"] = {"side": "R", "mr_kind": "solid", "size_mm": "40"}
    else:
        r["answers"] = {"age": "58", "lmp": "01.2019", "technique": "tv", "adequacy": "adequate",
                        "ascites": "moderate", "peritoneal": "no"}
        x = O.new_lesion(1)
        x["values"] = {"side": "L", "kind": "multi_solid", "colour": "3", "size_mm": "64"}
        r["lab"] = [{"id": "ca125", "name": "CA-125", "unit": "U/mL", "value": "48", "high": 35}]
    r["lesions"] = [x]
    return O.OradsStore(db.conn).save(r, user)


def new_order(db, user, report=None, n=1, kind=R.BIOPSY, **answers):
    s = R.OradsOrderStore(db.conn)
    report = report or saved_report(db, user)
    o = s.new_for(report["id"], n, kind)
    o["answers"].update(answers)
    return s, report, o


def case(db, protocols, number, protocol, user=None):
    return db.save(None, {"case_number": number, "patient_id": "104242"}, protocols[protocol], {}, "tekst", "draft",
                   user=user)


# ---------------------------------------------------------------- numbers, fields, the source
def test_numbers_series_and_stage():
    assert R.number_text({"series": "GIN", "year": 2026, "seq": 42}) == "GIN-0042/26"
    assert R.number_text({"series": "IMG", "year": 2026, "seq": 7}) == "IMG-0007/26"
    assert R.parse_number(" gin 42/26 ") == ("GIN", 2026, 42) and R.parse_number("IMG-0007/26") == ("IMG", 2026, 7)
    assert R.parse_number("NM-0042/26") is None and R.parse_number("GIN-0/26") is None
    assert R.stage({}) == "ordered" and R.stage({"taken_at": "x"}) == "taken"
    assert R.stage({"status": "cancelled", "received_at": "y"}) == "cancelled"

    class U:
        def __init__(self, role):
            self.role = role
    assert R.series_for(U("gynecologist")) == "GIN" and R.series_for(U("radiologist")) == "IMG"
    assert R.series_for(U("admin"), gynecology=True) == "GIN" and R.series_for(U("admin")) == "IMG"


def test_one_registered_source_with_its_templates(protocols):
    s = OS.get(R.ORADS)
    assert s is not None and s.order_table == "orads_orders" and s.log_table == "orads_order_log"
    assert L.allowed_for_order(R.ORADS, {"kind": R.BIOPSY}) == {"nt_ovary_bx", "ovary_ft_perit"}
    assert L.allowed_for_order(R.ORADS, {"kind": R.FLUID}) == {"cy_serous", "cy_other_fluid"}
    assert {"ovary_ft_perit", "cy_serous", "cy_other_fluid"} <= set(protocols)
    assert "orads_orders" in H.tables() and OS.cyto_sources()["orads"].startswith("O-RADS")
    assert OS.table_labels()["orads_orders"] == "O-RADS uputi"
    assert R.suggested({"kind": R.FLUID, "answers": {"o_fluid": R.ASCITES}}) == "cy_serous"
    assert R.suggested({"kind": R.FLUID, "answers": {"o_fluid": R.CYST}}) == "cy_other_fluid"
    assert R.suggested({"kind": R.BIOPSY}) == "nt_ovary_bx"


def test_permissions():
    assert PERMISSIONS["orads_order"] == {"admin", "radiologist", "gynecologist"}
    assert UI_OPTIONS["orads_order"] == ("orads_order",)


def test_a_new_order_takes_the_lesion_and_the_clinical_line(db):
    u = users(db)
    _s, report, o = new_order(db, u["gin"])
    assert o["lesion"].startswith("Promena 1 – levo, ") and o["lesion"].endswith("O-RADS 5")
    clin = o["answers"]["o_clinical"]
    assert clin.startswith("promena 1, levo") and "postmenopauza" in clin and "CA-125 48 U/mL" in clin
    assert o["answers"]["o_procedure"] == R.PROCEDURES[0] and o["answers"]["o_fixative"] == R.FORMALIN
    asc = R.blank(report, None, R.FLUID)
    assert asc["answers"]["o_fluid"] == R.ASCITES and "ukupno" in asc["answers"]["o_clinical"]
    assert "ascites" in asc["answers"]["o_clinical"]
    cyst = R.blank(report, 1, R.FLUID)
    assert cyst["answers"]["o_fluid"] == R.CYST


def test_missing_fields():
    gaps = dict(R.order_missing({"kind": R.BIOPSY, "answers": {}}))
    assert {"patient_id", "report_id", "lesion_n", "o_procedure", "o_guidance", "o_fixative"} <= set(gaps)
    gaps = dict(R.order_missing({"kind": R.FLUID, "patient_id": "1", "report_id": 1, "answers": {"o_fluid": R.CYST}}))
    assert set(gaps) == {"lesion_n"}
    assert not R.order_missing({"kind": R.FLUID, "patient_id": "1", "report_id": 1,
                                "answers": {"o_fluid": R.ASCITES}})
    bad = {"kind": R.FLUID, "patient_id": "1", "report_id": 1, "answers": {"o_fluid": R.ASCITES},
           "taken_at": "2026-12-10T10:00:00", "formalin_at": "2026-12-10T09:00:00"}
    assert "formalin_at" in dict(R.order_missing(bad))


# ---------------------------------------------------------------- saving and numbering
def test_gin_and_img_numbers_and_who_may_order(db):
    u = users(db)
    s, report, o = new_order(db, u["gin"])
    with pytest.raises(R.OrderError):
        s.save(o, u["res"])                                            # residents: no access
    with pytest.raises(R.OrderError):
        s.save(o, u["pat"])
    first = s.save(o, u["gin"])
    assert first["number"].startswith("GIN-0001/") and first["stage"] == "ordered" and first["series"] == "GIN"
    second = s.save(R.blank(report, None, R.FLUID), u["gin"])
    assert second["number"].startswith("GIN-0002/") and second["lesion_n"] is None
    rad = s.save(R.blank(report, 1, R.BIOPSY), u["rad"])
    assert rad["number"].startswith("IMG-0001/")
    adm = s.save(R.blank(report, 1, R.BIOPSY), u["admin"], series="GIN")
    assert adm["number"].startswith("GIN-0003/")
    assert [x["action"] for x in s.log(first["id"])] == ["created"]
    assert [x["number"] for x in s.of_report(report["id"])] == [first["number"], second["number"], rad["number"],
                                                                 adm["number"]]


def test_the_img_series_is_shared_with_the_imaging_centre(db):
    u = users(db)
    s, report, o = new_order(db, u["rad"])
    a = s.save(o, u["rad"])
    assert a["number"].startswith("IMG-0001/")
    IO.OrderStore(db.conn)                                             # the imaging centre's tables
    year = a["year"]
    assert IO.next_seq(db.conn, year) == 2                             # the imaging centre goes on from IMG-0002
    db.conn.execute("INSERT INTO imaging_orders (year, seq, patient_id, report_id, finding_n, side, status, data, "
                    "version) VALUES (?,?,?,?,?,?,'open','{}',1)", (year, 2, "104242", 1, 1, "R"))
    db.conn.commit()
    b = s.save(R.blank(report, 1, R.BIOPSY), u["rad"])
    assert b["number"].startswith("IMG-0003/")
    assert IO.img_taken_elsewhere(db.conn, year, 2, "orads_orders")
    assert IO.img_taken_elsewhere(db.conn, year, 3, "imaging_orders")
    assert not IO.img_taken_elsewhere(db.conn, year, 9, "imaging_orders")


def test_mri_report_orders_only_by_the_radiologist(db):
    u = users(db)
    mri = saved_report(db, u["rad"], mri=True)
    s = R.OradsOrderStore(db.conn)
    o = s.new_for(mri["id"], 1, R.BIOPSY)
    assert o["lesion"].startswith("Promena 1 – desno") and o["modality"] == O.MR
    with pytest.raises(R.OrderError):
        s.save(o, u["gin"])
    assert s.save(o, u["rad"])["modality"] == O.MR


def test_change_conflict_wrong_patient_and_kind(db):
    u = users(db)
    s, report, o = new_order(db, u["gin"])
    saved = s.save(o, u["gin"])
    taken = s.save(dict(saved, taken_at="2026-12-10T09:00:00", formalin_at="2026-12-10T09:05:00"), u["gin"])
    assert taken["stage"] == "taken" and taken["version"] == 2
    with pytest.raises(R.OrderConflict):
        s.save(saved, u["gin"])                                        # an old version
    with pytest.raises(R.OrderError):
        s.save(dict(taken, kind=R.FLUID, answers={"o_fluid": R.ASCITES}), u["gin"])
    with pytest.raises(R.OrderError):
        s.save(dict(R.blank(report, 1), patient_id="5"), u["gin"])
    assert OS.get(R.ORADS).fixation(taken) == {"removed_at": "2026-12-10T09:00:00",
                                              "formalin_in": "2026-12-10T09:05:00"}
    assert OS.get(R.ORADS).fixation(dict(taken, kind=R.FLUID)) is None


def test_hitno_only_by_a_pathologist_or_admin(db):
    u = users(db)
    s, report, o = new_order(db, u["gin"])
    with pytest.raises(R.OrderError):
        s.save(o, u["gin"], hitno=True)
    a = s.save(o, u["gin"])
    b = s.save(R.blank(report, None, R.FLUID), u["gin"])
    with pytest.raises(R.OrderError):
        s.set_hitno(b["id"], u["gin"], True)
    assert s.set_hitno(b["id"], u["pat"], True) and not s.set_hitno(b["id"], u["pat"], True)
    assert [x["id"] for x in s.waiting()][0] == b["id"]                # urgent first
    assert R.stage_line(s.get(b["id"])).startswith("HITNO · GIN-0002/")
    assert [x["action"] for x in s.log(b["id"])][-1] == H.ON_ACTION and a["id"] != b["id"]


# ---------------------------------------------------------------- the reception
def test_histolab_receives_the_biopsy_with_the_ph_number(db, protocols):
    u = users(db)
    s, _r, o = new_order(db, u["gin"])
    a = s.save(o, u["gin"])
    with pytest.raises(R.OrderError):
        s.receive(a["id"], db.users, "histo", PW, 2, case_number="")          # the PH number is required
    with pytest.raises(R.OrderError):
        s.receive(a["id"], db.users, "histo", "kriva", 2, case_number="1201/26")
    got = s.receive(a["id"], db.users, "histo", PW, 3, "dva cilindra i fragment", "1201/26")
    assert got["stage"] == "received" and got["received_by"] == "histo" and got["received_count"] == 3
    assert L.case_of(db.conn, R.ORADS, a["id"])["case_number"] == "1201/26"
    with pytest.raises(R.OrderError):
        s.receive(a["id"], db.users, "histo", PW, 3, case_number="1201/26")   # already received
    with pytest.raises(Exception):
        case(db, protocols, "1201/26", "cy_serous")                           # not a template the order allows
    c = case(db, protocols, "1201/26", "ovary_ft_perit")
    assert L.links_of_case(db.conn, c)[0]["source"] == R.ORADS


def test_only_the_cytology_bench_receives_the_fluid_and_it_gets_a_card(db):
    u = users(db)
    s, report, _o = new_order(db, u["gin"])
    f = s.save(R.blank(report, None, R.FLUID), u["gin"])
    with pytest.raises(R.OrderError):
        s.receive(f["id"], db.users, "histo", PW, 1, case_number="1301/26")   # Histolab does not take the fluid
    b = s.save(R.blank(report, 1, R.BIOPSY), u["gin"])
    with pytest.raises(R.OrderError):
        s.receive(b["id"], db.users, "cyto", PW, 1, case_number="1302/26")    # the cytology bench: no biopsy
    s.receive(f["id"], db.users, "cyto", PW, 1, "500 ml", "1301/26")
    card = db.conn.execute("SELECT * FROM lab_orders WHERE case_number='1301/26'").fetchone()
    assert card is not None and card["lab"] == "cyto" and f["number"] in card["request"]
    assert "ascites" in card["request"] and "O-RADS" in card["request"]
    assert [x["kind"] for x in s.waiting()] == [R.BIOPSY] and s.waiting((R.FLUID,)) == []


def test_cancel_and_undo_receive(db):
    u = users(db)
    s, _r, o = new_order(db, u["gin"])
    a = s.save(o, u["gin"])
    with pytest.raises(R.OrderError):
        s.cancel(a["id"], u["gin"], " ")
    c = s.cancel(a["id"], u["gin"], "pacijentkinja odustala")
    assert c["stage"] == "cancelled" and c["cancel_reason"] == "pacijentkinja odustala"
    with pytest.raises(R.OrderError):
        s.receive(a["id"], db.users, "histo", PW, 1, case_number="1401/26")
    b = s.save(R.blank(s.reports.get(a["report_id"]), 1), u["gin"])
    s.receive(b["id"], db.users, "histo", PW, 1, case_number="1402/26")
    with pytest.raises(R.OrderError):
        s.cancel(b["id"], u["gin"], "kasno")
    with pytest.raises(R.OrderError):
        s.undo_receive(b["id"], u["gin"], "greška")
    back = s.undo_receive(b["id"], u["admin"], "pogrešna uputnica")
    assert back["stage"] == "ordered" and L.case_of(db.conn, R.ORADS, b["id"]) is None
    assert [x["action"] for x in s.log(b["id"])][:3] == ["created", "received", "linked"]


# ---------------------------------------------------------------- the case and the result back
def test_new_case_from_the_order_and_the_signed_result_line(db, protocols):
    u = users(db)
    s, report, _o = new_order(db, u["gin"])
    a = s.save(R.blank(report, None, R.FLUID), u["gin"])
    s.receive(a["id"], db.users, "cyto", PW, 1, case_number="1501/26")
    start = L.order_start(db.conn, s.get(a["id"]), R.ORADS)
    assert start["protocol"] == "cy_serous" and start["case_number"] == "1501/26"
    assert start["answers"]["clinical_data"].startswith(f"Uputnica {a['number']}: ")
    assert R.result_line(db.conn, a["id"], protocols) == ""                    # nothing before signing
    cid = case(db, protocols, "1501/26", "cy_serous")
    assert R.result_line(db.conn, a["id"], protocols) == ""
    db.conn.execute("UPDATE cases SET status='final', finalized_at='2026-12-11T10:00:00', report_text='tekst', "
                    "answers=? WHERE id=?", (json.dumps({"category": "mal"}), cid))
    db.conn.commit()
    line = R.result_line(db.conn, a["id"], protocols)
    assert line.startswith("PH 1501/26: ") and len(line) <= len("PH 1501/26: ") + R.RESULT_MAX
    assert R.results_of_report(db.conn, report["id"], protocols) == {None: [line]}
    assert L.signed_report(db.conn, R.ORADS, a["id"])["state"] == "final"


def test_paper_lines_and_sticker(db):
    u = users(db)
    s, report, o = new_order(db, u["gin"], o_cores=3, o_needle="18 G")
    a = s.save(dict(o, taken_at="2026-12-10T09:00:00"), u["gin"])
    lines = R.order_lines(a, {"gin": "dr Gina Ginić"})
    text = "\n".join(lines)
    assert lines[0].startswith("O-RADS → Patologija (Histolab)") and a["number"] in lines[0]
    assert "ID pacijenta: 104242" in text and "dr Gina Ginić, ginekologija" in text
    assert "Iglena biopsija (core), navođenje: transvaginalni ultrazvuk, igla 18 G, 3 uzoraka" in text
    assert "Šablon patologije: šablon „Jajnik – biopsija”" in text and "Klinički podaci: promena 1" in text
    assert "%" not in text.replace("10 % puferisani", "") and "MKB" not in text
    f = s.save(R.blank(report, None, R.FLUID), u["rad"])
    ftext = "\n".join(R.order_lines(f, {}))
    assert "Patologija (citologija)" in ftext and "Tečnost: ascites" in ftext and "radiologija" in ftext
    assert R.label_lines(a)[0] == "ID 104242 · promena 1 · biopsija"        # RO5: the number is in the bar code
    assert R.label_lines(f)[0] == "ID 104242 · ascites"
