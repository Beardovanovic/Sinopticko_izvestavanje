"""v0.34: the technician's board (LabWindow) and what belongs to it.

Covers: which laboratory a board shows (R1, R2); the cards of the three columns, their texts, colours and
buttons (R3); working the cards through their buttons; the predicted end (EtaDialog); out-of-date cards and two
technicians on one card (R12); reloading, limits and the finished column (R17); the lock, the next technician's
sign-in and a changed account (R17); the database away for a moment (R17); the lists of analyses
(ServicesDialog / NewServiceDialog, R7); the laboratory field of an account (UserEditDialog, R1); and the
administrator's board opened from the reporting window (R17)."""
import os
import re
import sqlite3
from datetime import date, datetime, time, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import lab as L  # noqa: E402
from sinoptik.auth import AUTO_LOCK_MINUTES  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402


# ---------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("lab") / "base.db", protocols)


@pytest.fixture
def clock(monkeypatch):
    """sinoptik.lab._now: today from 08:00 on, one minute later at every call. clock["t"] can be moved."""
    state = {"t": datetime.combine(date.today(), time(8, 0))}

    def now():
        state["t"] += timedelta(minutes=1)
        return state["t"].isoformat(timespec="seconds")
    monkeypatch.setattr(L, "_now", now)
    return state


@pytest.fixture
def lab(base, protocols, tmp_path, clock):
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


@pytest.fixture
def said(qapp, monkeypatch):
    """Every message box and dialog the board could open answers by itself; said[] collects the texts. A test
    that needs an input dialog or a dialog's exec patches it again."""
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    import sinoptik.ui.lab_window as LW
    texts = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: texts.append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: texts.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: texts.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: texts.append(a[2]) or QMessageBox.Yes)

    def no_input(*a, **k):
        texts.append("UNEXPECTED INPUT DIALOG")
        return "", False
    monkeypatch.setattr(QInputDialog, "getText", no_input)
    monkeypatch.setattr(QInputDialog, "getMultiLineText", no_input)
    for cls in (LW.EtaDialog, LW.ServicesDialog, LW.NewServiceDialog, LW.AntibodiesDialog, LW.LoginDialog,
                LW.ChangePasswordDialog, LW.ImportAntibodiesDialog):
        monkeypatch.setattr(cls, "exec", lambda self: 0)
    return texts


@pytest.fixture
def boards(qapp, said):
    """board(db, user, standalone=True) -> LabWindow; all of them are closed at the end."""
    from PySide6.QtWidgets import QApplication
    from sinoptik.ui.lab_window import LabWindow
    made = []

    def board(db, user, standalone=True):
        w = LabWindow(db, user, standalone=standalone)
        made.append(w)
        return w
    yield board
    for w in made:
        w.close()
        f = getattr(w, "_activity", None)
        if f is not None:
            QApplication.instance().removeEventFilter(f)


# ---------------------------------------------------------------- helpers
def _plain(t: str) -> str:
    return re.sub(r"<[^>]+>", "", t).replace("&nbsp;", " ")


def _texts(card) -> list[str]:
    from PySide6.QtWidgets import QLabel
    return [_plain(lb.text()) for lb in card.findChildren(QLabel)]


def _ids(w, key) -> list[int]:
    return [c.order["id"] for c in w.columns[key].cards]


def _card(w, oid):
    for key, col in w.columns.items():
        for c in col.cards:
            if c.order["id"] == oid:
                return key, c
    return None, None


def _dm(iso: str) -> str:
    return f"{datetime.fromisoformat(iso):%d.%m.%Y. %H:%M}"


def _menu_action(card, text):
    return next(a for a in card.buttons["more"].menu().actions() if a.text() == text)


def _head(w, key) -> str:
    return w.columns[key].head.text()


def _note(w, key):
    n = w.columns[key].note
    return n.text() if not n.isHidden() else None


def _ihc(db, u, **kw):
    ab = S.add_antibodies(db, u["imu"])
    kw.setdefault("block", "A1")
    kw.setdefault("antibodies", [ab["ER"], ab["PR"]])
    return S.order(db, u["pat"], S.IHC, **kw)


def _view(db, u, labk="histo", block="B2", **kw):
    return S.order(db, u["pat"], (labk, S.BLOCK_VIEW), block=block, **kw)


def _eta_ok(monkeypatch, record=None):
    from sinoptik.ui.lab_window import EtaDialog

    def exec_(self):
        if record is not None:
            record.append(self)
        self._ok()
        return 1
    monkeypatch.setattr(EtaDialog, "exec", exec_)


def _login_as(monkeypatch, user):
    import sinoptik.ui.lab_window as LW

    class FakeLogin:
        def __init__(self, *a, **k):
            self.user = user

        def exec(self):
            return 1
    monkeypatch.setattr(LW, "LoginDialog", FakeLogin)


def _qdate(d: date):
    from PySide6.QtCore import QDate
    return QDate(d.year, d.month, d.day)


# ---------------------------------------------------------------- R1 / R2: which laboratory
def test_imunolab_technician_sees_only_imunolab_cards(lab, boards):
    from PySide6.QtWidgets import QLabel
    db, u = lab
    ihc = _ihc(db, u)
    imuno_view = _view(db, u, "imuno")
    histo_view = _view(db, u, "histo")
    w = boards(db, u["imu"])
    assert w.scope == "imuno"
    assert set(_ids(w, "ordered")) == {ihc, imuno_view} and histo_view not in _ids(w, "ordered")
    assert not w.a_scope.isVisible()                                 # no laboratory menu
    assert "Imunolab" in w.windowTitle() and "Imunolab" in _plain(w.lab_label.text())
    assert all(c.findChild(QLabel, "labTag").isHidden() for c in w.columns["ordered"].cards)


def test_histolab_technician_sees_only_histolab_cards(lab, boards):
    db, u = lab
    _ihc(db, u)
    imuno_view = _view(db, u, "imuno")
    histo_view = _view(db, u, "histo")
    levels = S.order(db, u["pat"], S.LEVELS, block="C3", levels=3)
    w = boards(db, u["his"])
    assert w.scope == "histo"
    assert set(_ids(w, "ordered")) == {histo_view, levels} and imuno_view not in _ids(w, "ordered")
    assert not w.a_scope.isVisible()
    assert w.windowTitle() == "BRPIS – Laboratorija (Histolab)" and _plain(w.lab_label.text()) == "Histolab"


@pytest.mark.parametrize("who", ["oba", "admin"])
def test_both_laboratories_get_the_menu_and_can_switch(lab, boards, who):
    from PySide6.QtWidgets import QLabel
    db, u = lab
    ihc = _ihc(db, u)
    histo_view = _view(db, u, "histo")
    w = boards(db, u[who], standalone=(who != "admin"))
    box = w.scope_box
    assert w.a_scope.isVisible()
    # cytology bench (3 Dec 2026): the administrator has it as well, and „Sve laboratorije” for all three
    together = "both" if who == "oba" else L.ALL
    assert [box.itemText(i) for i in range(box.count())] == (
        ["Imunolab", "Histolab", "Obe laboratorije"] if who == "oba" else
        ["Imunolab", "Histolab", "Citologija", "Sve laboratorije"])
    assert box.currentData() == together and w.scope == together
    assert set(_ids(w, "ordered")) == {ihc, histo_view}
    # with both laboratories shown every card says which laboratory it is for
    tags = {c.order["id"]: c.findChild(QLabel, "labTag") for c in w.columns["ordered"].cards}
    assert all(not t.isHidden() for t in tags.values())
    assert tags[ihc].text() == "Imunolab" and tags[histo_view].text() == "Histolab"
    box.setCurrentIndex(box.findData("histo"))
    box.activated.emit(box.currentIndex())                          # the user picks Histolab
    assert w.scope == "histo" and _ids(w, "ordered") == [histo_view]
    assert "Histolab" in w.windowTitle()
    assert all(c.findChild(QLabel, "labTag").isHidden() for c in w.columns["ordered"].cards)
    box.setCurrentIndex(box.findData("imuno"))
    box.activated.emit(box.currentIndex())
    assert _ids(w, "ordered") == [ihc]
    box.setCurrentIndex(box.findData(together))
    box.activated.emit(box.currentIndex())
    assert set(_ids(w, "ordered")) == {ihc, histo_view}


def test_technician_cannot_work_a_card_of_the_other_laboratory(lab, boards, said):
    db, u = lab
    histo_view = _view(db, u, "histo")
    w = boards(db, u["imu"])
    before, stamp = db.lab.get(histo_view), db.lab.stamp()
    w.take(histo_view)                                               # e.g. an id from a stale screen
    assert db.lab.get(histo_view) == before and db.lab.stamp() == stamp
    assert len(said) == 1 and "drugoj laboratorij" in said[0]


# ---------------------------------------------------------------- R3: the cards
def test_style_colours_ordered_yellow_working_yellow_to_green_done_green(lab, boards):
    from PySide6.QtGui import QColor
    from sinoptik.ui import theme
    db, u = lab
    a, b, c = _view(db, u), _view(db, u, block="B3"), _view(db, u, block="B4")
    db.lab.take(b, u["his"])
    db.lab.take(c, u["his"])
    db.lab.finish(c, u["his"])
    w = boards(db, u["his"])
    assert w.styleSheet() == ""                       # v0.55: the card colours are in the program's style (theme)
    assert 'QFrame#labCard[state="ordered"]' in theme.stylesheet(theme.LIGHT)
    assert [_card(w, x)[1].property("state") for x in (a, b, c)] == ["ordered", "working", "done"]
    assert [_card(w, x)[0] for x in (a, b, c)] == ["ordered", "working", "done"]

    def background(state, which):
        style = theme.stylesheet(which)
        m = re.search(r'QFrame#labCard\[state="%s"\]\s*\{[^}]*background:\s*(#[0-9a-fA-F]{6})' % state, style)
        assert m, state
        return QColor(m.group(1))
    yellow, green = (background(s, theme.LIGHT) for s in ("ordered", "done"))
    assert 40 <= yellow.hsvHue() <= 65 and yellow.hsvSaturation() > 60 and yellow.value() > 200
    assert 90 <= green.hsvHue() <= 150 and green.hsvSaturation() > 15 and green.value() > 180
    # Bojan, 2 Dec 2026: „U radu” goes from that yellow to that green (test_theme checks the gradient's stops)
    for which in (theme.LIGHT, theme.DARK):
        assert re.search(r'QFrame#labCard\[state="working"\]\s*\{\s*background:\s*qlineargradient',
                         theme.stylesheet(which)), which
    yellow, green = (background(s, theme.DARK) for s in ("ordered", "done"))   # dark tints
    assert 40 <= yellow.hsvHue() <= 65 and yellow.hsvSaturation() > 60 and yellow.value() < 110
    assert 90 <= green.hsvHue() <= 150 and green.hsvSaturation() > 60 and green.value() < 90


def test_ordered_card_shows_the_order(lab, boards):
    from PySide6.QtWidgets import QLabel
    db, u = lab
    case = S.new_case(db, u["pat"], "1234/26", "0012345")
    oid = _ihc(db, u, case=case, block="A1")
    w = boards(db, u["imu"])
    key, card = _card(w, oid)
    assert key == "ordered"
    t = _texts(card)
    assert t[0] == "dr Petar Petrović"                               # the pathologist on top
    assert card.findChild(QLabel, "labNumber").text() == "1234/26"
    assert "Dojka" in t
    assert "Kalup: A1" in t
    assert "ID pacijenta: 0012345" in t
    assert "Imunohistohemija (2): 1. ER, 2. PR" in t
    o = db.lab.get(oid)
    assert f"Naručeno: {_dm(o['ordered_at'])}" in t
    assert not any(x.startswith(("Preuzeo", "Predviđeno", "Završio", "Nije moguće")) for x in t)
    assert set(card.buttons) == {"take"} and card.buttons["take"].text() == "Preuzmi"
    assert card.buttons["take"].isEnabled()


def test_card_without_patient_id_and_printed_order(lab, boards):
    db, u = lab
    case = {"case_id": None, "case_number": "5/26", "patient_id": "", "organ": "Želudac",
            "pathologist": "dr Jelena Jovanović", "pathologist_user": "pat2"}
    oid = S.order(db, u["pat2"], S.LEVELS, case=case, block="C1", levels=3)
    db.lab.mark_printed(oid, u["pat2"])
    w = boards(db, u["his"])
    t = _texts(_card(w, oid)[1])
    assert t[0] == "dr Jelena Jovanović"
    assert "ID pacijenta nije upisan" in t and not any(x.startswith("ID pacijenta:") for x in t)
    assert "Dodatno sečenje – 3 nivoa (dubine na po 50 µm)" in t
    o = db.lab.get(oid)
    assert f"Naručeno: {_dm(o['ordered_at'])} · odštampano" in t


def test_working_card_shows_who_took_it_and_the_predicted_end(lab, boards):
    from PySide6.QtWidgets import QLabel
    db, u = lab
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    a = _ihc(db, u)
    b = _view(db, u, "imuno", block="K7")
    c = _view(db, u, "imuno", block="K8")
    for x in (a, b, c):
        db.lab.take(x, u["imu"])
    db.lab.set_eta(a, u["imu"], round_="2", day=tomorrow)
    db.lab.set_eta(b, u["imu"], day=date.today().isoformat(), time="14:30")
    w = boards(db, u["imu"])
    oa = db.lab.get(a)
    ta, tb, tc = (_texts(_card(w, x)[1]) for x in (a, b, c))
    assert f"Preuzeo: Mara Marković, {_dm(oa['taken_at'])}" in ta
    assert f"Naručeno: {_dm(oa['ordered_at'])}" in ta
    assert f"Predviđeno: tura 2, {date.fromisoformat(tomorrow):%d.%m.%Y.}" in ta
    assert "Predviđeno: danas u 14:30" in tb
    assert "Predviđeno vreme nije upisano" in tc
    eta_c = _card(w, c)[1].findChild(QLabel, "labEta")
    assert eta_c.property("missing") is True
    card = _card(w, a)[1]
    assert set(card.buttons) == {"finish", "eta", "staining", "stainer", "more"}
    assert card.buttons["finish"].text() == "Završeno i predato" and card.buttons["eta"].text().startswith("Predviđeno")
    assert [x.text() for x in card.buttons["more"].menu().actions()] == ["Vrati u naručene", "Nije moguće…"]
    assert not any(x.startswith("Završio") for x in ta)


def test_done_and_impossible_cards(lab, boards):
    db, u = lab
    a, b = _view(db, u), _view(db, u, block="B9")
    for x in (a, b):
        db.lab.take(x, u["his"])
    db.lab.finish(a, u["his"])
    db.lab.impossible(b, u["his"], "nema tkiva u kalupu")
    w = boards(db, u["his"])
    assert set(_ids(w, "done")) == {a, b}
    ka, ca = _card(w, a)
    kb, cb = _card(w, b)
    oa, ob = db.lab.get(a), db.lab.get(b)
    ta, tb = _texts(ca), _texts(cb)
    assert f"Preuzeo: Hana Histić, {_dm(oa['taken_at'])}" in ta
    assert f"Završio i predao: Hana Histić, {_dm(oa['done_at'])}" in ta
    assert not any(x.startswith("Predviđeno") for x in ta)
    assert cb.property("state") == "impossible"
    assert f"Nije moguće: nema tkiva u kalupu (Hana Histić, {_dm(ob['closed_at'])})" in tb
    assert ca.buttons == {} and cb.buttons == {}


# ---------------------------------------------------------------- working the cards with their buttons
def test_take_puts_the_card_in_work_and_asks_for_the_end(lab, boards, said, monkeypatch):
    db, u = lab
    oid = _view(db, u, "imuno")
    asked = []
    _eta_ok(monkeypatch, asked)
    w = boards(db, u["imu"])
    _card(w, oid)[1].buttons["take"].click()
    o = db.lab.get(oid)
    assert o["status"] == "working" and o["taken_by"] == "imu" and o["taken_name"] == "Mara Marković"
    assert len(asked) == 1 and asked[0].order["id"] == oid               # the predicted end was asked
    assert o["eta_kind"] == "time"                                       # ... and saved
    key, card = _card(w, oid)
    assert key == "working" and oid not in _ids(w, "ordered")
    assert any(t.startswith("Preuzeo: Mara Marković") for t in _texts(card))
    assert said == []


def test_take_without_prediction_leaves_it_empty(lab, boards, said):
    db, u = lab
    oid = _view(db, u, "imuno")
    w = boards(db, u["imu"])                                              # EtaDialog.exec answers 0 (Odustani)
    _card(w, oid)[1].buttons["take"].click()
    o = db.lab.get(oid)
    assert o["status"] == "working" and o["eta_kind"] is None
    assert "Predviđeno vreme nije upisano" in _texts(_card(w, oid)[1])


def test_finish_puts_the_card_in_the_done_column(lab, boards, said):
    db, u = lab
    oid = _view(db, u)
    db.lab.take(oid, u["his"])
    w = boards(db, u["his"])
    _card(w, oid)[1].buttons["finish"].click()
    o = db.lab.get(oid)
    assert o["status"] == "done" and o["done_by"] == "his"
    key, card = _card(w, oid)
    assert key == "done" and card.property("state") == "done"
    assert any(t.startswith("Završio i predao: Hana Histić") for t in _texts(card))
    assert said == []


def test_give_back_returns_the_card_without_technician_and_prediction(lab, boards, said):
    db, u = lab
    oid = _view(db, u)
    db.lab.take(oid, u["his"])
    db.lab.set_eta(oid, u["his"], day=date.today().isoformat(), time="15:00")
    w = boards(db, u["his"])
    _menu_action(_card(w, oid)[1], "Vrati u naručene").trigger()
    o = db.lab.get(oid)
    assert o["status"] == "ordered" and o["taken_by"] is None and o["eta_kind"] is None
    key, card = _card(w, oid)
    assert key == "ordered" and card.property("state") == "ordered"
    assert not any(t.startswith(("Preuzeo", "Predviđeno")) for t in _texts(card))
    assert said == []


def test_impossible_with_a_reason(lab, boards, said, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    db, u = lab
    oid = _view(db, u)
    db.lab.take(oid, u["his"])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("  u kalupu   više nema tkiva ", True))
    w = boards(db, u["his"])
    _menu_action(_card(w, oid)[1], "Nije moguće…").trigger()
    o = db.lab.get(oid)
    assert o["status"] == "impossible" and o["reason"] == "u kalupu više nema tkiva"
    key, card = _card(w, oid)
    assert key == "done" and card.property("state") == "impossible"
    assert any(t.startswith("Nije moguće: u kalupu više nema tkiva") for t in _texts(card))
    assert said == []


def test_impossible_cancelled_changes_nothing(lab, boards, said, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    db, u = lab
    oid = _view(db, u)
    db.lab.take(oid, u["his"])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("nema tkiva", False))
    w = boards(db, u["his"])
    before, stamp = db.lab.get(oid), db.lab.stamp()
    _menu_action(_card(w, oid)[1], "Nije moguće…").trigger()
    assert db.lab.get(oid) == before and db.lab.stamp() == stamp
    assert _card(w, oid)[0] == "working" and said == []


def test_impossible_with_empty_reason_says_so_and_changes_nothing(lab, boards, said, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    db, u = lab
    oid = _view(db, u)
    db.lab.take(oid, u["his"])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("   ", True))
    w = boards(db, u["his"])
    before, stamp = db.lab.get(oid), db.lab.stamp()
    _menu_action(_card(w, oid)[1], "Nije moguće…").trigger()
    assert db.lab.get(oid) == before and db.lab.stamp() == stamp
    assert len(said) == 1 and "razlog" in said[0].lower()
    assert _card(w, oid)[0] == "working"


# ---------------------------------------------------------------- EtaDialog
def test_eta_dialog_immunohistochemistry_asks_round_and_date_not_before_today(lab, qapp):
    from sinoptik.ui.lab_window import EtaDialog
    db, u = lab
    today = date.today()
    oid = _ihc(db, u)
    db.lab.take(oid, u["imu"])
    d = EtaDialog(db.lab.get(oid), {})
    assert d.ihc and not hasattr(d, "r_today")
    assert d.round.currentText() == "1" and d.day.date() == _qdate(today)
    assert d.day.minimumDate() == _qdate(today)
    d.day.setDate(_qdate(today - timedelta(days=3)))                   # before today is not possible
    assert d.day.date() == _qdate(today)
    d.round.setCurrentText("3")
    d.day.setDate(_qdate(today + timedelta(days=2)))
    assert d.values() == {"round_": "3", "day": (today + timedelta(days=2)).isoformat(), "time": ""}
    d._ok()
    assert d.result_values == d.values() and d.result() == 1
    # a remembered day that has passed is not offered
    d2 = EtaDialog(db.lab.get(oid), {"round": "2", "day": (today - timedelta(days=1)).isoformat()})
    assert d2.round.currentText() == "2" and d2.day.date() == _qdate(today)
    d.close(), d2.close()


def test_eta_dialog_without_a_round_saves_nothing_and_says_so(lab, boards, said, monkeypatch):
    # R3: immunohistochemistry needs the round of the day – a cleared round is not silently some round
    from sinoptik.ui.lab_window import EtaDialog
    db, u = lab
    oid = _ihc(db, u)
    db.lab.take(oid, u["imu"])

    def exec_(self):
        self.round.setCurrentText("  ")
        self._ok()
        return 1
    monkeypatch.setattr(EtaDialog, "exec", exec_)
    w = boards(db, u["imu"])
    before, stamp = db.lab.get(oid), db.lab.stamp()
    _card(w, oid)[1].buttons["eta"].click()
    assert db.lab.get(oid) == before and db.lab.stamp() == stamp
    assert len(said) == 1 and "turu" in said[0]
    assert "Predviđeno vreme nije upisano" in _texts(_card(w, oid)[1])


def test_eta_dialog_other_analyses_ask_today_or_tomorrow_with_a_time(lab, qapp):
    from PySide6.QtCore import QTime
    from sinoptik.ui.lab_window import EtaDialog
    db, u = lab
    today = date.today()
    oid = _view(db, u)
    db.lab.take(oid, u["his"])
    d = EtaDialog(db.lab.get(oid), {})
    assert not d.ihc and not hasattr(d, "round")
    assert d.r_today.text() == "Danas u" and d.r_tomorrow.text() == "Sutra u"
    assert d.r_today.isChecked() and d.t_today.isEnabled() and not d.t_tomorrow.isEnabled()
    d.t_today.setTime(QTime(16, 45))
    assert d.values() == {"round_": "", "day": today.isoformat(), "time": "16:45"}
    d.r_tomorrow.setChecked(True)
    assert d.t_tomorrow.isEnabled() and not d.t_today.isEnabled()
    assert d.values() == {"round_": "", "day": (today + timedelta(days=1)).isoformat(), "time": "09:00"}
    d.t_tomorrow.setTime(QTime(8, 30))
    assert d.values()["time"] == "08:30"
    d.close()


def test_eta_dialog_without_prediction(lab, qapp):
    from sinoptik.ui.lab_window import EtaDialog
    db, u = lab
    oid = _view(db, u)
    db.lab.take(oid, u["his"])
    d = EtaDialog(db.lab.get(oid), {})
    assert d.none_btn.text() == "Bez predviđenog vremena"
    d.none_btn.click()
    assert d.result_values == {"round_": "", "day": "", "time": ""} and d.result() == 1
    d.close()


def test_eta_dialog_opens_with_the_saved_prediction(lab, qapp):
    from PySide6.QtCore import QTime
    from sinoptik.ui.lab_window import EtaDialog
    db, u = lab
    today = date.today()
    later = (today + timedelta(days=3)).isoformat()
    tomorrow = (today + timedelta(days=1)).isoformat()
    a = _ihc(db, u)
    b, c = _view(db, u), _view(db, u, block="B5")
    db.lab.take(a, u["imu"])
    db.lab.take(b, u["his"])
    db.lab.take(c, u["his"])
    db.lab.set_eta(a, u["imu"], round_="3", day=later)
    db.lab.set_eta(b, u["his"], day=tomorrow, time="11:15")
    db.lab.set_eta(c, u["his"], day=today.isoformat(), time="17:05")
    last = {"round": "1", "day": tomorrow, "tomorrow": False, "time_tomorrow": "10:00"}   # the order's own wins
    da = EtaDialog(db.lab.get(a), last)
    assert da.round.currentText() == "3" and da.day.date().toString("yyyy-MM-dd") == later
    db_ = EtaDialog(db.lab.get(b), last)
    assert db_.r_tomorrow.isChecked() and db_.t_tomorrow.time() == QTime(11, 15)
    assert db_.values() == {"round_": "", "day": tomorrow, "time": "11:15"}
    dc = EtaDialog(db.lab.get(c), last)
    assert dc.r_today.isChecked() and dc.t_today.time() == QTime(17, 5)
    for d in (da, db_, dc):
        d.close()


def test_without_prediction_button_removes_the_prediction(lab, boards, said, monkeypatch):
    from sinoptik.ui.lab_window import EtaDialog
    db, u = lab
    oid = _view(db, u)
    db.lab.take(oid, u["his"])
    db.lab.set_eta(oid, u["his"], day=date.today().isoformat(), time="13:00")

    def exec_(self):
        self.none_btn.click()
        return 1
    monkeypatch.setattr(EtaDialog, "exec", exec_)
    w = boards(db, u["his"])
    _card(w, oid)[1].buttons["eta"].click()
    o = db.lab.get(oid)
    assert o["eta_kind"] is None and o["eta_date"] is None and o["eta_time"] is None
    assert "Predviđeno vreme nije upisano" in _texts(_card(w, oid)[1])
    assert said == []


def test_next_card_is_offered_the_round_and_day_of_the_last_one(lab, boards, said, monkeypatch):
    from sinoptik.ui.lab_window import EtaDialog
    db, u = lab
    day = (date.today() + timedelta(days=1)).isoformat()
    a, b = _ihc(db, u), _ihc(db, u, block="A2")
    db.lab.take(a, u["imu"])
    db.lab.take(b, u["imu"])
    seen = []

    def exec_(self):
        seen.append((self.order["id"], self.round.currentText(), self.day.date().toString("yyyy-MM-dd")))
        if len(seen) == 1:
            self.round.setCurrentText("2")
            self.day.setDate(_qdate(date.fromisoformat(day)))
        self._ok()
        return 1
    monkeypatch.setattr(EtaDialog, "exec", exec_)
    w = boards(db, u["imu"])
    w.edit_eta(a, _card(w, a)[1].order)
    _card(w, b)[1].buttons["eta"].click()
    assert seen == [(a, "1", date.today().isoformat()), (b, "2", day)]
    assert (db.lab.get(b)["eta_round"], db.lab.get(b)["eta_date"]) == ("2", day)
    assert said == []


def test_next_card_is_offered_tomorrow_and_the_time_of_the_last_one(lab, boards, said, monkeypatch):
    from PySide6.QtCore import QTime
    from sinoptik.ui.lab_window import EtaDialog
    db, u = lab
    a, b = _view(db, u), _view(db, u, block="B6")
    db.lab.take(a, u["his"])
    db.lab.take(b, u["his"])
    seen = []

    def exec_(self):
        seen.append((self.r_tomorrow.isChecked(), self.t_tomorrow.time().toString("HH:mm")))
        if len(seen) == 1:
            self.r_tomorrow.setChecked(True)
            self.t_tomorrow.setTime(QTime(10, 30))
        self._ok()
        return 1
    monkeypatch.setattr(EtaDialog, "exec", exec_)
    w = boards(db, u["his"])
    _card(w, a)[1].buttons["eta"].click()
    _card(w, b)[1].buttons["eta"].click()
    assert seen == [(False, "09:00"), (True, "10:30")]
    assert db.lab.get(b)["eta_time"] == "10:30"


# ---------------------------------------------------------------- R12: out-of-date cards
def test_stale_card_given_back_and_taken_by_a_colleague_is_not_finished(lab, boards, said):
    db, u = lab
    oid = _view(db, u)
    db.lab.take(oid, u["oba"])
    w = boards(db, u["his"])
    card = _card(w, oid)[1]
    db.lab.give_back(oid, u["oba"])                                       # behind the board's back
    db.lab.take(oid, u["oba"])
    before, stamp = db.lab.get(oid), db.lab.stamp()
    card.buttons["finish"].click()
    assert db.lab.get(oid) == before and db.lab.stamp() == stamp
    assert len(said) == 1 and "u međuvremenu" in said[0] and "Olga Obe" in said[0]
    assert _card(w, oid)[1] is not card                                   # the board was read again
    assert any("Olga Obe" in t for t in _texts(_card(w, oid)[1]))


def test_stale_card_finished_by_a_colleague_is_not_given_back(lab, protocols, boards, said):
    from sinoptik.db import CaseDB
    db, u = lab
    oid = _view(db, u)
    db.lab.take(oid, u["his"])
    w = boards(db, u["his"])
    card = _card(w, oid)[1]
    other = CaseDB(db.path, protocols)                                    # another computer
    other.lab.finish(oid, other.users.get("oba"))
    other.conn.close()
    before, stamp = db.lab.get(oid), db.lab.stamp()
    _menu_action(card, "Vrati u naručene").trigger()
    assert db.lab.get(oid) == before and db.lab.stamp() == stamp
    assert len(said) == 1 and "završeno" in said[0]
    assert _card(w, oid)[0] == "done"


def test_stale_card_is_not_marked_impossible(lab, boards, said, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    db, u = lab
    oid = _view(db, u)
    db.lab.take(oid, u["his"])
    w = boards(db, u["his"])
    card = _card(w, oid)[1]
    db.lab.give_back(oid, u["his"])
    db.lab.take(oid, u["oba"])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("nema tkiva", True))
    before, stamp = db.lab.get(oid), db.lab.stamp()
    _menu_action(card, "Nije moguće…").trigger()
    assert db.lab.get(oid) == before and db.lab.stamp() == stamp
    assert len(said) == 1 and "u međuvremenu" in said[0]
    assert any("Olga Obe" in t for t in _texts(_card(w, oid)[1]))


def test_stale_card_prediction_after_a_colleague_retook_it(lab, boards, said, monkeypatch):
    db, u = lab
    oid = _view(db, u)
    db.lab.take(oid, u["his"])
    asked = []
    _eta_ok(monkeypatch, asked)
    w = boards(db, u["his"])
    card = _card(w, oid)[1]
    db.lab.give_back(oid, u["his"])
    db.lab.take(oid, u["oba"])
    before, stamp = db.lab.get(oid), db.lab.stamp()
    card.buttons["eta"].click()
    assert asked == []                                                    # no dialog for an out-of-date card
    assert db.lab.get(oid) == before and db.lab.stamp() == stamp
    assert len(said) == 1 and "u međuvremenu" in said[0] and "Olga Obe" in said[0]
    assert _card(w, oid)[1] is not card


@pytest.mark.parametrize("change, column, state_word", [("finish", "done", "završeno"),
                                                        ("give_back", "ordered", "naručeno")],
                         ids=["finished", "given_back"])
def test_stale_card_prediction_after_a_colleague_finished_it_tells_the_new_state(lab, boards, said, monkeypatch,
                                                                                 change, column, state_word):
    # R12(b): nothing happens and the technician gets the new state – also when the card left „U radu”
    # (a colleague finished it, or gave it back)
    db, u = lab
    oid = _view(db, u)
    db.lab.take(oid, u["his"])
    asked = []
    _eta_ok(monkeypatch, asked)
    w = boards(db, u["his"])
    card = _card(w, oid)[1]
    getattr(db.lab, change)(oid, u["oba"])
    before, stamp = db.lab.get(oid), db.lab.stamp()
    card.buttons["eta"].click()
    assert asked == [] and db.lab.get(oid) == before and db.lab.stamp() == stamp
    assert _card(w, oid)[0] == column                                     # reloaded
    assert len(said) == 1 and state_word in said[0]                       # ... and told what it is now


def test_two_technicians_press_take_on_the_same_card(lab, boards, said, monkeypatch):
    db, u = lab
    oid = _view(db, u)
    asked = []
    _eta_ok(monkeypatch, asked)
    w1, w2 = boards(db, u["his"]), boards(db, u["oba"])
    c1, c2 = _card(w1, oid)[1], _card(w2, oid)[1]
    c1.buttons["take"].click()
    assert db.lab.get(oid)["taken_by"] == "his" and len(asked) == 1 and said == []
    before = db.lab.get(oid)
    c2.buttons["take"].click()                                            # Olga's board still shows it yellow
    assert db.lab.get(oid) == before and len(asked) == 1
    assert len(said) == 1 and "Hana Histić" in said[0]
    assert _card(w2, oid)[0] == "working"


# ---------------------------------------------------------------- R17: reloading
def test_reload_without_change_rebuilds_nothing(lab, boards):
    db, u = lab
    a, b = _view(db, u), _view(db, u, block="B7")
    db.lab.take(b, u["his"])
    w = boards(db, u["his"])
    cards = {k: list(c.cards) for k, c in w.columns.items()}
    w.reload()
    assert all(w.columns[k].cards[i] is c for k, cs in cards.items() for i, c in enumerate(cs))
    w.reload(force=True)                                                  # read again: the same cards stay
    assert all(w.columns[k].cards[i] is c for k, cs in cards.items() for i, c in enumerate(cs))


def test_after_one_order_changes_only_its_card_is_new(lab, boards):
    db, u = lab
    a, b, c = _view(db, u), _view(db, u, block="B8"), _view(db, u, block="B9")
    db.lab.take(b, u["his"])
    db.lab.take(c, u["his"])
    w = boards(db, u["his"])
    old = {x: _card(w, x)[1] for x in (a, b, c)}
    db.lab.set_eta(b, u["his"], day=date.today().isoformat(), time="12:00")
    w.reload()
    assert _card(w, b)[1] is not old[b] and "Predviđeno: danas u 12:00" in _texts(_card(w, b)[1])
    assert _card(w, a)[1] is old[a] and _card(w, c)[1] is old[c]


def test_column_titles_show_the_totals(lab, boards):
    db, u = lab
    xs = [_view(db, u, block=f"K{i}") for i in range(6)]
    for x in xs[3:]:
        db.lab.take(x, u["his"])
    db.lab.finish(xs[5], u["his"])
    w = boards(db, u["his"])
    assert _head(w, "ordered") == "Naručene (3)"
    assert _head(w, "working") == "U radu (2)"
    assert _head(w, "done") == "Završeni preanalitički procesi (1)"
    assert _note(w, "ordered") is None
    s = S.order(db, u["pat"], S.RESERVE, reserve="0977/25")
    w.reload()
    assert _head(w, "ordered") == "Naručene (4)"
    assert "Doneti rezervu 0977/25 na uvid" in _texts(_card(w, s)[1])


def test_empty_columns_say_so(lab, boards):
    db, u = lab
    w = boards(db, u["his"])
    assert _head(w, "ordered") == "Naručene (0)" and _note(w, "ordered") == "Nema naručenih analiza."
    assert _note(w, "working") == "Nijedna kartica nije u radu."
    assert _note(w, "done") == "Nema završenih za izabrani dan."


def test_more_cards_than_the_limit(lab, boards, monkeypatch):
    db, u = lab
    xs = [_view(db, u, block=f"K{i}") for i in range(8)]
    for x in xs[5:]:
        db.lab.take(x, u["his"])
        db.lab.finish(x, u["his"])
    full = db.lab.board

    def small(*a, **k):
        k["limit"] = 2
        return full(*a, **k)
    monkeypatch.setattr(db.lab, "board", small)
    w = boards(db, u["his"])
    assert _ids(w, "ordered") == xs[:2]                                   # the oldest ones
    assert _head(w, "ordered") == "Naručene (5)"
    assert "2 od 5" in _note(w, "ordered")
    assert _ids(w, "done") == [xs[7], xs[6]]                              # the last finished ones
    assert _head(w, "done") == "Završeni preanalitički procesi (3)"
    assert "2 od 3" in _note(w, "done")
    assert _note(w, "working") == "Nijedna kartica nije u radu."


def test_finished_column_today_and_another_day(lab, boards, clock):
    db, u = lab
    today = date.today()
    yesterday = today - timedelta(days=1)
    old, new = _view(db, u, block="Y1"), _view(db, u, block="T1")
    clock["t"] = datetime.combine(yesterday, time(9, 0))
    db.lab.take(old, u["his"])
    db.lab.finish(old, u["his"])
    clock["t"] = datetime.combine(today, time(9, 0))
    db.lab.take(new, u["his"])
    db.lab.finish(new, u["his"])
    w = boards(db, u["his"])
    assert _ids(w, "done") == [new]                                       # today's by default
    assert w.done_day.date() == _qdate(today) and not w.done_today.isEnabled()
    assert _head(w, "done") == "Završeni preanalitički procesi (1)"
    w.done_day.setDate(_qdate(yesterday))
    assert _ids(w, "done") == [old]
    assert _head(w, "done") == f"Završeni preanalitički procesi – {yesterday:%d.%m.%Y.} (1)"
    assert w.done_today.isEnabled()
    w.done_today.click()
    assert w.done_day.date() == _qdate(today) and _ids(w, "done") == [new] and not w.done_today.isEnabled()


def test_finished_column_search_by_ph_number_and_patient(lab, boards, clock):
    db, u = lab
    today = date.today()

    def case(number, patient):
        return {"case_id": None, "case_number": number, "patient_id": patient, "organ": "Dojka",
                "pathologist": "dr Petar Petrović", "pathologist_user": "pat"}
    one = _view(db, u, case=case("1/26", "P-1"))
    eleven = _view(db, u, case=case("11/26", "P-11"))
    padded = _view(db, u, case=case("0001/26", "P-9"))
    clock["t"] = datetime.combine(today - timedelta(days=5), time(9, 0))  # of another day
    for x in (one, eleven, padded):
        db.lab.take(x, u["his"])
        db.lab.finish(x, u["his"])
    clock["t"] = datetime.combine(today, time(9, 0))
    w = boards(db, u["his"])
    assert _ids(w, "done") == []
    w.done_number.setText("1/26")
    w.reload(force=True)
    w._number_timer.stop()
    assert set(_ids(w, "done")) == {one, padded}
    assert _head(w, "done") == "Završeni preanalitički procesi – 1/26 (2)"
    assert not w.done_day.isEnabled() and not w.done_today.isEnabled()
    w.done_number.setText("1-26")                                         # read as 1/26
    w.reload(force=True)
    w._number_timer.stop()
    assert set(_ids(w, "done")) == {one, padded}
    w.done_number.setText("P-11")                                         # a patient ID
    w.reload(force=True)
    w._number_timer.stop()
    assert _ids(w, "done") == [eleven]
    assert _head(w, "done") == "Završeni preanalitički procesi – P-11 (1)"
    w.done_number.setText("")
    w.reload(force=True)
    w._number_timer.stop()
    assert _ids(w, "done") == [] and w.done_day.isEnabled()
    assert _head(w, "done") == "Završeni preanalitički procesi (0)"


def test_finished_column_search_without_a_hit(lab, boards):
    db, u = lab
    w = boards(db, u["his"])
    w.done_number.setText("999/26")
    w.reload(force=True)
    w._number_timer.stop()
    assert _ids(w, "done") == []
    assert _note(w, "done") == "Nema završenih kartica za „999/26”."
    assert _head(w, "done") == "Završeni preanalitički procesi – 999/26 (0)"


def test_typing_a_number_reloads_after_a_pause(lab, boards, clock, qapp):
    db, u = lab
    oid = _view(db, u, case={"case_id": None, "case_number": "42/26", "patient_id": "", "organ": "",
                             "pathologist": "dr Petar Petrović", "pathologist_user": "pat"})
    clock["t"] = datetime.combine(date.today() - timedelta(days=2), time(9, 0))
    db.lab.take(oid, u["his"])
    db.lab.finish(oid, u["his"])
    w = boards(db, u["his"])
    w.done_number.setText("42/26")
    assert w._number_timer.isActive()                                     # no read for every key
    w._number_timer.timeout.emit()
    w._number_timer.stop()
    assert _ids(w, "done") == [oid]


def test_finished_column_moves_to_the_new_day_at_midnight(lab, boards, clock):
    db, u = lab
    today = date.today()
    yesterday = today - timedelta(days=1)
    old, new = _view(db, u, block="Y1"), _view(db, u, block="T1")
    clock["t"] = datetime.combine(yesterday, time(9, 0))
    db.lab.take(old, u["his"])
    db.lab.finish(old, u["his"])
    clock["t"] = datetime.combine(today, time(0, 0))
    db.lab.take(new, u["his"])
    db.lab.finish(new, u["his"])
    w = boards(db, u["his"])
    # the board was opened yesterday and shows „today” as it was then ...
    w.done_day.setDate(_qdate(yesterday))
    assert _ids(w, "done") == [old]
    w._shown_today = yesterday                                            # ... and midnight has passed
    w.reload()
    assert w.done_day.date() == _qdate(today) and _ids(w, "done") == [new]
    assert _head(w, "done") == "Završeni preanalitički procesi (1)"
    # a day the technician picked himself stays
    w.done_day.setDate(_qdate(today - timedelta(days=3)))
    w._shown_today = yesterday
    w.reload()
    assert w.done_day.date() == _qdate(today - timedelta(days=3)) and _ids(w, "done") == []


# ---------------------------------------------------------------- R17: the lock
def test_lock_shows_the_banner_and_disables_the_buttons(lab, boards, said):
    db, u = lab
    a, b = _view(db, u), _view(db, u, block="B2")
    db.lab.take(b, u["his"])
    w = boards(db, u["his"])
    assert w.banner_box.isHidden()
    w.lock()
    assert w.locked and not w.banner_box.isHidden() and "zaključana" in w.banner.text()
    assert w.signin_btn.text() == "Prijava" and not w.signin_btn.isHidden()
    assert not _card(w, a)[1].buttons["take"].isEnabled()
    assert not any(x.isEnabled() for x in _card(w, b)[1].buttons.values())
    assert said == []


def test_locked_board_changes_nothing_and_says_it_is_locked(lab, boards, said, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    db, u = lab
    a, b = _view(db, u), _view(db, u, block="B2")
    db.lab.take(b, u["his"])
    w = boards(db, u["his"])
    w.lock()
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("nema tkiva", True))
    before, stamp = (db.lab.get(a), db.lab.get(b)), db.lab.stamp()
    card = _card(w, b)[1]
    _menu_action(card, "Vrati u naručene").trigger()                      # the menu's action, tried anyway
    assert len(said) == 1 and "zaključana" in said[0]
    w.finish(b, card.order)
    assert len(said) == 2 and "zaključana" in said[1]
    w.take(a, _card(w, a)[1].order)
    _card(w, a)[1].buttons["take"].click()
    _menu_action(_card(w, b)[1], "Nije moguće…").trigger()
    w.edit_eta(b, card.order)
    assert (db.lab.get(a), db.lab.get(b)) == before and db.lab.stamp() == stamp


def test_lock_while_the_reason_was_asked_changes_nothing(lab, boards, said, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    db, u = lab
    oid = _view(db, u)
    db.lab.take(oid, u["his"])
    w = boards(db, u["his"])

    def ask(*a, **k):
        w.lock()                                                          # 15 minutes pass while the box is open
        return "nema tkiva", True
    monkeypatch.setattr(QInputDialog, "getText", ask)
    before = db.lab.get(oid)
    _menu_action(_card(w, oid)[1], "Nije moguće…").trigger()
    assert db.lab.get(oid) == before
    assert len(said) == 1 and "zaključana" in said[0]


def test_lock_while_the_prediction_was_asked_changes_nothing(lab, boards, said, monkeypatch):
    from sinoptik.ui.lab_window import EtaDialog
    db, u = lab
    oid = _view(db, u)
    db.lab.take(oid, u["his"])
    w = boards(db, u["his"])

    def exec_(self):
        w.lock()
        self._ok()
        return 1
    monkeypatch.setattr(EtaDialog, "exec", exec_)
    before = db.lab.get(oid)
    _card(w, oid)[1].buttons["eta"].click()
    assert db.lab.get(oid) == before
    assert len(said) == 1 and "zaključana" in said[0]


def test_locked_board_still_reloads_its_cards(lab, boards):
    db, u = lab
    w = boards(db, u["his"])
    w.lock()
    oid = _view(db, u)
    w._tick()
    assert _ids(w, "ordered") == [oid]
    assert not _card(w, oid)[1].buttons["take"].isEnabled()
    # a card that a colleague's board took meanwhile comes up in „U radu” – with none of its buttons usable
    db.lab.take(oid, u["oba"])
    w._tick()
    key, card = _card(w, oid)
    assert key == "working" and set(card.buttons) == {"finish", "eta", "more"}
    assert not any(b.isEnabled() for b in card.buttons.values())


def test_locked_board_opens_no_lists_and_no_password_change(lab, boards, said, monkeypatch):
    # R17: while the board is locked its buttons do nothing until someone signs in
    import sinoptik.ui.lab_window as LW
    db, u = lab
    opened = []
    for cls in (LW.ServicesDialog, LW.AntibodiesDialog, LW.ChangePasswordDialog):
        monkeypatch.setattr(cls, "exec", lambda self, c=cls.__name__: opened.append(c) or 0)
    w = boards(db, u["imu"])
    w.lock()
    w.a_services.trigger()
    w.a_antibodies.trigger()
    w.change_password()
    assert opened == []
    _login_as(monkeypatch, u["imu"])
    w.sign_in()                                                           # signed in: the same actions work
    w.a_services.trigger()
    w.a_antibodies.trigger()
    w.change_password()
    assert opened == ["ServicesDialog", "AntibodiesDialog", "ChangePasswordDialog"]


def test_sign_in_with_a_password_to_change_needs_the_new_password_first(lab, boards, said, monkeypatch):
    import sinoptik.ui.lab_window as LW
    db, u = lab
    db.users.set_password(u["his"].id, S.PASSWORD, must_change=True)
    his = db.users.get("his")
    assert his.must_change
    oid = _view(db, u, "imuno")
    w = boards(db, u["imu"])
    w.lock()
    answers, asked = [0], []

    class FakeChange:
        def __init__(self, users, user, parent=None, forced=False):
            asked.append((user.username, forced))

        def exec(self):
            return answers[0]
    monkeypatch.setattr(LW, "ChangePasswordDialog", FakeChange)
    _login_as(monkeypatch, his)
    w.sign_in()                                                           # the new password was not set
    assert asked == [("his", True)]
    assert w.locked and w.user.username == "imu" and not _card(w, oid)[1].buttons["take"].isEnabled()
    answers[0] = 1
    w.sign_in()
    assert not w.locked and w.user.username == "his" and w.scope == "histo"


def test_sign_in_unlocks_for_the_next_technician_under_his_own_name(lab, boards, said, monkeypatch):
    db, u = lab
    imuno, histo = _view(db, u, "imuno", block="I1"), _view(db, u, "histo", block="H1")
    w = boards(db, u["imu"])
    assert _ids(w, "ordered") == [imuno]
    w.lock()
    _login_as(monkeypatch, u["his"])
    w.signin_btn.click()
    assert not w.locked and w.banner_box.isHidden()
    assert w.scope == "histo" and _ids(w, "ordered") == [histo] and "Histolab" in w.windowTitle()
    assert "Hana Histić" in w.user_btn.text()
    card = _card(w, histo)[1]
    assert card.buttons["take"].isEnabled()
    card.buttons["take"].click()
    assert db.lab.get(histo)["taken_name"] == "Hana Histić" and db.lab.get(histo)["taken_by"] == "his"
    assert said == []


def test_sign_in_unlocks_the_same_technician(lab, boards, said, monkeypatch):
    db, u = lab
    oid = _view(db, u, "imuno")
    w = boards(db, u["imu"])
    w.lock()
    _login_as(monkeypatch, u["imu"])
    w.sign_in()
    assert not w.locked and _card(w, oid)[1].buttons["take"].isEnabled()


@pytest.mark.parametrize("who", ["pat", "rez"])
def test_reporting_account_cannot_take_over_the_board(lab, boards, said, monkeypatch, who):
    db, u = lab
    oid = _view(db, u, "imuno")
    w = boards(db, u["imu"])
    w.lock()
    title, button = w.windowTitle(), w.user_btn.text()
    _login_as(monkeypatch, u[who])
    w.sign_in()
    assert len(said) == 1 and "Izveštavanje" in said[0]
    assert w.locked and not w.banner_box.isHidden() and w.user.username == "imu"
    assert w.windowTitle() == title and w.user_btn.text() == button
    assert not _card(w, oid)[1].buttons["take"].isEnabled()


def test_idle_board_locks_after_the_limit_and_not_before(lab, boards):
    db, u = lab
    w = boards(db, u["imu"])
    w.last_activity = datetime.now() - timedelta(minutes=AUTO_LOCK_MINUTES - 1)
    w._check_idle()
    assert not w.locked
    w.last_activity = datetime.now() - timedelta(minutes=AUTO_LOCK_MINUTES, seconds=5)
    w._check_idle()
    assert w.locked and not w.banner_box.isHidden()


@pytest.mark.parametrize("change", [{"active": 0}, {"lab": "histo"}, {"lab": "both"},
                                    {"role": "pathologist", "lab": None}])
def test_changed_account_locks_the_board(lab, boards, change):
    db, u = lab
    oid = _view(db, u, "imuno")
    w = boards(db, u["imu"])
    db.users.update(u["imu"].id, **change)
    w._tick()
    assert w.locked and not w.banner_box.isHidden()
    assert "isključen ili izmenjen" in w.banner.text()
    assert not _card(w, oid)[1].buttons["take"].isEnabled()


def test_corrected_name_only_refreshes_the_name(lab, boards, said):
    db, u = lab
    oid = _view(db, u, "imuno")
    w = boards(db, u["imu"])
    db.users.update(u["imu"].id, full_name="Mara Marković Ilić")
    w._tick()
    assert not w.locked and w.banner_box.isHidden()
    assert "Mara Marković Ilić" in w.user_btn.text()
    _card(w, oid)[1].buttons["take"].click()
    assert db.lab.get(oid)["taken_name"] == "Mara Marković Ilić"


def test_lock_closes_a_dialog_of_the_board_left_open(lab, boards, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QDialog
    from sinoptik.ui.lab_window import ServicesDialog
    db, u = lab
    w = boards(db, u["his"])
    d = ServicesDialog(db, u["his"], w.scope, w)
    d.setWindowModality(Qt.ApplicationModal)
    d.show()
    qapp.processEvents()
    try:
        assert QApplication.activeModalWidget() is d
        w.lock()
        assert not d.isVisible() and d.result() == QDialog.Rejected
    finally:
        d.close()
        qapp.processEvents()


def test_lock_leaves_a_dialog_that_is_not_the_boards(lab, boards, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QDialog
    db, u = lab
    w = boards(db, u["his"])
    d = QDialog()
    d.setWindowModality(Qt.ApplicationModal)
    d.show()
    qapp.processEvents()
    try:
        assert QApplication.activeModalWidget() is d
        w.lock()
        assert w.locked and d.isVisible()
    finally:
        d.close()
        qapp.processEvents()


def test_administrators_board_never_locks_and_has_no_user_menu(lab, boards, said):
    db, u = lab
    oid = _view(db, u)
    w = boards(db, u["admin"], standalone=False)
    assert not w.a_user.isVisible()
    w.lock()
    w.last_activity = datetime.now() - timedelta(minutes=AUTO_LOCK_MINUTES + 30)
    w._check_idle()
    w._tick()
    assert not w.locked and w.banner_box.isHidden()
    card = _card(w, oid)[1]
    assert card.buttons["take"].isEnabled()
    card.buttons["take"].click()
    assert db.lab.get(oid)["taken_by"] == "admin" and said == []


def test_technicians_board_has_the_user_menu(lab, boards):
    db, u = lab
    w = boards(db, u["oba"])
    assert w.a_user.isVisible()
    assert "Olga Obe" in w.user_btn.text() and "Laboratorijski tehničar (Imunolab i Histolab)" in w.user_btn.text()


# ---------------------------------------------------------------- R17: the database away for a moment
@pytest.mark.parametrize("action", ["take", "finish", "set_eta", "give_back", "impossible"])
def test_database_away_during_an_action(lab, boards, said, monkeypatch, action):
    from PySide6.QtWidgets import QInputDialog
    from sinoptik.ui.lab_window import DB_AWAY
    db, u = lab
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("nema tkiva", True))
    ordered, working = _view(db, u, block="O1"), _view(db, u, block="W1")
    db.lab.take(working, u["his"])
    _eta_ok(monkeypatch)
    w = boards(db, u["his"])

    def away(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(db.lab, action, away)
    before, stamp = (db.lab.get(ordered), db.lab.get(working)), db.lab.stamp()
    if action == "take":
        _card(w, ordered)[1].buttons["take"].click()
    elif action == "finish":
        _card(w, working)[1].buttons["finish"].click()
    elif action == "set_eta":
        _card(w, working)[1].buttons["eta"].click()
    else:
        _menu_action(_card(w, working)[1], "Vrati u naručene" if action == "give_back" else "Nije moguće…").trigger()
    assert said == [DB_AWAY] and said[0].startswith("Baza trenutno nije dostupna")
    assert (db.lab.get(ordered), db.lab.get(working)) == before and db.lab.stamp() == stamp
    assert _card(w, ordered)[0] == "ordered" and _card(w, working)[0] == "working"


def test_database_away_during_a_reload(lab, boards, said, monkeypatch):
    db, u = lab
    first = _view(db, u, block="F1")
    w = boards(db, u["his"])
    full, state = db.lab.board, {"away": True}

    def board(*a, **k):
        if state["away"]:
            raise sqlite3.OperationalError("disk I/O error")
        return full(*a, **k)
    monkeypatch.setattr(db.lab, "board", board)
    w.reload(force=True)                                                  # no exception
    assert "Baza trenutno nije dostupna" in w.statusBar().currentMessage()
    assert _ids(w, "ordered") == [first] and said == []
    second = _view(db, u, block="F2")
    state["away"] = False
    w.reload()
    assert _ids(w, "ordered") == [first, second]
    assert "Baza trenutno nije dostupna" not in w.statusBar().currentMessage()


def test_a_change_missed_while_the_database_was_away_is_shown_at_the_next_reload(lab, boards, monkeypatch):
    # R17: the board shows the register as it is – a change that happened just before a failed read must come up
    # at the next ordinary reload, even when nothing else changes in the register afterwards
    db, u = lab
    first = _view(db, u, block="F1")
    w = boards(db, u["his"])
    second = _view(db, u, block="F2")                                     # changed ...
    full, state = db.lab.board, {"away": True}

    def board(*a, **k):
        if state["away"]:
            raise sqlite3.OperationalError("disk I/O error")
        return full(*a, **k)
    monkeypatch.setattr(db.lab, "board", board)
    w.reload()                                                            # ... but the read failed
    assert _ids(w, "ordered") == [first]
    state["away"] = False
    stamp = db.lab.stamp()
    w.reload()                                                            # nothing new in the register since then
    assert db.lab.stamp() == stamp
    assert _ids(w, "ordered") == [first, second]


def test_reload_reads_the_register_only_when_it_changed(lab, boards, monkeypatch):
    # R17: the board reloads by itself only when the register changed (the 20-second tick on every lab PC)
    db, u = lab
    _view(db, u)
    full, reads = db.lab.board, []

    def counted(*a, **k):
        reads.append(1)
        return full(*a, **k)
    monkeypatch.setattr(db.lab, "board", counted)
    w = boards(db, u["his"])
    n = len(reads)
    w.reload()
    w._tick()
    assert len(reads) == n                                                # nothing changed: not read again
    _view(db, u, block="B5")
    w._tick()
    assert len(reads) == n + 1 and _head(w, "ordered") == "Naručene (2)"


# ---------------------------------------------------------------- R7: the lists of analyses
@pytest.mark.parametrize("who, antibodies", [("imu", True), ("his", False), ("oba", True), ("admin", True)])
def test_lists_offered_on_the_board(lab, boards, who, antibodies):
    db, u = lab
    w = boards(db, u[who], standalone=(who != "admin"))
    assert w.a_services.isVisible()
    assert w.a_antibodies.isVisible() is antibodies


def test_analyses_button_opens_the_dialog_for_the_shown_laboratory(lab, boards, monkeypatch):
    from sinoptik.ui.lab_window import ServicesDialog
    db, u = lab
    opened = []
    monkeypatch.setattr(ServicesDialog, "exec", lambda self: opened.append((self.user.username, self.current_lab)) or 0)
    w = boards(db, u["his"])
    w.a_services.trigger()
    assert opened == [("his", "histo")]


def test_services_dialog_lists_every_analysis(lab, qapp, said):
    from sinoptik.ui.lab_window import ServicesDialog
    db, u = lab
    d = ServicesDialog(db, u["imu"])
    rows = [tuple(d.table.item(i, j).text() for j in range(4)) for i in range(d.table.rowCount())]
    assert [d.table.horizontalHeaderItem(j).text() for j in range(4)] == ["Analiza", "Laboratorija", "Lekar upisuje",
                                                                          "U ponudi"]
    assert len(L.SEED_SERVICES) == 9 and len(rows) == 11                 # and „Spoljna laboratorija” for each (v0.38)
    assert rows[0] == ("Imunohistohemija", "Imunolab", "kalup i antitela", "da")
    assert ("Kalup(i) na uvid", "Imunolab", "kalup", "da") in rows
    assert ("Kalup(i) na uvid", "Histolab", "kalup", "da") in rows
    assert ("Dodatno sečenje – n nivoa (dubine na po 50 µm)", "Histolab", "kalup i broj nivoa", "da") in rows
    assert ("Doneti rezervu nnnn/yy na uvid", "Histolab", "broj slučaja (rezerva)", "da") in rows
    assert [r[1] for r in rows] == ["Imunolab"] * 4 + ["Histolab"] * 7   # Imunolab first
    sendout = ("Spoljna laboratorija", "kalup, šta se šalje, odredište i traženu analizu", "da")
    assert rows[3] == (sendout[0], "Imunolab", *sendout[1:]) and rows[10] == (sendout[0], "Histolab", *sendout[1:])
    # an analysis taken out of the offer is still listed, as not on offer
    db.lab.set_service_active(S.services(db)[S.LEVELS], False, u["his"])
    d.refresh()
    rows = [tuple(d.table.item(i, j).text() for j in range(4)) for i in range(d.table.rowCount())]
    assert ("Dodatno sečenje – n nivoa (dubine na po 50 µm)", "Histolab", "kalup i broj nivoa", "ne") in rows
    d.close()


def _row_of(d, labname, name):
    return next(i for i in range(d.table.rowCount())
                if d.table.item(i, 0).text() == name and d.table.item(i, 1).text() == labname)


def test_services_dialog_offer_only_of_the_own_laboratory(lab, qapp, said):
    from sinoptik.ui.lab_window import ServicesDialog
    db, u = lab
    d = ServicesDialog(db, u["imu"], "imuno")
    d.table.setCurrentCell(_row_of(d, "Histolab", S.BLOCK_VIEW), 0)
    assert not d.toggle_btn.isEnabled() and d.toggle_btn.toolTip() == "Ovu analizu radi druga laboratorija."
    stamp = db.lab.stamp()
    d.toggle()                                                            # also refused when called directly
    assert ("histo", S.BLOCK_VIEW) in S.services(db) and db.lab.stamp() == stamp
    assert len(said) == 1 and "druga laboratorija" in said[0]
    del said[:]
    i = _row_of(d, "Imunolab", S.BLOCK_VIEW)
    d.table.setCurrentCell(i, 0)
    assert d.toggle_btn.isEnabled() and d.toggle_btn.text() == "Ukloni iz ponude" and d.toggle_btn.toolTip() == ""
    d.toggle_btn.click()
    assert ("imuno", S.BLOCK_VIEW) not in S.services(db) and ("histo", S.BLOCK_VIEW) in S.services(db)
    i = _row_of(d, "Imunolab", S.BLOCK_VIEW)
    assert d.table.item(i, 3).text() == "ne"
    d.table.setCurrentCell(i, 0)
    assert d.toggle_btn.text() == "Vrati u ponudu"
    d.toggle_btn.click()
    assert ("imuno", S.BLOCK_VIEW) in S.services(db) and said == []
    d.close()


def _new_service(monkeypatch, name, kind, labk, record):
    from sinoptik.ui.lab_window import NewServiceDialog

    def exec_(self):
        record.append({"labs": [self.lab.itemData(i) for i in range(self.lab.count())],
                       "lab_texts": [self.lab.itemText(i) for i in range(self.lab.count())],
                       "current": self.lab.currentData(),
                       "kinds": [self.kind.itemData(i) for i in range(self.kind.count())]})
        if len(record) > 1:                                               # the second time: Odustani
            return 0
        self.name.setText(name)
        self.kind.setCurrentIndex(self.kind.findData(kind))
        self.lab.setCurrentIndex(self.lab.findData(labk))
        return 1
    monkeypatch.setattr(NewServiceDialog, "exec", exec_)


def test_new_analysis_offers_only_the_own_laboratories_and_three_kinds(lab, qapp, said, monkeypatch):
    from sinoptik.ui.lab_window import ServicesDialog
    db, u = lab
    rec = []
    _new_service(monkeypatch, "Bojenje po Gomoriju", "plain", "histo", rec)
    d = ServicesDialog(db, u["his"], "histo")
    d.add()
    assert rec[0]["labs"] == ["histo"] and rec[0]["lab_texts"] == ["Histolab"]
    assert rec[0]["kinds"] == ["plain", "levels", "reserve"]
    d.close()
    rec2 = []
    _new_service(monkeypatch, "Bojenje po Gomoriju 2", "plain", "imuno", rec2)
    d = ServicesDialog(db, u["oba"], "histo")
    d.add()
    assert rec2[0]["labs"] == ["imuno", "histo"] and rec2[0]["current"] == "histo"
    d.close()


def test_new_analysis_is_in_the_doctors_menu_at_once(lab, qapp, said, monkeypatch):
    from sinoptik.ui.lab_window import ServicesDialog
    db, u = lab
    rec = []
    _new_service(monkeypatch, "  Dodatno   sečenje – n nivoa za PAS ", "levels", "histo", rec)
    d = ServicesDialog(db, u["his"], "histo")
    count = d.table.rowCount()
    d.add()
    assert len(rec) == 1 and said == []                                   # added: the dialog is not asked again
    menu = {(s["lab"], s["name"]): s for s in db.lab.services()}
    s = menu[("histo", "Dodatno sečenje – n nivoa za PAS")]
    assert s["kind"] == "levels" and s["active"] == 1
    assert d.table.rowCount() == count + 1
    assert _row_of(d, "Histolab", "Dodatno sečenje – n nivoa za PAS") >= 0
    d.close()


def test_new_analysis_with_a_name_the_laboratory_has_warns_and_adds_nothing(lab, qapp, said, monkeypatch):
    from sinoptik.ui.lab_window import ServicesDialog
    db, u = lab
    rec = []
    _new_service(monkeypatch, "prekalupljivanje", "plain", "histo", rec)
    d = ServicesDialog(db, u["his"], "histo")
    before, stamp = db.lab.services(active_only=False), db.lab.stamp()
    d.add()
    assert len(said) == 1 and "već ima" in said[0]
    assert len(rec) == 2                                                  # asked again after the warning, then given up
    assert db.lab.services(active_only=False) == before and db.lab.stamp() == stamp
    d.close()


def test_new_analysis_of_the_same_name_for_the_other_laboratory_is_allowed(lab, qapp, said, monkeypatch):
    from sinoptik.ui.lab_window import ServicesDialog
    db, u = lab
    rec = []
    _new_service(monkeypatch, "Dodatno sečenje – nastaviti niz", "plain", "imuno", rec)
    d = ServicesDialog(db, u["imu"], "imuno")
    d.add()
    assert said == [] and ("imuno", "Dodatno sečenje – nastaviti niz") in S.services(db)
    d.close()


# ---------------------------------------------------------------- the laboratory of an account (UserEditDialog)
def test_account_dialog_asks_the_laboratory_only_of_a_technician(lab, qapp):
    from sinoptik.ui.auth_dialogs import UserEditDialog
    db, u = lab
    d = UserEditDialog(db.users)
    assert d.role.currentData() == "pathologist" and d.title.text() == "dr"
    assert d.lab.isHidden() and d.lab_label.isHidden()
    d.role.setCurrentIndex(d.role.findData("technician"))
    assert not d.lab.isHidden() and not d.lab_label.isHidden()
    assert d.title.text() == ""                                           # a technician is not „dr” by default
    assert [d.lab.itemData(i) for i in range(d.lab.count())] == ["imuno", "histo", "both", "cyto"]
    d.role.setCurrentIndex(d.role.findData("resident"))
    assert d.lab.isHidden() and d.title.text() == "dr"
    e = UserEditDialog(db.users, u["his"])                                # an existing technician
    assert not e.lab.isHidden() and e.lab.currentData() == "histo" and e.title.text() == ""
    f = UserEditDialog(db.users, u["pat"])
    assert f.lab.isHidden() and f.title.text() == "dr"
    for x in (d, e, f):
        x.close()


def test_new_technician_account_gets_the_chosen_laboratory(lab, qapp):
    from sinoptik.ui.auth_dialogs import UserEditDialog
    db, u = lab
    d = UserEditDialog(db.users)
    d.username.setText("tea")
    d.full.setText("Tea Tehnić")
    d.role.setCurrentIndex(d.role.findData("technician"))
    d.lab.setCurrentIndex(d.lab.findData("both"))
    d.p1.setText(S.PASSWORD)
    d._ok()
    assert d.result() == 1 and d.err.isHidden()
    t = db.users.get("tea")
    assert (t.role, t.lab, t.title, t.display) == ("technician", "both", "", "Tea Tehnić")
    assert t.level_label == "Laboratorijski tehničar (Imunolab i Histolab)" and t.must_change
    d.close()


def test_pathologist_turned_technician_and_back(lab, qapp):
    from sinoptik.ui.auth_dialogs import UserEditDialog
    db, u = lab
    d = UserEditDialog(db.users, u["pat2"])
    d.role.setCurrentIndex(d.role.findData("technician"))
    d.lab.setCurrentIndex(d.lab.findData("histo"))
    d._ok()
    assert d.result() == 1
    p = db.users.by_id(u["pat2"].id)
    assert (p.role, p.lab) == ("technician", "histo") and L.user_labs(p) == ("histo",)
    d.close()
    d = UserEditDialog(db.users, p)
    assert d.lab.currentData() == "histo"
    d.role.setCurrentIndex(d.role.findData("pathologist"))
    d._ok()
    assert d.result() == 1
    p = db.users.by_id(u["pat2"].id)
    assert p.role == "pathologist" and p.lab == ""
    assert db.conn.execute("SELECT lab FROM users WHERE id=?", (p.id,)).fetchone()[0] is None
    d.close()


# ---------------------------------------------------------------- the administrator's board in the reporting window
@pytest.fixture
def main_windows(qapp, protocols, tmp_path, said):
    from PySide6.QtCore import QSettings
    from sinoptik.ui.main_window import MainWindow
    made = []

    def window(db, user):
        w = MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"sinoptik_board_{len(made)}.ini"), QSettings.IniFormat)
        made.append(w)
        return w
    yield window
    for w in made:
        S.close_window(w)


def test_administrator_opens_the_board_from_the_reporting_window(lab, main_windows, qapp):
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    oid = _view(db, u)
    w = main_windows(db, u["admin"])
    w.show_lab_board()
    boards_ = w.findChildren(LabWindow)
    assert len(boards_) == 1
    board = boards_[0]
    assert board.standalone is False and board.isVisible() and board.user.username == "admin"
    assert board.scope == L.ALL and _ids(board, "ordered") == [oid]       # cytology bench: the admin sees all three
    w.show_lab_board()                                                    # the same board again
    assert w.findChildren(LabWindow) == [board]
    S.close_window(w)
    assert not board.isVisible() and not board._timer.isActive()


def test_pathologist_gets_no_board(lab, main_windows):
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    w = main_windows(db, u["pat"])
    w.show_lab_board()
    assert w.findChildren(LabWindow) == []
