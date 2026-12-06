"""Part 2 „Podsetnici”: reminders of further analyses driven by the diagnosis – rules from podsetnici.json, the
lookback in the patient's orders, the strip with „Naruči” / „Već urađeno” / „Nije potrebno”, the warning at sign-out,
and the Administrator's switches and antibody panels."""
import os
from pathlib import Path

import pytest
from PySide6.QtWidgets import QLabel

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import reminders as R  # noqa: E402
from sinoptik.db import SCHEMA_VERSION  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

import lab_support as S  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CRC = "colorectal_res"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("rem") / "base.db", protocols)


@pytest.fixture()
def env(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols)
    for name in S.ANTIBODIES + ("MLH1", "PMS2", "MSH2", "MSH6", "p16"):
        db.lab.add_antibody(name, user=u["admin"])
    return db, u


def _ihc(db):
    return next(s["id"] for s in db.lab.services() if (s["lab"], s["name"]) == S.IHC)


def _case(db, protocols, number="500/26", pid="P-1", proto=CRC, answers=None, user=None, status="draft"):
    meta = {"case_number": number, "patient_id": pid, "pathologist": ""}
    return db.save(None, meta, protocols[proto], answers or {}, "t", status, user=user)


def _order(db, u, cid, number, pid, names, user="pat"):
    ids, missing = R.match_antibodies(db.conn, names)
    assert not missing
    return db.lab.create(case_number=number, service_id=_ihc(db), user=u[user], case_id=cid, patient_id=pid,
                         block="A1", antibodies=ids, proposed=user == "rez")


# ---------------------------------------------------------------- rules (no Qt)
def test_shipped_rules_point_at_real_protocols_items_and_options(protocols):
    rules = R.load_rules()
    first = {"crc_mmr", "endometrium_mmr_p53_er", "breast_er_pr_her2_ki67", "gastric_her2", "oropharynx_p16",
             "gastritis_hp"}
    assert first < {r["id"] for r in rules} and len(rules) == len({r["id"] for r in rules}) == 18
    panels = {name for name, _ in R.SEED_PANELS + R.SEED_PANELS_2}
    for r in rules:
        assert r.get("panel") in panels or r.get("analiza"), r["id"]
        assert r["izvor"] and r["jacina"] and r["ukljuceno"] is (r["id"] in first)    # the second group ships off
        for t in r["okidaci"]:
            p = protocols[t["protokol"]]
            items = {it.id: it for sec in p.sections for it in sec.items}
            for c in t["uslovi"]:
                it = items[c["stavka"]]
                options = {o.id for o in it.options}
                assert set(c.get("bilo_koja", ())) <= options and set(c.get("nijedna", ())) <= options, (r["id"], c)


def test_triggers():
    hit = lambda proto, a: [r["id"] for r in R.triggered(proto, a)]
    assert hit(CRC, {}) == [] and hit(CRC, {"histologic_type": "adeno"}) == ["crc_mmr"]
    assert hit(CRC, {"histologic_type": "lcnec"}) == []
    assert hit("breast_invasive_res", {"histologic_type": "no_residual"}) == []
    assert hit("breast_invasive_res", {"histologic_type": "nst"}) == ["breast_er_pr_her2_ki67"]
    assert hit("esophagus", {"histologic_type": "adenocarcinoma", "tumor_site": "mid_esophagus_not_otherwise_sp"}) == []
    assert hit("esophagus", {"histologic_type": "adenocarcinoma", "tumor_site": "esophagogastric_junction"}) == \
        ["gastric_her2", "gastric_mmr_pdl1"]
    g = {"diagnosis": ["chronic_active"], "hp": "not_identified"}
    assert hit("nt_stomach_bx", g) == ["gastritis_hp"]                         # method not filled in
    assert hit("nt_stomach_bx", {**g, "hp_method": ["he"]}) == ["gastritis_hp"]
    assert hit("nt_stomach_bx", {**g, "hp_method": ["he", "giemsa"]}) == []
    assert hit("nt_stomach_bx", {**g, "hp": "present"}) == []


def test_second_group_of_rules():
    hit = lambda proto, a: [r["id"] for r in R.triggered(proto, a)]
    assert hit("breast_bmk", {"her2_by_immunohistochemistry_status": "equivocal_weak_to_moderate_com"}) == \
        ["breast_her2_ish"]
    assert hit("breast_bmk", {"her2_by_immunohistochemistry_status": "positive_circumferential_membr"}) == []
    assert hit("breast_dcis_bx", {"histologic_type": ["ductal_carcinoma_in_situ"]}) == ["dcis_er"]
    assert hit("lung", {"histologic_type": "invasive_acinar_adenocarcinoma"}) == ["lung_pdl1", "lung_alk_ros1"]
    assert hit("lung", {"histologic_type": "invasive_squamous_cell_carcino"}) == ["lung_pdl1"]
    assert hit("lung", {"histologic_type": "adenocarcinoma_in_situ_non_muc"}) == []
    assert hit("stomach", {"histologic_type": "adenocarcinoma"}) == ["gastric_her2", "gastric_mmr_pdl1"]
    assert hit("uterus", {"histologic_type": "serous_carcinoma"}) == ["endometrium_mmr_p53_er",
                                                                       "endometrium_serous_her2"]
    assert hit("skin_inv_melanoma_res", {"pt_category": "pt2a_melanoma_greater_than_1_0"}) == []
    assert hit("skin_inv_melanoma_res", {"pt_category": "pt4b_melanoma_greater_than_4_0"}) == ["melanoma_braf"]
    assert hit("skin_inv_melanoma_res", {"regional_lymph_node_status": "regional_lymph_nodes_present_t"}) == \
        ["melanoma_braf"]
    assert hit("panc_endo", {"histologic_type_and_grade": "g2_well_differentiated_neuroen"}) == ["net_ki67"]
    assert hit("ovary_ft_perit", {"histologic_type": ["high_grade_serous_carcinoma"]}) == ["ovary_hgsc_brca"]
    assert hit("ovary_ft_perit", {"histologic_type": ["clear_cell_carcinoma"]}) == ["ovary_mmr"]
    assert hit("gist_bx", {"histologic_type": "gastrointestinal_stromal_tumor_4"}) == []     # SDH-deficient
    assert hit("gist", {"histologic_type": "gastrointestinal_stromal_tumor"}) == ["gist_kit_pdgfra"]
    assert hit("thyroid", {"histologic_tumor_types_and_subtypes": "malignant_follicular_cell_deri_38"}) == \
        ["thyroid_anaplastic_braf"]


def test_rules_shipped_off_wait_for_the_administrator(env, protocols):
    db, u = env
    lung = R.rule("lung_pdl1")
    assert not R.is_on(db.conn, lung) and R.is_on(db.conn, R.rule("crc_mmr"))
    a = {"histologic_type": "invasive_acinar_adenocarcinoma"}
    cid = _case(db, protocols, "800/26", "P-20", proto="lung", answers=a)
    assert R.states(db.conn, cid, "P-20", "lung", a) == []
    R.set_rule_on(db.conn, "lung_pdl1", True)
    assert R.is_on(db.conn, lung) and R.switched_on(db.conn) == {"lung_pdl1"}
    assert [s["rule"]["id"] for s in R.states(db.conn, cid, "P-20", "lung", a)] == ["lung_pdl1"]
    R.set_rule_on(db.conn, "lung_pdl1", False)
    assert not R.is_on(db.conn, lung) and R.switched_on(db.conn) == set()
    assert R.panel_antibodies(db.conn, "ALK i ROS1") == ["ALK", "ROS1"]          # the second panels are seeded
    db.conn.execute("DELETE FROM ab_panels WHERE name='PD-L1'")
    db.conn.execute("DELETE FROM settings WHERE key=?", (R.SEEDED_KEY_2,))    # an older base: added once more
    R.create(db.conn)
    assert R.panel_antibodies(db.conn, "PD-L1") == ["PD-L1"] and R.panel_antibodies(db.conn, "MMR")


def test_tables_panels_and_switches(env):
    db, u = env
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    assert R.panel_antibodies(db.conn, "MMR") == ["MLH1", "PMS2", "MSH2", "MSH6"]
    assert R.suggestion(db.conn, R.rule("crc_mmr")) == "MMR (MLH1, PMS2, MSH2, MSH6)"
    ids, missing = R.match_antibodies(db.conn, ["ki67", "HER-2/neu", "MLH1", "Nema"])
    assert len(ids) == 3 and missing == ["Nema"]
    R.save_panel(db.conn, "Pluća", ["TTF-1", " p40 ", ""])
    assert R.panel_antibodies(db.conn, "pluća") == ["TTF-1", "p40"]
    R.save_panel(db.conn, "Pluća 2", ["TTF-1"], old_name="Pluća")
    assert R.panel_antibodies(db.conn, "Pluća") == [] and R.panel_antibodies(db.conn, "Pluća 2") == ["TTF-1"]
    with pytest.raises(ValueError, match="već postoji"):
        R.save_panel(db.conn, "MMR", ["x"], old_name="Pluća 2")
    with pytest.raises(ValueError, match="bar jedno"):
        R.save_panel(db.conn, "Prazan", [])
    R.remove_panel(db.conn, "Pluća 2")
    assert "Pluća 2" not in {p["name"] for p in R.panels(db.conn)}
    R.remove_panel(db.conn, "MMR")
    R.create(db.conn)                                             # seeded only once: a removed panel stays removed
    assert R.panel_antibodies(db.conn, "MMR") == []
    R.set_rule_on(db.conn, "crc_mmr", False)
    assert not R.is_on(db.conn, R.rule("crc_mmr")) and R.switched_off(db.conn) == {"crc_mmr"}
    R.set_rule_on(db.conn, "crc_mmr", True)
    assert R.is_on(db.conn, R.rule("crc_mmr"))


def test_lookback_answers_and_order_link(env, protocols):
    db, u = env
    a = {"histologic_type": "adeno"}
    earlier = _case(db, protocols, "400/26", "P-9", answers=a, status="final")
    cid = _case(db, protocols, "500/26", "P-9", answers=a)
    st = R.states(db.conn, cid, "P-9", CRC, a)
    assert [s["rule"]["id"] for s in st] == ["crc_mmr"] and R.unanswered(st) == st
    R.remember(db.conn, cid, st)
    assert R.records(db.conn, cid)[0]["outcome"] is None and R.records(db.conn, cid)[0]["shown_at"]
    # two orders of the earlier case hold the panel together: done before
    _order(db, u, earlier, "400/26", "P-9", ["MLH1", "PMS2"])
    assert not R.states(db.conn, cid, "P-9", CRC, a)[0]["before"]
    _order(db, u, earlier, "400/26", "P-9", ["MSH2", "MSH6", "CK20"])
    st = R.states(db.conn, cid, "P-9", CRC, a)
    assert st[0]["before"] and st[0]["found_on"] == "400/26" and R.unanswered(st) == []
    R.remember(db.conn, cid, st)
    rec = R.records(db.conn, cid)[0]
    assert rec["outcome"] == "vec_uradjeno" and rec["found_on"] == "400/26"
    # an order of this very case: ordered, and the order carries the rule
    other = _case(db, protocols, "510/26", "P-10", answers=a)
    oid = _order(db, u, other, "510/26", "P-10", ["MLH1", "PMS2", "MSH2", "MSH6"], user="rez")      # a proposal
    st = R.states(db.conn, other, "P-10", CRC, a)
    assert st[0]["own"] and st[0]["order_id"] == oid
    R.remember(db.conn, other, st)
    assert R.records(db.conn, other)[0]["outcome"] == "naruceno" and R.records(db.conn, other)[0]["order_id"] == oid
    db.lab.reject(oid, u["pat"], "ne")                            # a rejected proposal answers nothing
    third = _case(db, protocols, "520/26", "P-10", answers=a)
    assert not R.states(db.conn, third, "P-10", CRC, a)[0]["before"]


def test_manual_answers(env, protocols):
    db, u = env
    cid = _case(db, protocols, answers={"histologic_type": "adeno"})
    with pytest.raises(ValueError, match="zašto"):
        R.answer(db.conn, cid, "crc_mmr", "nije_potrebno", u["pat"], " ")
    with pytest.raises(ValueError, match="Nepoznat"):
        R.answer(db.conn, cid, "crc_mmr", "x", u["pat"])
    R.answer(db.conn, cid, "crc_mmr", "nije_potrebno", u["pat"], "urađeno u drugoj ustanovi")
    st = R.states(db.conn, cid, "P-1", CRC, {"histologic_type": "adeno"})
    assert st[0]["outcome"] == "nije_potrebno" and R.unanswered(st) == []
    rec = R.records(db.conn, cid)[0]
    assert rec["reason"] == "urađeno u drugoj ustanovi" and rec["by_name"] == "dr Petar Petrović"
    assert db.conn.execute("SELECT COUNT(*) FROM audit WHERE case_id=? AND action LIKE 'podsetnik crc_mmr:%'",
                           (cid,)).fetchone()[0] == 1
    with pytest.raises(ValueError, match="ne postoji"):
        R.answer(db.conn, 9999, "crc_mmr", "vec_uradjeno")


def test_service_rule_lookback(env, protocols):
    db, u = env
    g = {"diagnosis": ["chronic_active"], "hp": "not_identified"}
    cid = _case(db, protocols, "600/26", "P-3", proto="nt_stomach_bx", answers=g)
    r = R.rule("gastritis_hp")
    assert R.service_for(db.conn, r) is None
    sid = db.lab.add_service("Giemsa (H. pylori)", kind="plain", lab="histo", user=u["admin"])
    assert R.service_for(db.conn, r)["id"] == sid
    db.lab.create(case_number="600/26", service_id=sid, user=u["pat"], case_id=cid, patient_id="P-3", block="A1")
    assert R.states(db.conn, cid, "P-3", "nt_stomach_bx", g)[0]["own"]


# ---------------------------------------------------------------- the window (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def window(qapp, protocols, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox
    import sinoptik.ui.main_window as MW
    from sinoptik.ui import communications as comm_ui
    asked, reply, typed = [], {"warning": QMessageBox.Yes}, []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]) or (
        reply["warning"] if "podsetnik" in a[2] else QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (typed.pop(0), True) if typed else ("", False))
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)
    import sinoptik.ui.lab_orders as LO
    monkeypatch.setattr(LO, "ask_send", lambda *a, **k: "electronic")
    made = []

    def make(db, user):
        w = MW.MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        w.asked, w.reply, w.typed = asked, reply, typed
        made.append(w)
        return w
    yield make
    for w in made:
        comm_ui.close_offer(w)
        w.dirty = False
        w.close()
        for f in w.findChildren(MW._ActivityFilter):
            QApplication.instance().removeEventFilter(f)


def _open_crc(w, db, protocols, number="700/26", pid="P-7"):
    cid = _case(db, protocols, number, pid, answers={"histologic_type": "adeno"}, user=w.user)
    w.open_case(cid)
    w.update_preview()
    return cid


def test_strip_order_and_answers(window, env, protocols):
    db, u = env
    w = window(db, u["pat"])
    cid = _open_crc(w, db, protocols)
    strip = w.reminder_strip
    assert not strip.isHidden() and list(strip.rows) == ["crc_mmr"]
    row = strip.rows["crc_mmr"]
    assert "Podsetnik: MMR (MLH1, PMS2, MSH2, MSH6)" in row.findChildren(QLabel)[0].text()
    row.buttons["Naruči"].click()                                 # fills the order strip
    panel = w.lab_panel
    assert panel.toggle.isChecked() and panel.service.currentData()["kind"] == "antibodies"
    names = [a["name"] for a in db.lab.antibodies() if a["id"] in panel.grid.picked()]
    assert sorted(names) == ["MLH1", "MSH2", "MSH6", "PMS2"]
    panel.block.setText("A2")
    panel.send()                                                  # the doctor sends it from the strip as usual
    assert db.conn.execute("SELECT COUNT(*) FROM lab_orders WHERE case_id=?", (cid,)).fetchone()[0] == 1
    assert strip.isHidden() and R.records(db.conn, cid)[0]["outcome"] == "naruceno"
    # „Nije potrebno” with a reason, „Već urađeno”
    c2 = _open_crc(w, db, protocols, "710/26", "P-8")
    w.typed.append("rađeno ranije u drugoj ustanovi")
    w.reminder_strip.rows["crc_mmr"].buttons["Nije potrebno"].click()
    assert R.records(db.conn, c2)[0]["outcome"] == "nije_potrebno" and w.reminder_strip.isHidden()
    c3 = _open_crc(w, db, protocols, "720/26", "P-8b")
    w.reminder_strip.rows["crc_mmr"].buttons["Već urađeno"].click()
    assert R.records(db.conn, c3)[0]["outcome"] == "vec_uradjeno"


def test_done_before_shows_and_new_case_asks_to_save(window, env, protocols):
    db, u = env
    earlier = _case(db, protocols, "300/26", "P-4", answers={"histologic_type": "adeno"}, status="final")
    _order(db, u, earlier, "300/26", "P-4", ["MLH1", "PMS2", "MSH2", "MSH6"])
    w = window(db, u["pat"])
    _open_crc(w, db, protocols, "730/26", "P-4")
    row = w.reminder_strip.rows["crc_mmr"]
    assert "već urađeno na 300/26" in row.findChildren(QLabel)[0].text() and row.buttons == {}
    w.new_case(ask=False)
    from PySide6.QtCore import Qt
    w.f_protocol.setCurrentIndex(w.f_protocol.findData(CRC, Qt.UserRole))
    w._protocol_changed(0)
    w.answers["histologic_type"] = "mucinous"
    w.update_preview()
    row = w.reminder_strip.rows["crc_mmr"]
    assert not row.buttons["Naruči"].isEnabled()                 # an unsaved case: answered once it is saved


def test_sign_out_warns_never_blocks(window, env, protocols):
    db, u = env
    from PySide6.QtWidgets import QMessageBox
    w = window(db, u["pat"])
    cid = _open_crc(w, db, protocols, "740/26", "P-11")
    w.reply["warning"] = QMessageBox.No
    w.finalize()
    assert db.get(cid)["status"] == "draft" and any("Na podsetnik nije odgovoreno" in a for a in w.asked), w.asked
    w.reply["warning"] = QMessageBox.Yes
    w.finalize()
    assert db.get(cid)["status"] == "final" and w.reminder_strip.isHidden()
    R.set_rule_on(db.conn, "crc_mmr", False)                      # switched off: neither strip nor warning
    w.asked.clear()
    c2 = _open_crc(w, db, protocols, "750/26", "P-12")
    assert w.reminder_strip.isHidden()
    w.reply["warning"] = QMessageBox.No
    w.finalize()
    assert db.get(c2)["status"] == "final" and not any("podsetnik" in a for a in w.asked)


def test_administrator_window(window, env):
    db, u = env
    from PySide6.QtCore import Qt
    from sinoptik.ui import reminders as UI
    w = window(db, u["admin"])
    d = UI.RemindersDialog(db, w)
    assert d.rules.rowCount() == len(R.load_rules())
    first = d.rules.item(0, 0)
    first.setCheckState(Qt.Unchecked)
    assert first.data(Qt.UserRole) in R.switched_off(db.conn)
    first.setCheckState(Qt.Checked)
    assert R.switched_off(db.conn) == set()
    d.new_panel()
    d.p_name.setText("Limfom")
    d.p_abs.setPlainText("CD3\nCD20\nCD10")
    d.save_panel()
    assert R.panel_antibodies(db.conn, "Limfom") == ["CD3", "CD20", "CD10"]
    d.remove_panel()
    assert R.panel_antibodies(db.conn, "Limfom") == []
    d.close()
