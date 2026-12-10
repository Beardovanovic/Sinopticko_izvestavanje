"""v0.34: the laboratory's register and its rules, without Qt (sinoptik/lab.py with sinoptik/db.py, sinoptik/auth.py).

Covers the schema (7 in v0.34, 8 since v0.38) and the upgrade from v0.33 (R6), the levels and laboratories of the accounts (R1), the offer of
both laboratories and the list of antibodies (R2, R15), what an order needs (R10), proposals and who decides
about them (R9, R11), two computers on one register (R12), the exceptional paths (R13), a corrected case (R14),
the texts of the board and the strip (R3, R4), the board itself (R17), the reading calls, the register and its
Excel export (R6) and the paper order (R5)."""
from datetime import date, datetime, time, timedelta

import pytest

import lab_support as S
from sinoptik import lab as L
from sinoptik.auth import PERMISSIONS, AuthError
from sinoptik.db import SCHEMA_VERSION, CaseDB, organ_name
from sinoptik.engine import load_all

LAB_TABLES = {"lab_services", "lab_antibodies", "lab_orders", "lab_order_antibodies", "lab_log",
              "lab_sendout_lists"}
# R2, in this order, Imunolab first – with the kind of each (R10)
NINE = [
    ("imuno", "Imunohistohemija", "antibodies"),
    ("imuno", "Kalup(i) na uvid", "plain"),
    ("imuno", "Prekalupljivanje", "plain"),
    ("histo", "Kalup(i) na uvid", "plain"),
    ("histo", "Prekalupljivanje", "plain"),
    ("histo", "Dodatno sečenje – nastaviti niz", "plain"),
    ("histo", "Dodatno sečenje – n nivoa (dubine na po 50 µm)", "levels"),
    ("histo", "Doneti rezervu nnnn/yy na uvid", "reserve"),
    ("histo", "Doneti rezervu nnnn/yy i spremiti kasetice", "reserve"),
]
# v0.38: each laboratory also has „Spoljna laboratorija”, last in its part of the doctor's menu
OFFER = NINE[:3] + [("imuno", "Spoljna laboratorija", "sendout")] + NINE[3:] + [("histo", "Spoljna laboratorija",
                                                                                 "sendout")]
H_VIEW = ("histo", S.BLOCK_VIEW)
I_VIEW = ("imuno", S.BLOCK_VIEW)
NATURAL = ["CD3", "CD10", "CD20", "CD56", "CK7", "CK20", "DOG1", "ER", "HER2", "Ki-67", "p40", "p63", "PR", "S100",
           "SOX10", "TTF-1"]


# ---------------------------------------------------------------- fixtures and helpers
@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("lab") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    db.conn.close()


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """Every stamp of the register one second after the previous one, starting today at 08:00 – distinct and
    deterministic (two cards taken "at the same time" still differ, which the seen-checks of R12 rely on)."""
    t = {"now": datetime.combine(date.today(), time(8, 0))}

    def now():
        t["now"] += timedelta(seconds=1)
        return t["now"].isoformat(timespec="seconds")
    monkeypatch.setattr(L, "_now", now)
    return t


@pytest.fixture
def second(lab, protocols):
    """A second computer on the same database file: (db2, its users)."""
    db, _u = lab
    db2 = CaseDB(db.path, protocols)
    yield db2, {n: db2.users.get(n) for n, *_ in S.ACCOUNTS}
    db2.conn.close()


# an antibody as it is added: nothing known about its reagent yet (v0.38)
NO_STOCK_DATA = {"low": 0, "clone": None, "maker": None, "lot": None, "expires": None,
                 "whole_ul": None, "pct_third": None, "pct_two_thirds": None}     # + antibody usage


def _state(db) -> tuple:
    """Everything a refused call must leave as it was: all orders with their antibodies, and the stamp."""
    return db.lab._rows("SELECT * FROM lab_orders ORDER BY id"), db.lab.stamp()


def _ihc(db, u, user=None, names=("ER", "PR"), case=None, block="A1", **kw):
    ab = S.antibodies(db) or S.add_antibodies(db, u["imu"])
    return S.order(db, user or u["pat"], S.IHC, case, block=block, antibodies=[ab[n] for n in names], **kw)


def _ids(cards) -> list:
    return [o["id"] for o in cards]


def _service_id(db, key, active_only=True):
    return {(s["lab"], s["name"]): s["id"] for s in db.lab.services(active_only=active_only)}[key]


def _make_user(db, name, role, lab=None):
    return db.users.create(name, f"{name.title()} Drugi", role, S.PASSWORD, title="dr", must_change=False, lab=lab)


# ---------------------------------------------------------------- R6: the schema (8 since v0.38)
def test_new_database_is_schema_8_with_the_lab_tables(lab):
    db, _u = lab
    assert SCHEMA_VERSION >= 8
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert LAB_TABLES <= tables
    assert "lab" in {r[1] for r in db.conn.execute("PRAGMA table_info(users)")}


def test_new_database_offers_the_nine_analyses_and_the_send_outs_in_order(lab):
    db, _u = lab
    assert [(s["lab"], s["name"], s["kind"]) for s in db.lab.services()] == OFFER
    assert list(L.SEED_SERVICES) == NINE and len(OFFER) == 11
    assert all(s["active"] for s in db.lab.services())
    assert [s["name"] for s in db.lab.services("imuno")] == [n for lb, n, _k in OFFER if lb == "imuno"]
    assert [s["name"] for s in db.lab.services("histo")] == [n for lb, n, _k in OFFER if lb == "histo"]
    assert db.lab.services("both") == db.lab.services() == db.lab.services(None)
    # the two analyses both laboratories do are two items of the doctor's menu
    labels = [L.service_label(s) for s in db.lab.services()]
    assert "Imunolab · Kalup(i) na uvid" in labels and "Histolab · Kalup(i) na uvid" in labels
    assert "Imunolab · Prekalupljivanje" in labels and "Histolab · Prekalupljivanje" in labels


def _as_v033(db):
    """Puts the open database back into the layout of v0.33 (schema 6: no lab_* tables, no users.lab)."""
    db.conn.execute("DELETE FROM users WHERE role='technician'")          # the level did not exist yet
    for t in ("lab_order_antibodies", "lab_orders", "lab_antibodies", "lab_services", "lab_log"):
        db.conn.execute(f"DROP TABLE {t}")
    try:
        db.conn.execute("ALTER TABLE users DROP COLUMN lab")
    except Exception:  # noqa: BLE001 - SQLite older than 3.35: an empty column is the same for the upgrade
        db.conn.execute("UPDATE users SET lab = NULL")
    db.conn.execute("PRAGMA user_version = 6")
    db.conn.commit()


def test_database_from_v033_is_upgraded_to_schema_8(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols, name="old.db")
    case = S.new_case(db, u["pat"], "1234/26", "0012345", "pat")
    _as_v033(db)
    db.conn.close()
    assert not list(tmp_path.glob(f"old_pre-v{SCHEMA_VERSION}_*.db"))
    db = CaseDB(tmp_path / "old.db", protocols)
    try:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert LAB_TABLES <= {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert [(s["lab"], s["name"], s["kind"]) for s in db.lab.services()] == OFFER
        assert list(tmp_path.glob(f"old_pre-v{SCHEMA_VERSION}_*.db"))   # a copy stands beside it
        pat = db.users.get("pat")
        assert (pat.display, pat.role, pat.lab) == ("dr Petar Petrović", "pathologist", "")
        assert db.users.authenticate("admin", S.PASSWORD).role == "admin"
        assert {x.username for x in db.users.all()} == {"admin", "pat", "pat2", "rez"}
        row = db.get(case["case_id"])
        assert (row["case_number"], row["patient_id"], row["assigned_to"]) == ("1234/26", "0012345", "pat")
        # the laboratory changes its offer ...
        admin = db.users.get("admin")
        db.lab.set_service_active(_service_id(db, ("histo", "Prekalupljivanje")), False, admin)
        db.lab.add_service("Bojenje po Gomoriju", "plain", "histo", admin)
    finally:
        db.conn.close()
    db = CaseDB(tmp_path / "old.db", protocols)                           # ... and it survives the next start
    try:
        everything = db.lab.services(active_only=False)
        assert len(everything) == 12                                      # nothing seeded twice
        assert [(s["lab"], s["name"]) for s in everything].count(("histo", "Prekalupljivanje")) == 1
        assert ("histo", "Prekalupljivanje") not in {(s["lab"], s["name"]) for s in db.lab.services()}
        assert ("histo", "Bojenje po Gomoriju") in {(s["lab"], s["name"]) for s in db.lab.services()}
    finally:
        db.conn.close()


def test_reopening_a_new_database_seeds_nothing_twice(lab, protocols):
    db, u = lab
    db.lab.set_service_active(_service_id(db, S.IHC), False, u["admin"])
    db2 = CaseDB(db.path, protocols)
    try:
        assert len(db2.lab.services(active_only=False)) == 11
        assert not any(s["name"] == "Imunohistohemija" for s in db2.lab.services())
    finally:
        db2.conn.close()


# ---------------------------------------------------------------- R1: levels and laboratories
def test_permission_table_of_the_lab_actions():
    assert PERMISSIONS["lab_order"] == {"admin", "pathologist"}
    assert PERMISSIONS["lab_propose"] == {"resident"}
    assert PERMISSIONS["lab_work"] == {"admin", "technician"}
    assert PERMISSIONS["lab_catalog"] == {"admin", "technician"}
    assert PERMISSIONS["lab_registry"] == {"admin"}


def test_lab_actions_of_every_account(lab):
    _db, u = lab
    lab_actions = ("lab_order", "lab_propose", "lab_work", "lab_catalog", "lab_registry")
    got = {name: {a for a in lab_actions if user.can(a)} for name, user in u.items()}
    assert got == {"admin": {"lab_order", "lab_work", "lab_catalog", "lab_registry"},
                   "pat": {"lab_order"}, "pat2": {"lab_order"}, "rez": {"lab_propose"},
                   "imu": {"lab_work", "lab_catalog"}, "his": {"lab_work", "lab_catalog"},
                   "oba": {"lab_work", "lab_catalog"}}


def test_technician_has_exactly_lab_work_and_lab_catalog(lab):
    _db, u = lab
    for name in ("imu", "his", "oba"):
        # v0.43: and the Makroskopski opis (only that) of any case, from the board; and the biopsies of the
        # imaging centre are accepted at the board
        assert {a for a in PERMISSIONS if u[name].can(a)} == {"lab_work", "lab_catalog", "gross", "gross_only",
                                                              "gross_any_case", "print_labels", "print",
                                                              "lab_paper", "external", "scanner_work", "lab_usage",
                                                              "imaging_receive",
                                                              "archive_view", "archive_work"}, name   # v0.60.1 Uputnica, v0.61.0 Spoljašnji materijal, v0.62 Skener, v0.64 usage


def test_user_labs_of_every_account(lab):
    _db, u = lab
    assert L.user_labs(u["admin"]) == ("imuno", "histo", "cyto")        # cytology bench (3 Dec 2026)
    assert L.user_labs(u["imu"]) == ("imuno",)
    assert L.user_labs(u["his"]) == ("histo",)
    assert L.user_labs(u["oba"]) == ("imuno", "histo")
    for name in ("pat", "pat2", "rez"):
        assert L.user_labs(u[name]) == (), name


def test_level_label_names_the_laboratory(lab):
    _db, u = lab
    assert u["imu"].level_label == "Laboratorijski tehničar (Imunolab)"
    assert u["his"].level_label == "Laboratorijski tehničar (Histolab)"
    assert u["oba"].level_label == "Laboratorijski tehničar (Imunolab i Histolab)"
    assert u["pat"].level_label == "Patolog" and u["admin"].level_label == "Administrator"
    assert u["rez"].level_label == "Lekar na specijalizaciji"


def test_technician_cannot_be_created_without_a_valid_laboratory(lab):
    db, _u = lab
    for bad in (None, "", "both_labs", "Imunolab"):
        with pytest.raises(AuthError):
            db.users.create("tech", "Tea Tehnić", "technician", S.PASSWORD, lab=bad)
        assert db.users.get("tech") is None
    for good in ("imuno", "histo", "both"):
        assert db.users.create(f"t_{good}", "Tea Tehnić", "technician", S.PASSWORD, lab=good).lab == good


def test_technician_cannot_be_updated_to_an_invalid_laboratory(lab):
    db, u = lab
    for bad in (None, "", "x"):
        with pytest.raises(AuthError):
            db.users.update(u["his"].id, lab=bad)
        assert db.users.get("his").lab == "histo"
    db.users.update(u["his"].id, lab="both")
    assert db.users.get("his").lab == "both" and L.user_labs(db.users.get("his")) == ("imuno", "histo")
    with pytest.raises(AuthError):                                     # a doctor made a technician needs one too
        db.users.update(u["pat2"].id, role="technician")
    assert db.users.get("pat2").role == "pathologist"
    db.users.update(u["pat2"].id, role="technician", lab="histo")
    assert (db.users.get("pat2").role, db.users.get("pat2").lab) == ("technician", "histo")


def test_a_doctor_never_has_a_laboratory(lab):
    db, u = lab
    for role in ("pathologist", "resident", "admin"):
        made = db.users.create(f"d_{role}", "Dana Doktor", role, S.PASSWORD, lab="imuno")
        assert made.lab == ""
        assert db.conn.execute("SELECT lab FROM users WHERE id=?", (made.id,)).fetchone()[0] is None
    db.users.update(u["pat"].id, lab="imuno")
    assert db.users.get("pat").lab == "" and L.user_labs(db.users.get("pat")) == ()


def test_technician_changed_into_a_pathologist_loses_the_laboratory(lab):
    db, u = lab
    db.users.update(u["imu"].id, role="pathologist")
    imu = db.users.get("imu")
    assert imu.role == "pathologist" and imu.lab == ""
    assert db.conn.execute("SELECT lab FROM users WHERE username='imu'").fetchone()[0] is None
    assert L.user_labs(imu) == ()


# ---------------------------------------------------------------- R15: analyses
def test_who_may_add_an_analysis_and_for_which_laboratory(lab):
    db, u = lab
    for name in ("pat", "pat2", "rez"):
        before = _state(db)
        with pytest.raises(L.LabError, match="nije dozvoljeno"):
            db.lab.add_service(f"Bojenje {name}", "plain", "histo", u[name])
        assert _state(db) == before
    with pytest.raises(L.LabError, match="svoju laboratoriju"):
        db.lab.add_service("Bojenje A", "plain", "histo", u["imu"])
    with pytest.raises(L.LabError, match="svoju laboratoriju"):
        db.lab.add_service("Bojenje A", "plain", "imuno", u["his"])
    a = db.lab.add_service("Bojenje A", "plain", "imuno", u["imu"])
    b = db.lab.add_service("Bojenje B", "plain", "histo", u["his"])
    c = db.lab.add_service("Bojenje C", "plain", "imuno", u["oba"])
    d = db.lab.add_service("Bojenje D", "plain", "histo", u["oba"])
    e = db.lab.add_service("Bojenje E", "plain", "imuno", u["admin"])
    f = db.lab.add_service("Bojenje F", "plain", "histo", u["admin"])
    assert [db.lab.service(i)["lab"] for i in (a, b, c, d, e, f)] == ["imuno", "histo"] * 3
    # the doctors see it in their menu at once
    assert {"Bojenje A", "Bojenje E"} <= {s["name"] for s in db.lab.services("imuno")}
    for bad in ("", "both", "Histolab"):
        with pytest.raises(L.LabError, match="laboratoriju"):
            db.lab.add_service("Bojenje G", "plain", bad, u["admin"])


def test_only_plain_levels_and_reserve_analyses_can_be_added(lab):
    db, u = lab
    for kind in ("plain", "levels", "reserve"):
        sid = db.lab.add_service(f"Nova {kind}", kind, "histo", u["his"])
        assert db.lab.service(sid)["kind"] == kind
    for kind in ("antibodies", "xyz", ""):
        before = _state(db)
        with pytest.raises(L.LabError, match="vrsta"):
            db.lab.add_service("Druga imunohistohemija", kind, "imuno", u["imu"])
        assert _state(db) == before


def test_doctors_menu_keeps_imunolab_first_for_added_analyses(lab):
    # R2 / Lab.services: everything, Imunolab first – also for an Imunolab analysis added after a Histolab one
    db, u = lab
    h = db.lab.add_service("Bojenje po Gomoriju", "plain", "histo", u["his"])
    i = db.lab.add_service("Bojenje na amiloid", "plain", "imuno", u["imu"])
    labs = [s["lab"] for s in db.lab.services()]
    assert labs == sorted(labs, key=lambda lb: lb != "imuno")                  # no Imunolab item after a Histolab one
    ids = _ids(db.lab.services())
    assert ids.index(i) < ids.index(_service_id(db, H_VIEW)) and ids[-1] == h
    assert _ids(db.lab.services(active_only=False)) == ids
    header = db.lab.registry()[0]
    assert header.index("Bojenje na amiloid") < header.index("Kalup(i) na uvid (Histolab)")


def test_analysis_name_is_tidied(lab):
    db, u = lab
    sid = db.lab.add_service("  Bojenje \t po   Gomoriju ", "plain", "histo", u["his"])
    assert db.lab.service(sid)["name"] == "Bojenje po Gomoriju"
    with pytest.raises(L.LabError, match="naziv"):
        db.lab.add_service("   ", "plain", "histo", u["his"])


def test_duplicate_analysis_refused_without_regard_to_letter_case(lab):
    db, u = lab
    for name in ("kalup(i) NA UVID", "  Kalup(i)   na uvid ", "DODATNO SEČENJE – NASTAVITI NIZ",
                 "dodatno sečenje – nastaviti niz", "Dodatno Sečenje – Nastaviti Niz"):
        before = _state(db)
        with pytest.raises(L.LabError, match="već ima analizu"):
            db.lab.add_service(name, "plain", "histo", u["his"])
        assert _state(db) == before
    db.lab.add_service("Bojenje žŠč", "plain", "histo", u["his"])
    with pytest.raises(L.LabError, match="već ima analizu"):
        db.lab.add_service("BOJENJE ŽšČ", "plain", "histo", u["his"])


def test_the_same_analysis_may_exist_once_in_each_laboratory(lab):
    db, u = lab
    sid = db.lab.add_service("Dodatno sečenje – nastaviti niz", "plain", "imuno", u["imu"])
    assert db.lab.service(sid)["lab"] == "imuno"
    names = [(s["lab"], s["name"]) for s in db.lab.services()]
    assert names.count(("imuno", "Dodatno sečenje – nastaviti niz")) == 1
    assert names.count(("histo", "Dodatno sečenje – nastaviti niz")) == 1


def test_analysis_removed_from_the_offer_and_put_back(lab):
    db, u = lab
    sid = _service_id(db, H_VIEW)
    for name in ("imu", "pat", "rez"):                      # another laboratory, or no lab_catalog
        before = _state(db)
        with pytest.raises(L.LabError):
            db.lab.set_service_active(sid, False, u[name])
        assert _state(db) == before
    with pytest.raises(L.LabError, match="drug[a-z]* laboratorij"):
        db.lab.set_service_active(sid, False, u["imu"])
    db.lab.set_service_active(sid, False, u["his"])
    assert sid not in _ids(db.lab.services()) and sid not in _ids(db.lab.services("histo"))
    assert sid in _ids(db.lab.services(active_only=False))
    assert db.lab.service(sid)["active"] == 0
    assert I_VIEW in S.services(db)                         # the other laboratory's one stays on offer
    # nobody can order what is not on offer
    with pytest.raises(L.LabError, match="nije u ponudi"):
        db.lab.check(sid, block="A1")
    with pytest.raises(L.LabError, match="nije u ponudi"):
        db.lab.create(case_number="5/26", service_id=sid, user=u["pat"], block="A1")
    db.lab.set_service_active(sid, True, u["oba"])
    assert sid in _ids(db.lab.services("histo"))


def test_duplicate_of_a_removed_analysis_points_to_put_it_back(lab):
    db, u = lab
    sid = _service_id(db, ("histo", "Prekalupljivanje"))
    db.lab.set_service_active(sid, False, u["his"])
    with pytest.raises(L.LabError) as e:
        db.lab.add_service("PREKALUPLJIVANJE", "plain", "histo", u["his"])
    assert "Vrati u ponudu" in str(e.value) and "uklonjen" in str(e.value)
    assert len(db.lab.services(active_only=False)) == 11


# ---------------------------------------------------------------- R15: antibodies
def test_who_keeps_the_list_of_antibodies(lab):
    db, u = lab
    ids = {name: db.lab.add_antibody(f"AB-{name}", u[name]) for name in ("imu", "oba", "admin")}
    assert len(set(ids.values())) == 3
    for name in ("his", "pat", "pat2", "rez"):
        before = _state(db)
        with pytest.raises(L.LabError):
            db.lab.add_antibody(f"AB-{name}", u[name])
        with pytest.raises(L.LabError):
            db.lab.add_antibody_names([f"AB-{name}"], u[name])
        with pytest.raises(L.LabError):
            db.lab.add_antibodies(f"AB-{name}", u[name])
        with pytest.raises(L.LabError):
            db.lab.set_available(ids["imu"], False, u[name])
        with pytest.raises(L.LabError):
            db.lab.set_antibody_active(ids["imu"], False, u[name])
        with pytest.raises(L.LabError):
            db.lab.rename_antibody(ids["imu"], "Novo", u[name])
        assert _state(db) == before
    with pytest.raises(L.LabError, match="Imunolab"):
        db.lab.add_antibody("AB-x", u["his"])


def test_antibodies_are_listed_in_natural_order(lab):
    db, u = lab
    S.add_antibodies(db, u["imu"])
    assert [a["name"] for a in db.lab.antibodies()] == NATURAL


def test_antibody_name_is_trimmed_and_limited_to_60_characters(lab):
    db, u = lab
    aid = db.lab.add_antibody("  Citokeratin   AE1/AE3 ", u["imu"])
    assert db.lab.antibodies()[0] == {"id": aid, "name": "Citokeratin AE1/AE3", "available": 1, "active": 1,
                                      **NO_STOCK_DATA}
    assert db.lab.add_antibody("X" * 60, u["imu"])
    before = _state(db)
    with pytest.raises(L.LabError, match="60"):
        db.lab.add_antibody("Y" * 61, u["imu"])
    with pytest.raises(L.LabError, match="naziv"):
        db.lab.add_antibody("   ", u["imu"])
    assert _state(db) == before


def test_duplicate_antibody_by_casefold_in_any_alphabet(lab):
    db, u = lab
    for first, again in (("ŠOX10", "šox10"), ("λ lanci", "Λ LANCI"), ("Ki-67", "KI-67"), ("Žž-1", "žŽ-1")):
        db.lab.add_antibody(first, u["imu"])
        before = _state(db)
        with pytest.raises(L.LabError, match="već na spisku"):
            db.lab.add_antibody(again, u["imu"])
        assert _state(db) == before
    assert len(db.lab.antibodies()) == 4


def test_removed_antibody_comes_back_under_its_old_name_and_available(lab):
    db, u = lab
    aid = db.lab.add_antibody("Ki-67", u["imu"])
    db.lab.set_available(aid, False, u["imu"])
    db.lab.set_antibody_active(aid, False, u["imu"])
    assert db.lab.antibodies() == []
    assert db.lab.add_antibody("KI-67", u["imu"]) == aid
    assert db.lab.antibodies() == [{"id": aid, "name": "Ki-67", "available": 1, "active": 1, **NO_STOCK_DATA}]
    # the same through a pasted list
    db.lab.set_available(aid, False, u["imu"])
    db.lab.set_antibody_active(aid, False, u["imu"])
    added, skipped = db.lab.add_antibodies("ki-67\nCD3", u["imu"])
    assert (added, skipped) == (["Ki-67", "CD3"], [])
    assert {a["name"]: (a["id"], a["available"]) for a in db.lab.antibodies()}["Ki-67"] == (aid, 1)


def test_rename_antibody_and_its_duplicate_rules(lab):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    db.lab.rename_antibody(ab["ER"], "  ER   (SP1) ", u["imu"])
    assert S.antibodies(db)["ER (SP1)"] == ab["ER"]
    db.lab.rename_antibody(ab["p40"], "P40", u["imu"])          # its own name in other letters: allowed
    assert "P40" in S.antibodies(db)
    db.lab.set_antibody_active(ab["DOG1"], False, u["imu"])
    before = _state(db)
    with pytest.raises(L.LabError, match="već na spisku"):
        db.lab.rename_antibody(ab["PR"], "her2", u["imu"])
    with pytest.raises(L.LabError, match="uklonjen"):
        db.lab.rename_antibody(ab["PR"], "dog1", u["imu"])
    with pytest.raises(L.LabError, match="60"):
        db.lab.rename_antibody(ab["PR"], "Z" * 61, u["imu"])
    with pytest.raises(L.LabError, match="naziv"):
        db.lab.rename_antibody(ab["PR"], " ", u["imu"])
    with pytest.raises(L.LabError, match="ne postoji"):
        db.lab.rename_antibody(99999, "Novo ime", u["imu"])
    assert _state(db) == before
    assert db.lab.conn.execute("SELECT detail FROM lab_log WHERE action='antitelo preimenovano' ORDER BY id"
                               ).fetchone()[0] == "ER → ER (SP1)"


def test_availability_and_removal_log_only_a_real_change(lab):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    stamp = db.lab.stamp()
    db.lab.set_available(ab["ER"], True, u["imu"])               # already available
    db.lab.set_antibody_active(ab["ER"], True, u["imu"])         # already on the list
    assert db.lab.stamp() == stamp
    db.lab.set_available(ab["ER"], False, u["imu"])
    assert db.lab.stamp() > stamp
    stamp = db.lab.stamp()
    db.lab.set_available(ab["ER"], False, u["oba"])
    assert db.lab.stamp() == stamp
    db.lab.set_antibody_active(ab["ER"], False, u["admin"])
    stamp = db.lab.stamp()
    db.lab.set_antibody_active(ab["ER"], False, u["imu"])
    assert db.lab.stamp() == stamp
    er = {a["name"]: a for a in db.lab.antibodies(active_only=False)}["ER"]
    assert (er["available"], er["active"]) == (0, 0)
    actions = [r[0] for r in db.conn.execute("SELECT action FROM lab_log WHERE detail='ER' ORDER BY id")]
    assert actions == ["antitelo dodato", "antitelo nije trenutno dostupno", "antitelo uklonjeno sa spiska"]


@pytest.mark.parametrize("text, names", [
    ("ER\nPR\nHER2", ["ER", "PR", "HER2"]),
    ("ER\r\nPR\r\n\r\nHER2\r\n", ["ER", "PR", "HER2"]),
    ("ER; PR ;HER2", ["ER", "PR", "HER2"]),
    ("ER\tPR\tHER2", ["ER", "PR", "HER2"]),
    ("ER, PR, HER2", ["ER", "PR", "HER2"]),                       # a single line with commas
    ("ER, PR\nHER2", ["ER, PR", "HER2"]),                         # several lines: commas belong to the names
    ("1. ER\n2) PR\n- CD3\n• CD20\n10. Ki-67", ["ER", "PR", "CD3", "CD20", "Ki-67"]),
    ("  Citokeratin    AE1/AE3  \n\n", ["Citokeratin AE1/AE3"]),
    ("1. ER, 2. PR, 3) HER2", ["ER", "PR", "HER2"]),
    ("ER, PR, HER2\r\n", ["ER", "PR", "HER2"]),                      # one line and its line ending
])
def test_pasted_list_of_antibodies(lab, text, names):
    db, u = lab
    added, skipped = db.lab.add_antibodies(text, u["imu"])
    assert (added, skipped) == (names, [])
    assert sorted(a["name"] for a in db.lab.antibodies()) == sorted(names)


def test_pasted_list_skips_listed_and_too_long_names(lab):
    db, u = lab
    S.add_antibodies(db, u["imu"], ["ER", "ŠOX10"])
    added, skipped = db.lab.add_antibodies("er\nšox10\nPR\n" + "L" * 61 + "\nPR\n", u["imu"])
    assert added == ["PR"] and skipped == ["er", "šox10", "L" * 61]
    assert [a["name"] for a in db.lab.antibodies()] == ["ER", "PR", "ŠOX10"]
    stamp = db.lab.stamp()
    assert db.lab.add_antibodies("", u["imu"]) == ([], []) and db.lab.stamp() == stamp


def test_check_antibody_names_states(lab):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"], ["ER", "PR"])
    db.lab.set_antibody_active(ab["PR"], False, u["imu"])
    got = db.lab.check_antibody_names(["  er ", "pr", "CD3", "cd3", "", "  ", "M" * 61, "Ž" * 60])
    assert got == [("er", "listed"), ("pr", "removed"), ("CD3", "new"), ("M" * 61, "long"), ("Ž" * 60, "new")]
    stamp = db.lab.stamp()
    assert db.lab.check_antibody_names(["X"]) == [("X", "new")] and db.lab.stamp() == stamp     # only a preview


# ---------------------------------------------------------------- R10: what an order needs
def test_order_needs_a_ph_number(lab):
    db, u = lab
    before = _state(db)
    for number in ("", "   "):
        case = {"case_id": None, "case_number": number, "patient_id": "", "organ": "", "pathologist": "",
                "pathologist_user": None}
        with pytest.raises(L.LabError, match="PH broj"):
            S.order(db, u["pat"], H_VIEW, case, block="A1")
    assert _state(db) == before


def test_plain_analysis_needs_a_block(lab):
    db, u = lab
    before = _state(db)
    with pytest.raises(L.LabError, match="kalup"):
        S.order(db, u["pat"], H_VIEW, block="  ")
    assert _state(db) == before
    o = db.lab.get(S.order(db, u["pat"], H_VIEW, block="  A  1 ", levels=5, reserve="1/26"))
    assert (o["block"], o["levels"], o["reserve"], o["kind"], o["lab"]) == ("A 1", None, None, "plain", "histo")


def test_antibody_order_refusals(lab):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    db.lab.set_available(ab["HER2"], False, u["imu"])
    db.lab.set_antibody_active(ab["DOG1"], False, u["imu"])
    many = db.lab.add_antibody_names([f"M-{i}" for i in range(1, 101)], u["imu"])[0]
    assert len(many) == 100
    ids = S.antibodies(db)
    hundred_one = [ids[n] for n in many] + [ids["ER"]]
    cases = [([], "bar jedno"), (hundred_one, "100"), ([ab["ER"], ab["PR"], ab["ER"]], "dva puta"),
             ([ab["ER"], ab["HER2"]], "nije dostupno"), ([ab["DOG1"]], "nije na spisku"), ([99999], "nije na spisku")]
    before = _state(db)
    for picked, phrase in cases:
        with pytest.raises(L.LabError, match=phrase):
            S.order(db, u["pat"], S.IHC, block="A1", antibodies=picked)
        with pytest.raises(L.LabError, match=phrase):
            db.lab.check(_service_id(db, S.IHC), block="A1", antibodies=picked)
    with pytest.raises(L.LabError, match="kalup"):
        S.order(db, u["pat"], S.IHC, block="", antibodies=[ab["ER"]])
    assert _state(db) == before
    oid = S.order(db, u["pat"], S.IHC, block="A1", antibodies=[ids[n] for n in many])     # 100 is allowed
    assert len(db.lab.get(oid)["antibodies"]) == 100


def test_levels_order_needs_a_whole_number_from_1_to_50(lab):
    db, u = lab
    before = _state(db)
    for bad, phrase in ((0, "od 1 do 50"), (51, "od 1 do 50"), (-3, "od 1 do 50"), (None, "broj nivoa"),
                        ("", "broj nivoa"), ("tri", "broj nivoa"), ("2.5", "broj nivoa")):
        with pytest.raises(L.LabError, match=phrase):
            S.order(db, u["pat"], S.LEVELS, block="B2", levels=bad)
    with pytest.raises(L.LabError, match="kalup"):
        S.order(db, u["pat"], S.LEVELS, block="", levels=3)
    assert _state(db) == before
    assert [db.lab.get(S.order(db, u["pat"], S.LEVELS, block="B2", levels=n))["levels"] for n in (1, 50, "7")] \
        == [1, 50, 7]


def test_reserve_order_needs_the_case_number_and_no_block(lab):
    db, u = lab
    before = _state(db)
    with pytest.raises(L.LabError, match="rezerva"):
        S.order(db, u["pat"], S.RESERVE, reserve="  ")
    assert _state(db) == before
    o = db.lab.get(S.order(db, u["pat"], S.RESERVE, reserve=" 0977/25 ", levels=4))
    assert (o["reserve"], o["levels"], o["kind"]) == ("0977/25", None, "reserve")


def test_analysis_that_left_the_offer_cannot_be_ordered(lab):
    db, u = lab
    sid = _service_id(db, S.LEVELS)
    db.lab.set_service_active(sid, False, u["his"])
    before = _state(db)
    with pytest.raises(L.LabError, match="nije u ponudi"):
        db.lab.create(case_number="5/26", service_id=sid, user=u["pat"], block="A1", levels=2)
    with pytest.raises(L.LabError, match="nije u ponudi"):
        db.lab.check(sid, block="A1", levels=2)
    with pytest.raises(L.LabError, match="nije u ponudi"):
        db.lab.create(case_number="5/26", service_id=99999, user=u["pat"], block="A1")
    assert _state(db) == before


@pytest.mark.parametrize("n, text", [(1, "1 nivo"), (2, "2 nivoa"), (3, "3 nivoa"), (5, "5 nivoa"),
                                     (11, "11 nivoa"), (21, "21 nivo"), (22, "22 nivoa"), (31, "31 nivo"),
                                     (50, "50 nivoa")])
def test_analysis_text_of_levels(n, text):
    order = {"service": "Dodatno sečenje – n nivoa (dubine na po 50 µm)", "kind": "levels", "levels": n}
    assert L.analysis_text(order) == f"Dodatno sečenje – {text} (dubine na po 50 µm)"


def test_analysis_text_forms(lab):
    db, u = lab
    assert L.analysis_text(db.lab.get(S.order(db, u["pat"], S.LEVELS, block="A", levels=3))) \
        == "Dodatno sečenje – 3 nivoa (dubine na po 50 µm)"
    assert L.analysis_text(db.lab.get(S.order(db, u["pat"], S.RESERVE, reserve="0977/25"))) \
        == "Doneti rezervu 0977/25 na uvid"
    assert L.analysis_text(db.lab.get(S.order(db, u["pat"], ("histo", "Doneti rezervu nnnn/yy i spremiti kasetice"),
                                              reserve="12/26"))) == "Doneti rezervu 12/26 i spremiti kasetice"
    ihc = db.lab.get(_ihc(db, u))
    assert L.analysis_text(ihc) == "Imunohistohemija: 1. ER, 2. PR"
    assert L.analysis_text(ihc, antibodies=False) == "Imunohistohemija"
    assert L.analysis_text(db.lab.get(S.order(db, u["pat"], H_VIEW, block="A"))) == "Kalup(i) na uvid"
    # a name added by the laboratory without the placeholder gets what was entered after a colon
    sid = db.lab.add_service("Serijski rezovi", "levels", "histo", u["his"])
    o = db.lab.get(db.lab.create(case_number="5/26", service_id=sid, user=u["pat"], block="A", levels=2))
    assert L.analysis_text(o) == "Serijski rezovi: 2 nivoa"


def test_order_keeps_its_copies_when_an_antibody_is_renamed_or_removed(lab):
    db, u = lab
    oid = _ihc(db, u, names=("ER", "PR", "HER2"))
    ab = S.antibodies(db)
    db.lab.rename_antibody(ab["ER"], "Estrogenski receptor", u["imu"])
    db.lab.set_antibody_active(ab["PR"], False, u["imu"])
    o = db.lab.get(oid)
    assert [(a["n"], a["name"]) for a in o["antibodies"]] == [(1, "ER"), (2, "PR"), (3, "HER2")]
    assert L.analysis_text(o) == "Imunohistohemija: 1. ER, 2. PR, 3. HER2"
    # and its own copy of the case
    assert (o["case_number"], o["patient_id"], o["organ"], o["pathologist"]) == ("77/26", "0099", "Dojka",
                                                                                 "dr Petar Petrović")


# ---------------------------------------------------------------- R2: which laboratory sees what
def test_order_goes_to_the_laboratory_of_its_analysis(lab):
    db, u = lab
    got = {key: db.lab.get(S.order(db, u["pat"], key, block="A", reserve="1/26", levels=2))["lab"]
           for key in (I_VIEW, H_VIEW, ("imuno", "Prekalupljivanje"), ("histo", "Prekalupljivanje"), S.LEVELS,
                       S.RESERVE)}
    assert got == {I_VIEW: "imuno", H_VIEW: "histo", ("imuno", "Prekalupljivanje"): "imuno",
                   ("histo", "Prekalupljivanje"): "histo", S.LEVELS: "histo", S.RESERVE: "histo"}
    assert db.lab.get(_ihc(db, u))["lab"] == "imuno"


def test_board_of_each_laboratory_shows_exactly_its_cards(lab):
    db, u = lab
    i_view = S.order(db, u["pat"], I_VIEW, block="A")
    h_view = S.order(db, u["pat"], H_VIEW, block="A")
    ihc = _ihc(db, u)
    lev = S.order(db, u["pat"], S.LEVELS, block="B", levels=3)
    assert _ids(db.lab.board("imuno")["ordered"]) == [i_view, ihc]
    assert _ids(db.lab.board("histo")["ordered"]) == [h_view, lev]
    assert _ids(db.lab.board("both")["ordered"]) == [i_view, h_view, ihc, lev]
    db.lab.take(i_view, u["imu"])
    db.lab.take(h_view, u["his"])
    imuno, histo = db.lab.board("imuno"), db.lab.board("histo")
    assert _ids(imuno["working"]) == [i_view] and _ids(imuno["ordered"]) == [ihc]
    assert _ids(histo["working"]) == [h_view] and _ids(histo["ordered"]) == [lev]
    db.lab.finish(i_view, u["imu"])
    db.lab.finish(h_view, u["his"])
    assert _ids(db.lab.board("imuno")["done"]) == [i_view]
    assert _ids(db.lab.board("histo")["done"]) == [h_view]
    assert set(_ids(db.lab.board("both")["done"])) == {i_view, h_view}


def test_technician_of_the_other_laboratory_cannot_take_or_finish(lab):
    db, u = lab
    i_view = S.order(db, u["pat"], I_VIEW, block="A")
    h_view = S.order(db, u["pat"], H_VIEW, block="A")
    for oid, stranger in ((i_view, "his"), (h_view, "imu")):
        before = _state(db)
        with pytest.raises(L.LabError, match="drug[a-z]* laboratorij"):
            db.lab.take(oid, u[stranger])
        assert _state(db) == before
    db.lab.take(i_view, u["imu"])
    db.lab.take(h_view, u["his"])
    for oid, stranger in ((i_view, "his"), (h_view, "imu")):
        before = _state(db)
        for act in (lambda: db.lab.finish(oid, u[stranger]), lambda: db.lab.give_back(oid, u[stranger]),
                    lambda: db.lab.impossible(oid, u[stranger], "nema tkiva"),
                    lambda: db.lab.set_eta(oid, u[stranger], day=date.today().isoformat(), time="14:00")):
            with pytest.raises(L.LabError, match="drug[a-z]* laboratorij"):
                act()
        assert _state(db) == before
    for doctor in ("pat", "rez"):                                      # no lab_work at all
        with pytest.raises(L.LabError, match="nije dozvoljeno"):
            db.lab.finish(i_view, u[doctor])


def test_technician_of_both_and_the_administrator_work_both(lab):
    db, u = lab
    for worker in ("oba", "admin"):
        i_view = S.order(db, u["pat"], I_VIEW, block="A")
        h_view = S.order(db, u["pat"], H_VIEW, block="A")
        for oid in (i_view, h_view):
            db.lab.take(oid, u[worker])
            db.lab.finish(oid, u[worker])
            assert (db.lab.get(oid)["status"], db.lab.get(oid)["done_by"]) == ("done", worker)


# ---------------------------------------------------------------- R9, R11: proposals
@pytest.mark.parametrize("name, orders, proposes", [
    ("admin", True, False), ("pat", True, False), ("pat2", True, False), ("rez", False, True),
    ("imu", False, False), ("his", False, False), ("oba", False, False)])
def test_who_orders_and_who_only_proposes(lab, name, orders, proposes):
    db, u = lab
    for proposed, allowed in ((False, orders), (True, proposes)):
        if allowed:
            o = db.lab.get(S.order(db, u[name], H_VIEW, block="A", proposed=proposed))
            assert o["status"] == ("proposed" if proposed else "ordered")
            by = "proposed_by" if proposed else "ordered_by"
            assert o[by] == name and o["ordered_by" if proposed else "proposed_by"] is None
        else:
            before = _state(db)
            with pytest.raises(L.LabError, match="nije dozvoljeno"):
                S.order(db, u[name], H_VIEW, block="A", proposed=proposed)
            assert _state(db) == before


def test_proposal_is_invisible_to_the_board_and_registry_until_confirmed(lab):
    db, u = lab
    oid = _ihc(db, u, user=u["rez"])
    o = db.lab.get(oid)
    assert (o["status"], o["proposed_by"], o["proposed_name"], o["ordered_at"]) == ("proposed", "rez",
                                                                                     "dr Rade Rezident", None)
    for lab_ in ("imuno", "histo", "both"):
        b = db.lab.board(lab_)
        assert oid not in _ids(b["ordered"] + b["working"] + b["done"])
    assert db.lab.registry()[1] == []
    db.lab.confirm(oid, u["pat"])
    assert _ids(db.lab.board("imuno")["ordered"]) == [oid]
    assert len(db.lab.registry()[1]) == 1


def test_named_pathologist_and_the_administrator_decide(lab):
    db, u = lab
    # no case in the database: only the named pathologist (pat) and the administrator decide
    a = _ihc(db, u, user=u["rez"])
    b = _ihc(db, u, user=u["rez"])
    before = _state(db)
    for act in (lambda: db.lab.confirm(a, u["pat2"]), lambda: db.lab.reject(a, u["pat2"], "ne"),
                lambda: db.lab.update_proposal(a, u["pat2"], block="Z9", antibodies=[S.antibodies(db)["ER"]]),
                lambda: db.lab.cancel(a, u["pat2"])):
        with pytest.raises(L.LabError):
            act()
    assert _state(db) == before
    db.lab.confirm(a, u["pat"])
    db.lab.confirm(b, u["admin"])
    assert [db.lab.get(i)["ordered_by"] for i in (a, b)] == ["pat", "admin"]


def test_owner_of_the_case_decides_through_created(lab):
    db, u = lab
    case = S.new_case(db, u["pat2"], "10/26", "P-10", assigned="pat")       # created by pat2, assigned to pat
    oid = _ihc(db, u, user=u["rez"], case=case)
    assert db.lab.get(oid)["pathologist_user"] == "pat"
    db.lab.confirm(oid, u["pat2"])
    o = db.lab.get(oid)
    assert (o["status"], o["ordered_by"], o["ordered_name"]) == ("ordered", "pat2", "dr Jelena Jovanović")


def test_owner_of_the_case_decides_through_assigned(lab):
    db, u = lab
    case = S.new_case(db, u["rez"], "11/26", "P-11", assigned="pat2")       # created by the resident
    named_pat = dict(case, pathologist="dr Petar Petrović", pathologist_user="pat")
    a = _ihc(db, u, user=u["rez"], case=named_pat)
    b = _ihc(db, u, user=u["rez"], case=named_pat)
    c = _ihc(db, u, user=u["rez"], case=named_pat)
    db.lab.update_proposal(a, u["pat2"], block="C3", antibodies=[S.antibodies(db)["HER2"]])
    db.lab.confirm(a, u["pat2"])
    db.lab.reject(b, u["pat2"], "nepotrebno")
    db.lab.cancel(c, u["pat2"])
    assert [db.lab.get(i)["status"] for i in (a, b, c)] == ["ordered", "rejected", "cancelled"]
    assert db.lab.get(a)["block"] == "C3"


def test_another_pathologist_may_not_decide(lab):
    db, u = lab
    case = S.new_case(db, u["rez"], "12/26", "P-12", assigned="pat")
    oid = _ihc(db, u, user=u["rez"], case=case)
    before = _state(db)
    rev = db.lab.get(oid)["rev"]
    for act, phrase in ((lambda: db.lab.confirm(oid, u["pat2"], expected_rev=rev), "potvrđuje"),
                        (lambda: db.lab.reject(oid, u["pat2"], "ne", expected_rev=rev), "odbija"),
                        (lambda: db.lab.update_proposal(oid, u["pat2"], block="Z", antibodies=[S.antibodies(db)["ER"]],
                                                        expected_rev=rev), "menja"),
                        (lambda: db.lab.cancel(oid, u["pat2"]), None)):
        with pytest.raises(L.LabError, match=phrase) as e:
            act()
        assert not isinstance(e.value, L.LabConflict)
    assert _state(db) == before
    db.lab.confirm(oid, u["pat"], expected_rev=rev)
    assert db.lab.get(oid)["status"] == "ordered"


def test_any_pathologist_decides_when_nobody_is_named(lab):
    db, u = lab
    nobody = {"case_id": None, "case_number": "13/26", "patient_id": "", "organ": "Dojka", "pathologist": "",
              "pathologist_user": None}
    a = _ihc(db, u, user=u["rez"], case=nobody)
    b = _ihc(db, u, user=u["rez"], case=nobody)
    db.lab.confirm(a, u["pat2"])
    db.lab.reject(b, u["pat"], "")
    assert [db.lab.get(i)["status"] for i in (a, b)] == ["ordered", "rejected"]


def test_resident_and_technician_cannot_confirm_or_reject(lab):
    db, u = lab
    oid = _ihc(db, u, user=u["rez"])
    before = _state(db)
    for name in ("rez", "imu", "oba"):
        with pytest.raises(L.LabError):
            db.lab.confirm(oid, u[name])
        with pytest.raises(L.LabError):
            db.lab.reject(oid, u[name], "ne")
    with pytest.raises(L.LabError):
        db.lab.update_proposal(oid, u["imu"], block="Z", antibodies=[S.antibodies(db)["ER"]])
    assert _state(db) == before


def test_proposer_changes_and_withdraws_his_proposal(lab):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    oid = S.order(db, u["rez"], S.IHC, block="A1", antibodies=[ab["ER"]])
    rev = db.lab.get(oid)["rev"]
    db.lab.update_proposal(oid, u["rez"], block=" B 2 ", antibodies=[ab["PR"], ab["CD3"]], expected_rev=rev)
    o = db.lab.get(oid)
    assert (o["block"], [a["name"] for a in o["antibodies"]], o["rev"]) == ("B 2", ["PR", "CD3"], rev + 1)
    with pytest.raises(L.LabError, match="bar jedno"):                  # a change is checked like an order
        db.lab.update_proposal(oid, u["rez"], block="B2", antibodies=[])
    rez2 = _make_user(db, "rez2", "resident")                          # another resident: neither
    before = _state(db)
    with pytest.raises(L.LabError):
        db.lab.update_proposal(oid, rez2, block="C", antibodies=[ab["ER"]])
    with pytest.raises(L.LabError):
        db.lab.cancel(oid, rez2)
    assert _state(db) == before
    db.lab.cancel(oid, u["rez"])
    o = db.lab.get(oid)
    assert (o["status"], o["closed_by"], o["ordered_at"]) == ("cancelled", "rez", None)
    assert [h["action"] for h in db.lab.history(oid)] == ["predloženo", "predlog izmenjen", "otkazano"]


def test_proposer_can_neither_change_nor_withdraw_a_confirmed_order(lab):
    db, u = lab
    oid = _ihc(db, u, user=u["rez"])
    db.lab.confirm(oid, u["pat"])
    before = _state(db)
    with pytest.raises(L.LabConflict, match="naručeno"):
        db.lab.update_proposal(oid, u["rez"], block="B", antibodies=[S.antibodies(db)["ER"]])
    with pytest.raises(L.LabError):
        db.lab.cancel(oid, u["rez"])                                    # now the pathologist's order
    assert not L.may_cancel(u["rez"], db.lab.get(oid))
    assert _state(db) == before


def test_confirm_checks_again_an_antibody_that_ran_out(lab):
    db, u = lab
    oid = _ihc(db, u, user=u["rez"], names=("ER", "PR"))
    db.lab.set_available(S.antibodies(db)["PR"], False, u["imu"])
    before = _state(db)
    with pytest.raises(L.LabError, match="PR.*nije dostupno"):
        db.lab.confirm(oid, u["pat"])
    assert _state(db) == before and db.lab.get(oid)["status"] == "proposed"
    db.lab.set_available(S.antibodies(db)["PR"], True, u["imu"])
    db.lab.set_antibody_active(S.antibodies(db)["ER"], False, u["imu"])
    before = _state(db)
    with pytest.raises(L.LabError, match="nije na spisku"):
        db.lab.confirm(oid, u["pat"])
    assert _state(db) == before


def test_confirm_checks_again_an_analysis_that_left_the_offer(lab):
    db, u = lab
    oid = S.order(db, u["rez"], S.LEVELS, block="B", levels=3)
    db.lab.set_service_active(_service_id(db, S.LEVELS), False, u["his"])
    before = _state(db)
    with pytest.raises(L.LabError, match="nije u ponudi"):
        db.lab.confirm(oid, u["pat"])
    assert _state(db) == before


def test_confirming_pathologist_is_the_one_who_ordered_and_predlozio_stays(lab, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat2"], "14/26", "P-14", assigned="pat")
    oid = _ihc(db, u, user=u["rez"], case=case)
    monkeypatch.setattr(L, "_now", lambda: "2026-11-26T10:15:00")
    db.lab.confirm(oid, u["pat2"])
    o = db.lab.get(oid)
    assert (o["ordered_by"], o["ordered_name"], o["ordered_at"]) == ("pat2", "dr Jelena Jovanović",
                                                                     "2026-11-26T10:15:00")
    assert (o["proposed_by"], o["proposed_name"]) == ("rez", "dr Rade Rezident")
    assert (o["pathologist"], o["pathologist_user"]) == ("dr Petar Petrović", "pat")
    header, rows = db.lab.registry()
    assert rows[0][header.index("Naručio")] == "dr Jelena Jovanović"
    assert rows[0][header.index("Predložio")] == "dr Rade Rezident"
    assert "predložio: dr Rade Rezident" in L.order_html(o)


# ---------------------------------------------------------------- R12: two computers
def test_stale_revision_for_confirm_reject_and_change(lab, second):
    db, u = lab
    db2, u2 = second
    ab = S.add_antibodies(db, u["imu"])
    oid = S.order(db, u["rez"], S.IHC, block="A1", antibodies=[ab["ER"]])
    seen = db.lab.get(oid)["rev"]                                       # the pathologist looks at it ...
    db2.lab.update_proposal(oid, u2["rez"], block="B7", antibodies=[ab["PR"]])   # ... the resident changes it
    for act in (lambda: db.lab.confirm(oid, u["pat"], expected_rev=seen),
                lambda: db.lab.reject(oid, u["pat"], "ne", expected_rev=seen),
                lambda: db.lab.update_proposal(oid, u["pat"], block="C1", antibodies=[ab["ER"]], expected_rev=seen)):
        before = _state(db)
        with pytest.raises(L.LabConflict) as e:
            act()
        assert "izmenjen" in str(e.value) and "1. PR" in str(e.value) and "B7" in str(e.value)
        assert _state(db) == before
    o = db.lab.get(oid)
    assert (o["status"], o["block"]) == ("proposed", "B7")
    db.lab.confirm(oid, u["pat"], expected_rev=o["rev"])                # what he sees now: confirmed
    assert db.lab.get(oid)["status"] == "ordered"


def test_confirm_of_a_proposal_another_pathologist_already_confirmed(lab, second):
    db, u = lab
    db2, u2 = second
    oid = _ihc(db, u, user=u["rez"])
    rev = db.lab.get(oid)["rev"]
    db2.lab.confirm(oid, u2["admin"], expected_rev=rev)
    before = _state(db)
    with pytest.raises(L.LabConflict, match="naručeno"):
        db.lab.confirm(oid, u["pat"], expected_rev=rev)
    with pytest.raises(L.LabConflict, match="naručeno"):
        db.lab.confirm(oid, u["pat"])
    assert _state(db) == before and db.lab.get(oid)["ordered_by"] == "admin"


def test_confirm_of_a_proposal_withdrawn_meanwhile(lab, second):
    db, u = lab
    db2, u2 = second
    oid = _ihc(db, u, user=u["rez"])
    rev = db.lab.get(oid)["rev"]
    db2.lab.cancel(oid, u2["rez"])
    before = _state(db)
    for act in (lambda: db.lab.confirm(oid, u["pat"], expected_rev=rev),
                lambda: db.lab.reject(oid, u["pat"], "ne", expected_rev=rev),
                lambda: db.lab.update_proposal(oid, u["pat"], block="B", antibodies=[S.antibodies(db)["ER"]],
                                               expected_rev=rev)):
        with pytest.raises(L.LabConflict, match="otkazano"):
            act()
    assert _state(db) == before


def _taken_by_a_colleague(db, u, db2, u2, lab_key=H_VIEW, worker="his"):
    """`worker` takes the card on the first computer and it is shown; meanwhile, on the second, he gives it back
    and oba takes it. Returns (order id, the card as shown on the first computer)."""
    oid = S.order(db, u["pat"], lab_key, block="A")
    db.lab.take(oid, u[worker])
    shown = db.lab.get(oid)
    db2.lab.give_back(oid, u2[worker])
    db2.lab.take(oid, u2["oba"])
    return oid, shown


def test_stale_card_for_set_eta_finish_give_back_and_impossible(lab, second):
    db, u = lab
    db2, u2 = second
    oid, shown = _taken_by_a_colleague(db, u, db2, u2)
    today = date.today().isoformat()
    for act in (lambda: db.lab.set_eta(oid, u["his"], day=today, time="14:30", seen=shown),
                lambda: db.lab.finish(oid, u["his"], seen=shown),
                lambda: db.lab.give_back(oid, u["his"], seen=shown),
                lambda: db.lab.impossible(oid, u["his"], "nema tkiva", seen=shown)):
        before = _state(db)
        with pytest.raises(L.LabConflict) as e:
            act()
        assert "u radu (Olga Obe" in str(e.value)
        assert _state(db) == before
    o = db.lab.get(oid)
    assert (o["status"], o["taken_by"], o["eta_kind"]) == ("working", "oba", None)
    db.lab.finish(oid, u["oba"], seen=o)                                # the card as it is now: works
    assert db.lab.get(oid)["status"] == "done"


def test_stale_card_taken_again_by_the_same_technician_meanwhile(lab, second):
    # R12 (b): `seen` is who took the card *and when*. On the second computer the card was given back, a colleague
    # took it, gave it back, and the same technician took it again: same name, another time – still not the card
    # the first computer shows, so nothing may happen there.
    db, u = lab
    db2, u2 = second
    oid = S.order(db, u["pat"], H_VIEW, block="A")
    db.lab.take(oid, u["his"])
    shown = db.lab.get(oid)
    db2.lab.give_back(oid, u2["his"])
    db2.lab.take(oid, u2["oba"])
    db2.lab.give_back(oid, u2["oba"])
    db2.lab.take(oid, u2["his"])
    assert db.lab.get(oid)["taken_by"] == shown["taken_by"] and db.lab.get(oid)["taken_at"] != shown["taken_at"]
    for act in (lambda: db.lab.finish(oid, u["his"], seen=shown),
                lambda: db.lab.give_back(oid, u["his"], seen=shown),
                lambda: db.lab.impossible(oid, u["his"], "nema tkiva", seen=shown),
                lambda: db.lab.set_eta(oid, u["his"], day=date.today().isoformat(), time="14:30", seen=shown)):
        before = _state(db)
        with pytest.raises(L.LabConflict, match="u radu \\(Hana Histić"):
            act()
        assert _state(db) == before


def test_stale_card_after_a_colleague_gave_it_back(lab, second):
    db, u = lab
    db2, u2 = second
    oid = _ihc(db, u)
    db.lab.take(oid, u["imu"])
    shown = db.lab.get(oid)
    db2.lab.give_back(oid, u2["oba"])
    before = _state(db)
    with pytest.raises(L.LabConflict, match="naručeno"):
        db.lab.finish(oid, u["imu"], seen=shown)
    with pytest.raises(L.LabConflict, match="naručeno"):
        db.lab.set_eta(oid, u["imu"], round_="2", day=date.today().isoformat(), seen=shown)
    assert _state(db) == before


def test_two_technicians_take_the_same_card(lab, second):
    db, u = lab
    db2, u2 = second
    oid = S.order(db, u["pat"], H_VIEW, block="A")
    db.lab.take(oid, u["his"])
    before = _state(db2)
    with pytest.raises(L.LabConflict) as e:
        db2.lab.take(oid, u2["oba"])
    assert "u radu (Hana Histić" in str(e.value)
    assert _state(db2) == before
    o = db.lab.get(oid)
    assert (o["status"], o["taken_by"]) == ("working", "his")
    assert [h["action"] for h in db.lab.history(oid)] == ["naručeno", "preuzeto"]


def test_cancel_after_the_laboratory_took_the_card(lab, second):
    db, u = lab
    db2, u2 = second
    oid = S.order(db, u["pat"], H_VIEW, block="A")
    assert L.may_cancel(u["pat"], db.lab.get(oid))                     # the strip offers „Otkaži” ...
    db2.lab.take(oid, u2["his"])                                        # ... the laboratory takes it meanwhile
    before = _state(db)
    with pytest.raises(L.LabConflict) as e:
        db.lab.cancel(oid, u["pat"])
    assert "u radu (Hana Histić" in str(e.value)
    assert _state(db) == before


# ---------------------------------------------------------------- R13: exceptional paths
def test_cancel_an_ordered_card_by_level(lab):
    db, u = lab
    own = dict(case_id=None, case_number="20/26", patient_id="", organ="Dojka", pathologist="dr Petar Petrović",
               pathologist_user="pat")
    by_pat = S.order(db, u["pat"], H_VIEW, own, block="A")
    for name in ("pat2", "rez", "his", "imu"):
        before = _state(db)
        with pytest.raises(L.LabError):
            db.lab.cancel(by_pat, u[name])
        assert _state(db) == before
        assert not L.may_cancel(u[name], db.lab.get(by_pat))
    db.lab.cancel(by_pat, u["pat"])                                     # who ordered it
    by_admin = S.order(db, u["admin"], H_VIEW, own, block="A")
    db.lab.cancel(by_admin, u["pat"])                                   # the pathologist of the order
    by_pat2 = S.order(db, u["pat2"], H_VIEW, own, block="A")
    db.lab.cancel(by_pat2, u["pat2"])                                   # who ordered it for a colleague
    by_pat_again = S.order(db, u["pat"], H_VIEW, own, block="A")
    db.lab.cancel(by_pat_again, u["admin"])                             # the administrator
    for oid, who in ((by_pat, "pat"), (by_admin, "pat"), (by_pat2, "pat2"), (by_pat_again, "admin")):
        o = db.lab.get(oid)
        assert (o["status"], o["closed_by"]) == ("cancelled", who)
        assert L.state_text(o).startswith("otkazano (")


def test_cancel_a_proposal_by_level(lab):
    db, u = lab
    for who in ("rez", "pat", "admin"):
        oid = S.order(db, u["rez"], H_VIEW, block="A")
        assert L.may_cancel(u[who], db.lab.get(oid))
        db.lab.cancel(oid, u[who])
        assert db.lab.get(oid)["status"] == "cancelled"
    oid = S.order(db, u["rez"], H_VIEW, block="A")
    for who in ("pat2", "imu"):
        before = _state(db)
        with pytest.raises(L.LabError):
            db.lab.cancel(oid, u[who])
        assert _state(db) == before


def test_cancel_works_only_before_the_laboratory_took_the_card(lab):
    db, u = lab
    working = S.order(db, u["pat"], H_VIEW, block="A")
    done = S.order(db, u["pat"], H_VIEW, block="A")
    impossible = S.order(db, u["pat"], H_VIEW, block="A")
    rejected = S.order(db, u["rez"], H_VIEW, block="A")
    for oid in (working, done, impossible):
        db.lab.take(oid, u["his"])
    db.lab.finish(done, u["his"])
    db.lab.impossible(impossible, u["his"], "nema tkiva")
    db.lab.reject(rejected, u["pat"], "nepotrebno")
    for oid in (working, done, impossible, rejected):
        for who in ("pat", "admin"):
            assert not L.may_cancel(u[who], db.lab.get(oid))
            before = _state(db)
            with pytest.raises(L.LabConflict):
                db.lab.cancel(oid, u[who])
            assert _state(db) == before


def test_give_back_clears_the_technician_and_the_predicted_time(lab):
    db, u = lab
    oid = S.order(db, u["pat"], S.LEVELS, block="A", levels=2)
    db.lab.take(oid, u["his"])
    db.lab.set_eta(oid, u["his"], day=date.today().isoformat(), time="14:30")
    db.lab.give_back(oid, u["his"], seen=db.lab.get(oid))
    o = db.lab.get(oid)
    assert o["status"] == "ordered"
    assert all(o[k] is None for k in ("taken_by", "taken_name", "taken_at", "eta_kind", "eta_round", "eta_date",
                                      "eta_time"))
    assert _ids(db.lab.board("histo")["ordered"]) == [oid] and db.lab.board("histo")["working"] == []
    assert db.lab.history(oid)[-1]["action"] == "vraćeno u naručene"
    assert L.state_text(o).startswith("naručeno ")
    with pytest.raises(L.LabConflict):                                  # an ordered card cannot be given back
        db.lab.give_back(oid, u["his"])


def test_impossible_needs_a_reason(lab):
    db, u = lab
    oid = S.order(db, u["pat"], H_VIEW, block="A")
    db.lab.take(oid, u["his"])
    before = _state(db)
    for reason in ("", "   ", None):
        with pytest.raises(L.LabError, match="razlog"):
            db.lab.impossible(oid, u["his"], reason)
    assert _state(db) == before
    db.lab.impossible(oid, u["his"], "  nema   tkiva u kalupu ")
    o = db.lab.get(oid)
    assert (o["status"], o["reason"], o["closed_by"], o["closed_name"]) == ("impossible", "nema tkiva u kalupu",
                                                                            "his", "Hana Histić")
    assert L.state_text(o).startswith("nije moguće: nema tkiva u kalupu (Hana Histić, ")
    assert _ids(db.lab.board("histo")["done"]) == [oid]


def test_deleting_a_case_cancels_what_is_not_taken(lab):
    db, u = lab
    case = S.new_case(db, u["pat"], "30/26", "P-30", assigned="pat")
    proposed = S.order(db, u["rez"], H_VIEW, case, block="A")
    ordered = S.order(db, u["pat"], H_VIEW, case, block="A")
    working = S.order(db, u["pat"], H_VIEW, case, block="A")
    done = S.order(db, u["pat"], H_VIEW, case, block="A")
    for oid in (working, done):
        db.lab.take(oid, u["his"])
    db.lab.finish(done, u["his"])
    keep = {oid: db.lab.get(oid) for oid in (working, done)}
    db.delete(case["case_id"], user=u["pat"])
    assert db.get(case["case_id"]) is None
    for oid in (proposed, ordered):
        o = db.lab.get(oid)
        assert (o["status"], o["reason"], o["closed_by"]) == ("cancelled", "slučaj je obrisan", "pat")
        assert db.lab.history(oid)[-1]["detail"] == "slučaj je obrisan"
    assert {oid: db.lab.get(oid) for oid in (working, done)} == keep
    assert _ids(db.lab.board("histo")["working"]) == [working]
    # the register still holds the cards with their own copy of the case
    header, rows = db.lab.registry()
    assert [r[header.index("PH broj")] for r in rows] == ["30/26"] * 3


# ---------------------------------------------------------------- R14: a corrected case corrects its orders
def test_corrected_case_corrects_open_and_closed_orders(lab, protocols):
    db, u = lab
    case = S.new_case(db, u["pat"], "1234/26", "0012345", assigned="pat")
    open_ = S.order(db, u["pat"], H_VIEW, case, block="A")
    closed = S.order(db, u["pat"], H_VIEW, case, block="A")
    db.lab.take(closed, u["his"])
    db.lab.finish(closed, u["his"])
    revs = {oid: db.lab.get(oid)["rev"] for oid in (open_, closed)}
    stamp = db.lab.stamp()
    stomach = protocols["stomach"]
    db.save(case["case_id"], {"case_number": "1235/26", "patient_id": "0054321", "assigned_to": "pat2",
                              "pathologist": "dr Jelena Jovanović"}, stomach, {}, "tekst", user=u["pat"],
            expected_rev=db.rev(case["case_id"]))
    assert db.lab.stamp() > stamp
    for oid in (open_, closed):
        o = db.lab.get(oid)
        assert (o["case_number"], o["patient_id"], o["organ"]) == ("1235/26", "0054321", organ_name(stomach))
        assert o["rev"] > revs[oid]
    o = db.lab.get(open_)
    assert (o["pathologist"], o["pathologist_user"]) == ("dr Jelena Jovanović", "pat2")
    c = db.lab.get(closed)
    assert (c["pathologist"], c["pathologist_user"]) == ("dr Petar Petrović", "pat")       # closed: keeps his
    line = db.lab.history(open_)[-1]
    assert line["action"] == "podaci slučaja ispravljeni"
    for part in ("PH broj: 1234/26 → 1235/26", "ID pacijenta: 0012345 → 0054321", "organ: Dojka → Želudac",
                 "patolog: dr Petar Petrović → dr Jelena Jovanović"):
        assert part in line["detail"]
    detail = db.lab.history(closed)[-1]["detail"]
    assert "PH broj: 1234/26 → 1235/26" in detail and "patolog" not in detail


def test_spaces_around_the_patient_id_are_not_a_correction(lab):
    # R14: an order holds the patient ID without spaces around it, however it reaches the register
    db, u = lab
    case = S.new_case(db, u["pat"], "1234/26", "0012345", assigned="pat")
    oid = S.order(db, u["pat"], H_VIEW, case, block="A")
    organ = db.lab.get(oid)["organ"]
    before = _state(db)
    with db.conn:
        assert db.lab.case_changed(case["case_id"], case_number=" 1234/26 ", patient_id="  0012345 ", organ=organ,
                                   user=u["pat"]) == 0
    assert _state(db) == before
    with db.conn:
        assert db.lab.case_changed(case["case_id"], case_number="1234/26", patient_id=" 0054321 ", organ=organ,
                                   user=u["pat"]) == 1
    assert db.lab.get(oid)["patient_id"] == "0054321"


def test_saving_a_case_without_such_a_change_leaves_the_register_alone(lab, protocols):
    db, u = lab
    case = S.new_case(db, u["pat"], "1234/26", "0012345", assigned="pat")
    oid = S.order(db, u["pat"], H_VIEW, case, block="A")
    before = _state(db)
    db.save(case["case_id"], {"case_number": "1234/26", "patient_id": "0012345", "assigned_to": "pat",
                              "pathologist": "dr Petar Petrović"}, protocols["breast_invasive_res"], {"x": 1},
            "drugi tekst", user=u["pat"], expected_rev=db.rev(case["case_id"]))
    db.save(case["case_id"], {"case_number": " 1234/26 ", "patient_id": "0012345"},
            protocols["breast_invasive_res"], {}, "tekst", user=u["rez"], expected_rev=db.rev(case["case_id"]))
    assert _state(db) == before
    assert db.lab.get(oid)["rev"] == before[0][0]["rev"]


# ---------------------------------------------------------------- R3, R4: predicted end and the texts
def test_set_eta_for_immunohistochemistry_needs_round_and_date(lab):
    db, u = lab
    oid = _ihc(db, u)
    db.lab.take(oid, u["imu"])
    before = _state(db)
    for kw in ({"round_": "2"}, {"day": "2026-11-27"}, {"round_": "2", "day": "27.11.2026"},
               {"round_": "2", "day": "2026-13-01"}):
        with pytest.raises(L.LabError):
            db.lab.set_eta(oid, u["imu"], **kw)
    assert _state(db) == before
    db.lab.set_eta(oid, u["imu"], round_=" 2 ", day="2026-11-27", time="14:30")
    o = db.lab.get(oid)
    assert (o["eta_kind"], o["eta_round"], o["eta_date"], o["eta_time"]) == ("round", "2", "2026-11-27", None)
    assert L.eta_text(o) == "tura 2, 27.11.2026."
    assert db.lab.history(oid)[-1]["detail"] == "tura 2, 27.11.2026."


def test_set_eta_for_other_analyses_needs_day_and_time(lab):
    db, u = lab
    oid = S.order(db, u["pat"], S.LEVELS, block="A", levels=2)
    db.lab.take(oid, u["his"])
    today = date.today().isoformat()
    before = _state(db)
    for kw in ({"day": today}, {"time": "14:30"}, {"day": today, "time": "24:00"}, {"day": today, "time": "7:30"},
               {"day": today, "time": "14.30"}, {"day": today, "time": "14:60"}, {"day": "sutra", "time": "14:30"}):
        with pytest.raises(L.LabError):
            db.lab.set_eta(oid, u["his"], **kw)
    assert _state(db) == before
    db.lab.set_eta(oid, u["his"], round_="3", day=today, time="09:05")
    o = db.lab.get(oid)
    assert (o["eta_kind"], o["eta_round"], o["eta_date"], o["eta_time"]) == ("time", None, today, "09:05")
    assert L.eta_text(o) == "danas u 09:05"


def test_set_eta_cleared_and_only_on_a_card_in_work(lab):
    db, u = lab
    oid = S.order(db, u["pat"], H_VIEW, block="A")
    with pytest.raises(L.LabConflict):                                  # not taken yet
        db.lab.set_eta(oid, u["his"], day=date.today().isoformat(), time="10:00")
    db.lab.take(oid, u["his"])
    db.lab.set_eta(oid, u["his"], day=date.today().isoformat(), time="10:00")
    db.lab.set_eta(oid, u["his"])
    o = db.lab.get(oid)
    assert all(o[k] is None for k in ("eta_kind", "eta_round", "eta_date", "eta_time"))
    assert L.eta_text(o) == "" and L.state_text(o).endswith(" · predviđeno vreme nije upisano")
    assert db.lab.history(oid)[-1]["detail"] == "uklonjeno"


def test_eta_text_forms():
    today = "2026-11-26"
    rnd = {"eta_kind": "round", "eta_round": "2", "eta_date": "2026-11-27"}
    assert L.eta_text(rnd, today=today) == "tura 2, 27.11.2026."
    assert L.eta_text(rnd, today=today, relative=False) == "tura 2, 27.11.2026."
    at = lambda d: {"eta_kind": "time", "eta_date": d, "eta_time": "14:30"}             # noqa: E731
    assert L.eta_text(at("2026-11-26"), today=today) == "danas u 14:30"
    assert L.eta_text(at("2026-11-27"), today=today) == "sutra u 14:30"
    assert L.eta_text(at("2026-11-30"), today=today) == "30.11.2026. u 14:30"
    assert L.eta_text(at("2026-11-25"), today=today) == "25.11.2026. u 14:30"
    assert L.eta_text(at("2026-11-26"), today=today, relative=False) == "26.11.2026. u 14:30"
    assert L.eta_text(at("2026-12-01"), today="2026-11-30") == "sutra u 14:30"       # over the end of a month
    assert L.eta_text({"eta_kind": None}) == "" and L.eta_text({}) == ""
    real = date.today()
    assert L.eta_text(at(real.isoformat())) == "danas u 14:30"
    assert L.eta_text(at((real + timedelta(days=1)).isoformat())) == "sutra u 14:30"


def test_state_text_of_every_state():
    base = {"ordered_at": "2026-11-26T10:15:00", "taken_name": "Mara Marković", "taken_at": "2026-11-26T11:00:00",
            "done_name": "Mara Marković", "done_at": "2026-11-27T09:30:00", "closed_name": "dr Petar Petrović",
            "closed_at": "2026-11-26T12:00:00", "proposed_name": "dr Rade Rezident"}
    st = lambda status, **kw: L.state_text(dict(base, status=status, **kw), today="2026-11-26")   # noqa: E731
    assert st("proposed") == "predlog (dr Rade Rezident) – čeka potvrdu patologa"
    assert st("ordered") == "naručeno 26.11. 10:15"
    assert st("ordered", printed_at="2026-11-26T10:16:00") == "naručeno 26.11. 10:15, odštampano u laboratoriji"
    assert st("working", eta_kind="round", eta_round="2", eta_date="2026-11-27") \
        == "u radu (Mara Marković, od 26.11. 11:00) · predviđeno: tura 2, 27.11.2026."
    assert st("working", eta_kind="time", eta_date="2026-11-27", eta_time="08:00") \
        == "u radu (Mara Marković, od 26.11. 11:00) · predviđeno: sutra u 08:00"
    assert st("working") == "u radu (Mara Marković, od 26.11. 11:00) · predviđeno vreme nije upisano"
    assert st("done") == "završeno i predato 27.11. 09:30 (Mara Marković)"
    assert st("impossible", reason="nema tkiva") == "nije moguće: nema tkiva (dr Petar Petrović, 26.11. 12:00)"
    assert st("rejected", reason="nepotrebno") == "predlog odbijen: nepotrebno (dr Petar Petrović, 26.11. 12:00)"
    assert st("rejected") == "predlog odbijen (dr Petar Petrović, 26.11. 12:00)"
    assert st("cancelled") == "otkazano (dr Petar Petrović, 26.11. 12:00)"


def test_fmt_dt():
    assert L.fmt_dt("2026-11-26T10:15:00") == "26.11.2026. 10:15"
    assert L.fmt_dt("2026-11-26T10:15:00", year=False) == "26.11. 10:15"
    assert L.fmt_dt("2026-01-05T07:03") == "05.01.2026. 07:03"
    assert L.fmt_dt(None) == "" and L.fmt_dt("") == "" and L.fmt_dt("2026-11-26") == ""


# ---------------------------------------------------------------- R17: the board
def test_board_order_inside_each_column(lab, monkeypatch):
    db, u = lab

    def at(iso, act):
        monkeypatch.setattr(L, "_now", lambda: iso)
        return act()
    a = at("2026-11-26T09:00:00", lambda: S.order(db, u["pat"], H_VIEW, block="A"))
    b = at("2026-11-26T08:00:00", lambda: S.order(db, u["pat"], H_VIEW, block="A"))
    c = at("2026-11-26T08:30:00", lambda: S.order(db, u["pat"], H_VIEW, block="A"))
    assert _ids(db.lab.board("histo")["ordered"]) == [b, c, a]            # the oldest first
    # taken in another order than ordered, so that the column is seen to follow the time of taking
    at("2026-11-26T10:00:00", lambda: db.lab.take(a, u["his"]))
    at("2026-11-26T11:00:00", lambda: db.lab.take(b, u["his"]))
    at("2026-11-26T10:30:00", lambda: db.lab.take(c, u["his"]))
    assert _ids(db.lab.board("histo")["working"]) == [a, c, b]            # by the time it was taken
    at("2026-11-26T12:00:00", lambda: db.lab.finish(a, u["his"]))
    at("2026-11-26T14:00:00", lambda: db.lab.finish(b, u["his"]))
    at("2026-11-26T13:00:00", lambda: db.lab.impossible(c, u["his"], "nema tkiva"))
    assert _ids(db.lab.board("histo", done_day="2026-11-26")["done"]) == [b, c, a]    # the last finished first


def test_board_finished_column_shows_one_day(lab, monkeypatch):
    db, u = lab
    today = date.today()
    oids = [S.order(db, u["pat"], H_VIEW, block="A") for _ in range(4)]
    for oid in oids:
        db.lab.take(oid, u["his"])
    yesterday = (today - timedelta(days=1)).isoformat()
    monkeypatch.setattr(L, "_now", lambda: f"{yesterday}T15:00:00")
    db.lab.finish(oids[0], u["his"])
    db.lab.impossible(oids[1], u["his"], "nema tkiva")
    monkeypatch.setattr(L, "_now", lambda: f"{today.isoformat()}T09:00:00")
    db.lab.finish(oids[2], u["his"])
    db.lab.impossible(oids[3], u["his"], "nema tkiva")
    assert set(_ids(db.lab.board("histo")["done"])) == {oids[2], oids[3]}                  # today by default
    assert set(_ids(db.lab.board("histo", done_day=yesterday)["done"])) == {oids[0], oids[1]}
    assert db.lab.board("histo", done_day="2020-01-01")["done"] == []
    assert db.lab.board("histo")["total"]["done"] == 2


def _finished(db, u, number, patient="", key=H_VIEW, day="2025-06-01"):
    case = {"case_id": None, "case_number": number, "patient_id": patient, "organ": "Dojka",
            "pathologist": "dr Petar Petrović", "pathologist_user": "pat"}
    oid = S.order(db, u["pat"], key, case, block="A")
    db.lab.take(oid, u["his"] if key[0] == "histo" else u["imu"])
    db.lab.finish(oid, u["his"] if key[0] == "histo" else u["imu"])
    db.conn.execute("UPDATE lab_orders SET done_at=? WHERE id=?", (f"{day}T10:00:00", oid))   # another day
    db.conn.commit()
    return oid


def test_board_finds_the_finished_cards_of_a_whole_ph_number(lab):
    db, u = lab
    one = _finished(db, u, "1/26")
    zeros = _finished(db, u, "0001/26", day="2024-02-02")
    _finished(db, u, "11/26")
    _finished(db, u, "21/26")
    _finished(db, u, "101/26")
    _finished(db, u, "1/25")
    _finished(db, u, "1/261")
    for typed in ("1/26", "1-26", " 1 / 26 ", "1 - 26", "0001/26", "01/26"):
        got = db.lab.board("histo", done_number=typed)
        assert set(_ids(got["done"])) == {one, zeros}, typed
        assert got["total"]["done"] == 2


def test_whole_ph_number_is_found_among_many_look_alike_numbers(lab):
    # the search reads at most limit * 20 rows that contain „1/26” and then keeps the whole number only: newer
    # cards of 11/26, 21/26, … must not push the card of case 1/26 out of the result
    db, u = lab
    one = _finished(db, u, "1/26", day="2025-01-01")
    for n in range(1, 41):
        _finished(db, u, f"{n}1/26", day="2025-06-01")
    got = db.lab.board("histo", done_number="1/26", limit=2)
    assert _ids(got["done"]) == [one]
    assert got["total"]["done"] == 1


def test_board_finds_by_part_of_a_number_and_by_the_exact_patient_id(lab):
    db, u = lab
    a = _finished(db, u, "1234/26", "0012345")
    b = _finished(db, u, "5123/26", "HID-9")
    c = _finished(db, u, "777/26", "0012345")
    assert set(_ids(db.lab.board("histo", done_number="123")["done"])) == {a, b}
    assert set(_ids(db.lab.board("histo", done_number="0012345")["done"])) == {a, c}
    assert db.lab.board("histo", done_number="12345")["done"] == []        # a patient ID only as a whole
    assert db.lab.board("histo", done_number="HID")["done"] == []
    assert _ids(db.lab.board("histo", done_number="HID-9")["done"]) == [b]
    assert db.lab.board("imuno", done_number="0012345")["done"] == []      # the other laboratory's board


def test_board_limit_and_total(lab):
    db, u = lab
    ordered = [S.order(db, u["pat"], H_VIEW, block="A") for _ in range(5)]
    for oid in ordered[:3]:
        db.lab.take(oid, u["his"])
    db.lab.finish(ordered[0], u["his"])
    db.lab.finish(ordered[1], u["his"])
    more = [S.order(db, u["pat"], H_VIEW, block="A") for _ in range(3)]
    b = db.lab.board("histo", limit=2)
    assert _ids(b["ordered"]) == ordered[3:5] and len(b["working"]) == 1 and len(b["done"]) == 2
    assert b["total"] == {"ordered": 5, "working": 1, "done": 2}
    b = db.lab.board("histo", limit=3)
    assert len(b["ordered"]) == 3 and b["total"]["ordered"] == 5
    b = db.lab.board("histo", limit=1)
    assert _ids(b["done"]) == [ordered[1]] and b["total"]["done"] == 2
    assert b["total"]["working"] == 1 and len(more) == 3


# ---------------------------------------------------------------- reading: for_case, overview, waiting, stamp, history
def test_for_case_open_ones_first_then_closed_newest_first(lab):
    db, u = lab
    case = S.new_case(db, u["pat"], "40/26", "P-40", assigned="pat")
    done = S.order(db, u["pat"], H_VIEW, case, block="A")
    first = S.order(db, u["pat"], H_VIEW, case, block="A")
    working = S.order(db, u["pat"], H_VIEW, case, block="A")
    cancelled = S.order(db, u["pat"], H_VIEW, case, block="A")
    second_ = S.order(db, u["pat"], H_VIEW, case, block="A")
    proposed = S.order(db, u["rez"], H_VIEW, case, block="A")
    db.lab.take(done, u["his"])
    db.lab.finish(done, u["his"])
    db.lab.take(working, u["his"])
    db.lab.cancel(cancelled, u["pat"])
    S.order(db, u["pat"], H_VIEW, block="A")                            # another case
    got = db.lab.for_case(case["case_id"])
    assert len(got) == 6
    assert all(o["status"] in L.OPEN for o in got[:4]) and all(o["status"] not in L.OPEN for o in got[4:])
    assert _ids(got[4:]) == [cancelled, done]                           # newest first
    ids = _ids(got)
    assert ids.index(second_) < ids.index(first)
    assert set(ids[:4]) == {proposed, working, first, second_}
    assert db.lab.for_case(None) == []


def test_overview_and_waiting_for_each_kind_of_user(lab):
    db, u = lab
    c1 = S.new_case(db, u["pat"], "1/26", "A", assigned="pat")
    c2 = S.new_case(db, u["pat2"], "2/26", "B", assigned="pat2")
    c3 = S.new_case(db, u["rez"], "3/26", "C", assigned="pat")
    o1 = S.order(db, u["pat"], H_VIEW, c1, block="A")
    o2 = S.order(db, u["pat2"], H_VIEW, c2, block="A")
    o3 = S.order(db, u["rez"], H_VIEW, c3, block="A")                     # a proposal for pat
    o4 = S.order(db, u["pat2"], H_VIEW, block="A")                        # no case, pathologist pat
    o5 = S.order(db, u["admin"], H_VIEW, c2, block="A")
    # a case pat created but that is assigned to pat2: pat sees its order only because he owns the case
    c4 = S.new_case(db, u["pat"], "4/26", "D", assigned="pat2")
    o6 = S.order(db, u["pat2"], H_VIEW, c4, block="A")
    db.lab.take(o1, u["his"])
    db.lab.finish(o1, u["his"])
    seen = lambda name, **kw: set(_ids(db.lab.overview(u[name], db._own(u[name], "c."), **kw)))   # noqa: E731
    assert seen("pat") == {o1, o3, o4, o6}
    assert seen("pat2") == {o2, o4, o5, o6}
    assert seen("rez") == {o3}
    assert seen("admin") == {o1, o2, o3, o4, o5, o6} == set(_ids(db.lab.overview(None)))
    assert seen("imu") == set()
    assert seen("pat", open_only=True) == {o3, o4, o6}
    assert _ids(db.lab.overview(u["admin"], db._own(u["admin"], "c."), limit=2)) == [o3, o6]
    waits = {name: db.lab.waiting(u[name], db._own(u[name], "c.")) for name in u}
    assert waits == {"admin": 1, "pat": 1, "pat2": 0, "rez": 0, "imu": 0, "his": 0, "oba": 0}
    db.lab.confirm(o3, u["pat"])
    assert db.lab.waiting(u["pat"], db._own(u["pat"], "c.")) == 0


def test_stamp_moves_on_every_change_of_the_register_and_of_the_lists(lab):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    sid = _service_id(db, S.LEVELS)
    case = S.new_case(db, u["pat"], "50/26", "P-50", assigned="pat")
    state = {}
    changes = [
        lambda: db.lab.add_service("Bojenje", "plain", "histo", u["his"]),
        lambda: db.lab.set_service_active(sid, False, u["his"]),
        lambda: db.lab.set_service_active(sid, True, u["his"]),
        lambda: db.lab.add_antibody("CD99", u["imu"]),
        lambda: db.lab.add_antibodies("CD1a\nCD2", u["imu"]),
        lambda: db.lab.rename_antibody(ab["CD3"], "CD3 (poli)", u["imu"]),
        lambda: db.lab.set_available(ab["ER"], False, u["imu"]),
        lambda: db.lab.set_available(ab["ER"], True, u["imu"]),
        lambda: db.lab.set_antibody_active(ab["DOG1"], False, u["imu"]),
        lambda: state.update(p=S.order(db, u["rez"], S.IHC, case, block="A", antibodies=[ab["ER"]])),
        lambda: db.lab.update_proposal(state["p"], u["rez"], block="B", antibodies=[ab["PR"]]),
        lambda: db.lab.confirm(state["p"], u["pat"]),
        lambda: db.lab.mark_printed(state["p"], u["pat"]),
        lambda: db.lab.take(state["p"], u["imu"]),
        lambda: db.lab.set_eta(state["p"], u["imu"], round_="1", day="2026-11-27"),
        lambda: db.lab.give_back(state["p"], u["imu"]),
        lambda: db.lab.take(state["p"], u["oba"]),
        lambda: db.lab.finish(state["p"], u["oba"]),
        lambda: state.update(q=S.order(db, u["pat"], H_VIEW, case, block="A")),
        lambda: db.lab.take(state["q"], u["his"]),
        lambda: db.lab.impossible(state["q"], u["his"], "nema"),
        lambda: state.update(r=S.order(db, u["rez"], H_VIEW, case, block="A")),
        lambda: db.lab.reject(state["r"], u["pat"], "ne"),
        lambda: state.update(s=S.order(db, u["pat"], H_VIEW, case, block="A")),
        lambda: db.lab.cancel(state["s"], u["pat"]),
        lambda: state.update(t=S.order(db, u["pat"], H_VIEW, case, block="A")),
        lambda: db.save(case["case_id"], {"case_number": "51/26"}, db.protocols["breast_invasive_res"], {}, "t",
                        user=u["pat"]),
        lambda: db.delete(case["case_id"], user=u["pat"]),
    ]
    for i, change in enumerate(changes):
        stamp = db.lab.stamp()
        change()
        assert db.lab.stamp() > stamp, i
    stamp = db.lab.stamp()                                              # reading changes nothing
    db.lab.board("both"), db.lab.registry(), db.lab.overview(None), db.lab.for_case(case["case_id"])
    db.lab.check_antibody_names(["X"]), db.lab.services(), db.lab.antibodies(), db.lab.history(state["p"])
    assert db.lab.stamp() == stamp


def test_history_of_one_order_from_proposal_to_hand_over(lab):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    oid = S.order(db, u["rez"], S.IHC, block="A1", antibodies=[ab["ER"]])
    db.lab.update_proposal(oid, u["rez"], block="A2", antibodies=[ab["ER"], ab["PR"]])
    db.lab.confirm(oid, u["pat"])
    db.lab.mark_printed(oid, u["pat"])
    db.lab.take(oid, u["imu"])
    db.lab.set_eta(oid, u["imu"], round_="2", day="2026-11-27")
    db.lab.finish(oid, u["imu"])
    S.order(db, u["pat"], H_VIEW, block="A")                            # another order: not in this history
    h = db.lab.history(oid)
    assert [(r["action"], r["user"]) for r in h] == [
        ("predloženo", "rez"), ("predlog izmenjen", "rez"), ("predlog potvrđen i naručeno", "pat"),
        ("odštampano u laboratoriji", "pat"), ("preuzeto", "imu"), ("predviđeno vreme", "imu"),
        ("završeno i predato", "imu")]
    assert h[2]["name"] == "dr Petar Petrović" and h[4]["name"] == "Mara Marković"
    assert h[5]["detail"] == "tura 2, 27.11.2026."
    assert [r["at"] for r in h] == sorted(r["at"] for r in h) and all(r["order_id"] == oid for r in h)


# ---------------------------------------------------------------- R6: the register
def _analysis_columns():
    return ["Imunohistohemija", "Kalup(i) na uvid (Imunolab)", "Prekalupljivanje (Imunolab)",
            "Spoljna laboratorija (Imunolab)",
            "Kalup(i) na uvid (Histolab)", "Prekalupljivanje (Histolab)", "Dodatno sečenje – nastaviti niz",
            "Dodatno sečenje – n nivoa (dubine na po 50 µm)", "Doneti rezervu nnnn/yy na uvid",
            "Doneti rezervu nnnn/yy i spremiti kasetice", "Spoljna laboratorija (Histolab)"]


SENDOUT_COLUMNS = ["Odredište", "Šalje se", "Tražena analiza", "Poslato", "Rezultat stigao", "Rezultat"]


def test_registry_header_in_the_required_order(lab):
    db, u = lab
    S.add_antibodies(db, u["imu"])
    header, rows = db.lab.registry()
    assert rows == []
    assert header[:5] == ["ID pacijenta", "PH broj", "Patolog", "Organ", "Kalup"]
    assert header[5:16] == _analysis_columns()
    assert header[-len(NATURAL):] == NATURAL                            # the antibodies at the end
    card = header[16:-len(NATURAL)]
    assert {"Naručeno", "Naručio", "Predložio", "Laboratorija", "Preuzeo", "Preuzeto", "Predviđeno", "Završio",
            "Završeno i predato", "Stanje", "Razlog"} <= set(card)
    assert card[-6:] == SENDOUT_COLUMNS == list(L.SENDOUT_COLUMNS)      # v0.38: after the card, before the antibodies
    assert len(header) == len(set(header))
    # a new analysis gets its column, a removed one keeps it
    db.lab.add_service("Bojenje po Gomoriju", "plain", "histo", u["his"])
    db.lab.set_service_active(_service_id(db, ("imuno", "Prekalupljivanje")), False, u["imu"])
    header2 = db.lab.registry()[0]
    assert header2[5:17] == _analysis_columns() + ["Bojenje po Gomoriju"]


def test_registry_rows_cells_and_card_data(lab, monkeypatch):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    case = S.new_case(db, u["pat"], "1234/26", "0012345", assigned="pat")
    ihc = S.order(db, u["pat"], S.IHC, case, block="A1", antibodies=[ab["ER"], ab["PR"]])
    lev = S.order(db, u["pat"], S.LEVELS, case, block="B2", levels=3)
    S.order(db, u["pat"], S.RESERVE, case, reserve="0977/25")
    view = S.order(db, u["pat"], H_VIEW, case, block="C3")
    db.lab.take(ihc, u["imu"])
    db.lab.set_eta(ihc, u["imu"], round_="2", day="2026-11-27")
    db.lab.finish(ihc, u["imu"])
    db.lab.take(lev, u["his"])
    db.lab.impossible(lev, u["his"], "nema tkiva")
    db.lab.mark_printed(view, u["pat"])
    header, rows = db.lab.registry()
    col = {h: i for i, h in enumerate(header)}
    assert len(rows) == 4
    by = {r[col["Kalup"]] or r[col["Doneti rezervu nnnn/yy na uvid"]]: r for r in rows}
    analyses = _analysis_columns()
    expected = {"A1": ("Imunohistohemija", 2), "B2": ("Dodatno sečenje – n nivoa (dubine na po 50 µm)", 3),
                "0977/25": ("Doneti rezervu nnnn/yy na uvid", "0977/25"), "C3": ("Kalup(i) na uvid (Histolab)", 1)}
    for key, (name, value) in expected.items():
        r = by[key]
        assert r[:4] == ["0012345", "1234/26", "dr Petar Petrović", "Dojka"]
        assert [r[col[a]] for a in analyses] == [value if a == name else None for a in analyses], key
    r = by["A1"]
    o = db.lab.get(ihc)
    assert r[col["Naručeno"]] == datetime.fromisoformat(o["ordered_at"])
    assert r[col["Preuzeto"]] == datetime.fromisoformat(o["taken_at"])
    assert r[col["Završeno i predato"]] == datetime.fromisoformat(o["done_at"])
    assert (r[col["Naručio"]], r[col["Laboratorija"]], r[col["Preuzeo"]], r[col["Završio"]]) \
        == ("dr Petar Petrović", "Imunolab", "Mara Marković", "Mara Marković")
    assert (r[col["Predviđeno"]], r[col["Stanje"]], r[col["Predložio"]]) == ("tura 2, 27.11.2026.",
                                                                            "završeno i predato", "")
    assert (r[col["ER"]], r[col["PR"]], r[col["HER2"]]) == (1, 1, None)
    r = by["B2"]
    assert (r[col["Stanje"]], r[col["Razlog"]], r[col["Laboratorija"]]) == ("nije moguće", "nema tkiva", "Histolab")
    assert all(r[col[n]] is None for n in NATURAL)
    assert by["C3"][col["Slanje"]] == "elektronski i odštampano" and by["0977/25"][col["Slanje"]] == "elektronski"
    assert by["C3"][col["Stanje"]] == "naručeno"
    # the register is read later: a predicted end of „danas” is written with its date, never as „danas”
    db.lab.take(view, u["his"])
    today = date.today()
    db.lab.set_eta(view, u["his"], day=today.isoformat(), time="14:30")
    header, rows = db.lab.registry()
    r = next(r for r in rows if r[col["Kalup"]] == "C3")
    assert r[col["Predviđeno"]] == f"{today:%d.%m.%Y}. u 14:30"


def test_registry_antibody_columns_active_and_removed_that_were_ordered(lab):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    oid = _ihc(db, u, names=("ER", "CD20"))
    db.lab.set_antibody_active(ab["ER"], False, u["imu"])               # ordered, then removed: column stays
    db.lab.set_antibody_active(ab["DOG1"], False, u["imu"])             # never ordered and removed: no column
    db.lab.rename_antibody(ab["CD20"], "CD20 (L26)", u["imu"])
    header, rows = db.lab.registry()
    expected = [n for n in NATURAL if n != "DOG1"]
    expected[expected.index("CD20")] = "CD20 (L26)"
    assert header[-len(expected):] == expected and "DOG1" not in header
    between = header[header.index("Zatvoreno") + 1:len(header) - len(expected)]
    assert between == SENDOUT_COLUMNS                 # only the send-out columns between the card and the antibodies
    assert rows[0][header.index("ER")] == 1 and rows[0][header.index("CD20 (L26)")] == 1
    assert db.lab.get(oid)["antibodies"][1]["name"] == "CD20"


def test_registry_has_a_column_for_each_of_120_antibodies(lab):
    db, u = lab
    names = [f"AB-{i}" for i in range(1, 121)]
    db.lab.add_antibody_names(list(reversed(names)), u["imu"])
    ab = S.antibodies(db)
    S.order(db, u["pat"], S.IHC, block="A", antibodies=[ab["AB-120"], ab["AB-7"]])
    header, rows = db.lab.registry()
    assert header[-120:] == names and header[5:16] == _analysis_columns()
    assert [h for h, v in zip(header[-120:], rows[0][-120:]) if v == 1] == ["AB-7", "AB-120"]


def test_registry_period_is_inclusive_by_the_day_it_was_ordered(lab, monkeypatch):
    db, u = lab
    made = {}
    for day in ("2026-11-01T09:00:00", "2026-11-15T00:00:00", "2026-11-16T23:59:59", "2026-11-30T10:00:00"):
        monkeypatch.setattr(L, "_now", lambda d=day: d)
        made[day[:10]] = S.order(db, u["pat"], H_VIEW, block=day[:10])
    monkeypatch.setattr(L, "_now", lambda: "2026-10-20T08:00:00")
    late = S.order(db, u["rez"], H_VIEW, block="proposed-in-october")
    monkeypatch.setattr(L, "_now", lambda: "2026-11-15T12:00:00")
    db.lab.confirm(late, u["pat"])                                       # it was ordered when confirmed
    blocks = lambda *a: sorted(r[4] for r in db.lab.registry(*a)[1])    # noqa: E731
    assert blocks("2026-11-15", "2026-11-16") == ["2026-11-15", "2026-11-16", "proposed-in-october"]
    assert blocks("2026-11-16") == ["2026-11-16", "2026-11-30"]
    assert blocks(None, "2026-11-01") == ["2026-11-01"]
    assert blocks("2026-10-01", "2026-10-31") == []
    assert len(blocks()) == 5


def test_registry_never_shows_proposals_but_a_cancelled_order(lab):
    db, u = lab
    pending = S.order(db, u["rez"], H_VIEW, block="P")
    rejected = S.order(db, u["rez"], H_VIEW, block="R")
    withdrawn = S.order(db, u["rez"], H_VIEW, block="W")
    db.lab.reject(rejected, u["pat"], "ne")
    db.lab.cancel(withdrawn, u["rez"])
    cancelled = S.order(db, u["pat"], H_VIEW, block="C")
    db.lab.cancel(cancelled, u["pat"])
    header, rows = db.lab.registry()
    assert [r[4] for r in rows] == ["C"]
    r = rows[0]
    assert r[header.index("Stanje")] == "otkazano"
    assert isinstance(r[header.index("Zatvoreno")], datetime) and r[header.index("Zatvorio")] == "dr Petar Petrović"
    assert pending and db.lab.get(pending)["status"] == "proposed"


def test_registry_to_xlsx_keeps_numbers_times_and_texts(lab, tmp_path):
    from openpyxl import load_workbook
    db, u = lab
    case = S.new_case(db, u["pat"], "1234/26", "0012345", assigned="pat")
    lev = S.order(db, u["pat"], S.LEVELS, case, block="=1+1", levels=3)
    view = S.order(db, u["pat"], H_VIEW, case, block="A1")
    db.lab.take(view, u["his"])
    db.lab.impossible(view, u["his"], '=HYPERLINK("http://x","klik")')
    header, rows = db.lab.registry()
    path = tmp_path / "evidencija.xlsx"
    L.registry_to_xlsx(path, header, rows)
    wb = load_workbook(path)
    try:
        ws = wb.active
        got = [[c.value for c in row] for row in ws.iter_rows()]
        assert got[0] == header and len(got) == 3
        cells = {c.column - 1: c for c in ws[2]}
        assert cells[header.index("ID pacijenta")].value == "0012345"
        assert cells[header.index("ID pacijenta")].data_type == "s"
        level = cells[header.index("Dodatno sečenje – n nivoa (dubine na po 50 µm)")]
        assert level.value == 3 and isinstance(level.value, int) and level.data_type == "n"
        ordered = cells[header.index("Naručeno")]
        assert ordered.value == datetime.fromisoformat(db.lab.get(lev)["ordered_at"])
        assert ordered.is_date and ordered.number_format == "DD.MM.YYYY HH:MM"     # a time as it is written here
        assert cells[header.index("ID pacijenta")].number_format == "@"            # text: the leading zeros stay
        block = cells[header.index("Kalup")]
        assert block.value == "=1+1" and block.data_type == "s"
        reason = {c.column - 1: c for c in ws[3]}[header.index("Razlog")]
        assert reason.value.startswith("=HYPERLINK") and reason.data_type == "s"
        assert {c.column - 1: c for c in ws[3]}[header.index("Kalup(i) na uvid (Histolab)")].value == 1
    finally:
        wb.close()
    import zipfile
    with zipfile.ZipFile(path) as z:
        sheet = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
    assert "<f>" not in sheet and "<f " not in sheet                    # no formula anywhere


def test_registry_to_xlsx_never_writes_a_formula_in_the_header(lab, tmp_path):
    from openpyxl import load_workbook
    db, u = lab
    db.lab.add_service("=Bojenje", "plain", "histo", u["his"])           # a name a laboratory may type
    S.add_antibodies(db, u["imu"], ["=CD3"])
    header, rows = db.lab.registry()
    path = tmp_path / "evidencija.xlsx"
    L.registry_to_xlsx(path, header, rows)
    wb = load_workbook(path)
    try:
        cells = {c.value: c for c in wb.active[1]}
        assert cells["=Bojenje"].data_type == "s" and cells["=CD3"].data_type == "s"
    finally:
        wb.close()


# ---------------------------------------------------------------- R5: the paper order
def test_order_html_shows_what_the_yellow_card_shows(lab, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat2"], "1234/26", "0012345", assigned="pat")
    oid = _ihc(db, u, user=u["rez"], case=case, names=("ER", "PR", "HER2", "Ki-67"), block="A1-3")
    monkeypatch.setattr(L, "_now", lambda: "2026-11-26T10:15:00")
    db.lab.confirm(oid, u["pat2"])
    html = L.order_html(db.lab.get(oid))
    for part in ("26.11.2026. 10:15", "1234/26", "0012345", "Dojka", "dr Petar Petrović", "A1-3", "Imunohistohemija",
                 "Imunolab",
                 "1.&nbsp;ER", "2.&nbsp;PR", "3.&nbsp;HER2", "4.&nbsp;Ki-67", "Antitela (4)", "dr Jelena Jovanović",
                 "predložio: dr Rade Rezident"):
        assert part in html, part
    assert "Histolab" not in html


def test_order_html_without_patient_id_and_for_histolab(lab):
    db, u = lab
    case = {"case_id": None, "case_number": "5/26", "patient_id": "", "organ": "", "pathologist": "dr Petar Petrović",
            "pathologist_user": "pat"}
    o = db.lab.get(S.order(db, u["pat"], S.LEVELS, case, block="B", levels=21))
    html = L.order_html(o)
    assert "nije upisan" in html and "Histolab" in html and "Dodatno sečenje – 21 nivo (dubine na po 50 µm)" in html
    assert "predložio" not in html and "Antitela" not in html
    reserve = L.order_html(db.lab.get(S.order(db, u["pat"], S.RESERVE, case, reserve="0977/25")))
    assert "Doneti rezervu 0977/25 na uvid" in reserve and "Kalup:" not in reserve


def test_order_html_escapes_user_text(lab):
    db, u = lab
    S.add_antibodies(db, u["imu"], ["CD<5>"])
    ab = S.antibodies(db)
    case = {"case_id": None, "case_number": "7/26 <i>", "patient_id": "<b>ID</b>", "organ": "Dojka & <čvor>",
            "pathologist": "dr <Petar>", "pathologist_user": "pat"}
    html = L.order_html(db.lab.get(S.order(db, u["pat"], S.IHC, case, block="<script>x</script>",
                                           antibodies=[ab["CD<5>"]])))
    assert "<script>" not in html and "&lt;script&gt;x&lt;/script&gt;" in html
    for raw, escaped in (("<b>ID</b>", "&lt;b&gt;ID&lt;/b&gt;"), ("Dojka & <čvor>", "Dojka &amp; &lt;čvor&gt;"),
                         ("dr <Petar>", "dr &lt;Petar&gt;"), ("CD<5>", "CD&lt;5&gt;"), ("7/26 <i>", "7/26 &lt;i&gt;")):
        assert raw not in html and escaped in html, raw


def test_mark_printed_and_what_the_texts_say_after_it(lab, monkeypatch):
    db, u = lab
    monkeypatch.setattr(L, "_now", lambda: "2026-11-26T10:15:00")
    oid = S.order(db, u["pat"], H_VIEW, block="A")
    other = S.order(db, u["pat"], H_VIEW, block="B")
    assert L.state_text(db.lab.get(oid)) == "naručeno 26.11. 10:15"
    monkeypatch.setattr(L, "_now", lambda: "2026-11-26T10:16:00")
    db.lab.mark_printed(oid, u["pat"])
    o = db.lab.get(oid)
    assert o["printed_at"] == "2026-11-26T10:16:00" and o["status"] == "ordered"
    assert L.state_text(o) == "naručeno 26.11. 10:15, odštampano u laboratoriji"
    assert db.lab.history(oid)[-1]["action"] == "odštampano u laboratoriji"
    header, rows = db.lab.registry()
    sent = {r[4]: r[header.index("Slanje")] for r in rows}
    assert sent == {"A": "elektronski i odštampano", "B": "elektronski"}
    assert db.lab.get(other)["printed_at"] is None
