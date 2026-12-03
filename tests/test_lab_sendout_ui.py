"""v0.38: material sent to a laboratory outside the hospital – what the technician and the doctor see of it.

The board (sinoptik/ui/lab_window.py): the card of a send-out in each column with its texts, tint and buttons;
the dialogs „Poslato”, „Rezultat stigao” / „Ispravi rezultat” and „Spoljne laboratorije” (the two lists); the
three actions of LabWindow with a refusal, a faster colleague, an out-of-date card, the lock and the database
away.

The doctor's strip (sinoptik/ui/lab_orders.py) on a stand-in for the reporting window: the fields of a send-out,
sending and proposing, the rows of the open case, the result written by the pathologist, and „U nalaz…” – the
section „Rezultati spoljnih laboratorija” of an unsigned report and the addendum of a signed one.

And the real reporting window: the section in the preview and in the saved report, the change of protocol, the
addendum that starts with a text, and one send-out from the order to the signed report and its addendum."""
import os
import re
import sqlite3
from datetime import date, datetime, time, timedelta
from html import unescape

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import case_sections as CS  # noqa: E402
from sinoptik import lab as L  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

from PySide6.QtCore import QDate, Qt  # noqa: E402
from PySide6.QtWidgets import QComboBox, QInputDialog, QLabel, QMessageBox, QPushButton  # noqa: E402

import sinoptik.ui.lab_orders as LO  # noqa: E402
import sinoptik.ui.lab_window as LW  # noqa: E402
from sinoptik.ui.addenda import AddendumDialog  # noqa: E402
from sinoptik.ui.lab_window import DB_AWAY  # noqa: E402

SEND = ("imuno", L.SENDOUT)
HSEND = ("histo", L.SENDOUT)
SEEDED = ["EGFR", "HER2 FISH", "Konsultacija", "KRAS"]            # as the lists show them: natural order


def today() -> str:
    """Today at the moment of the call, never at import (a run that crosses midnight, v0.71.1)."""
    return date.today().isoformat()


LOCKED_NOW = "Tabla je zaključana, pa izmena nije sačuvana. Prijavite se i ponovite."
CHANGED = "Narudžbenica je u međuvremenu promenjena – sada je: "
CARD_CHANGED = "Kartica je u međuvremenu promenjena – sada je: "
TOO_LONG = "Rezultat može da ima najviše 1000 znakova (upisano je 1001). Upišite ga ukratko."
IN_REPORT = "Odeljak „Rezultati spoljnih laboratorija” je u nalazu. Sačuvajte slučaj (Ctrl+S)."
OUT_OF_REPORT = "Odeljak „Rezultati spoljnih laboratorija” je uklonjen iz nalaza. Sačuvajte slučaj (Ctrl+S)."
ASK_AGAIN = "Ovaj rezultat je već u nalazu. Dodati ga ponovo, kao dodatak?"


def ago(days: int) -> str:
    return (date.today() - timedelta(days=days)).isoformat()


def dmy(iso: str) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}."


def qdate(iso: str) -> QDate:
    return QDate.fromString(iso, Qt.ISODate)


# ---------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("lab") / "base.db", protocols)


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """Every stamp of the register one second after the previous one, starting today at 08:00 – the board shows
    what was finished on the real day."""
    t = {"now": datetime.combine(date.today(), time(8, 0))}

    def now():
        t["now"] += timedelta(seconds=1)
        return t["now"].isoformat(timespec="seconds")
    monkeypatch.setattr(L, "_now", now)
    return t


@pytest.fixture
def lab(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    try:
        db.conn.close()
    except Exception:  # noqa: BLE001 - a test let the window reconnect
        pass


class Said:
    """What the message boxes, the input dialog and the question at sending were asked, and what they answer."""

    def __init__(self):
        self.warnings, self.infos, self.questions, self.inputs, self.unexpected = [], [], [], [], []
        self.warning_reply = QMessageBox.Ok
        self.question_reply = QMessageBox.Yes
        self.input_reply = ("", False)
        self.sends = []                 # (laboratory, the order in a line) of every question at sending
        self.send_reply = "electronic"

    def messages(self):
        return self.warnings + self.infos + self.questions + self.unexpected


@pytest.fixture
def said(monkeypatch, qapp):
    """Nothing can block: every message box answers by itself, and a dialog a test did not script is recorded in
    said.unexpected and given up."""
    s = Said()
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: s.warnings.append(a[2]) or s.warning_reply)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: s.infos.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: s.warnings.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: s.questions.append(a[2]) or s.question_reply)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: s.inputs.append(a[2]) or s.input_reply)
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *a, **k: s.inputs.append(a[2]) or s.input_reply)

    def ask(parent, lab_, name, settings=None, what=""):
        s.sends.append((lab_, what))
        return s.send_reply
    monkeypatch.setattr(LO, "ask_send", ask)
    monkeypatch.setattr(LO, "print_order", lambda *a, **k: None)           # never a real printer
    monkeypatch.setattr(LO, "print_html", lambda *a, **k: None)
    monkeypatch.setattr(LO, "printer_ready", lambda name: False)
    monkeypatch.setattr(LO, "installed_printers", lambda: [])
    for cls in (LW.SentDialog, LW.ResultDialog, LW.SendoutListsDialog, LW.EtaDialog, LW.ServicesDialog,
                LW.AntibodiesDialog, LW.LoginDialog, LW.ChangePasswordDialog, LO.ReportSectionDialog, AddendumDialog):
        monkeypatch.setattr(cls, "exec", lambda self, c=cls.__name__: s.unexpected.append(f"UNEXPECTED {c}") or 0)
    return s


def script(monkeypatch, cls, *steps):
    """What the next openings of a dialog of this class do. A step gets the dialog, fills it and presses what the
    user would (d._ok(), d.ok.click(), d.reject()); exec() answers with how the dialog ended. An opening beyond
    the steps is given up. Returns the dialogs that were opened, in order."""
    opened = []

    def exec_(self):
        opened.append(self)
        self.setResult(0)
        if len(opened) <= len(steps):
            steps[len(opened) - 1](self)
        return self.result()
    monkeypatch.setattr(cls, "exec", exec_)
    return opened


@pytest.fixture
def made(qapp):
    """Closes the dialogs and stand-in windows a test made."""
    items = []
    yield items
    for w in reversed(items):
        t = getattr(w, "_timer", None)
        if t is not None:
            t.stop()
        w.close()
        w.deleteLater()
    qapp.processEvents()


@pytest.fixture
def boards(qapp, said):
    """board(db, user, standalone=True) -> LabWindow; all of them are closed at the end."""
    from PySide6.QtWidgets import QApplication
    made_ = []

    def board(db, user, standalone=True):
        w = LW.LabWindow(db, user, standalone=standalone)
        made_.append(w)
        return w
    yield board
    for w in made_:
        w.close()
        f = getattr(w, "_activity", None)
        if f is not None:
            QApplication.instance().removeEventFilter(f)


@pytest.fixture
def strips(qapp, tmp_path, said):
    """strip(db, user, case) -> a LabOrderPanel on a stand-in for the reporting window (panel.win)."""
    made_ = []

    def make(db, user, case=None):
        w = S.fake_window(db, user, tmp_path, case)
        p = LO.LabOrderPanel(w)
        w.setCentralWidget(p)
        if case is not None:
            p.set_case(case["case_id"])
        made_.append((w, p))
        return p
    yield make
    for w, p in made_:
        p._timer.stop()
        w.close()
        w.deleteLater()


@pytest.fixture
def windows(qapp, protocols, tmp_path, said, monkeypatch):
    """window(db, user) -> a real MainWindow that never touches the real settings and signs without asking for
    the password; all are closed at the end."""
    from PySide6.QtCore import QSettings
    import sinoptik.ui.main_window as MW
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)
    built = []

    def window(db, user):
        w = MW.MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"sinoptik_test_{len(built)}.ini"), QSettings.IniFormat)
        built.append(w)
        return w
    yield window
    for w in built:
        if w.lab_panel is not None:
            w.lab_panel._timer.stop()
        S.close_window(w)
    qapp.processEvents()


# ---------------------------------------------------------------- helpers
def send(db, user, case=None, service=SEND, **fields) -> int:
    """An order for a send-out: block A3, the block itself is sent, EGFR is asked for – unless said otherwise."""
    return S.order(db, user, service, case, **{"block": "A3", "material": "blocks", "request": "EGFR", **fields})


def sent(db, u, case=None, day: str = "", dest: str = "Institut X", **fields) -> int:
    """A send-out the Imunolab has sent."""
    oid = send(db, u["pat"], case, **fields)
    db.lab.send_out(oid, u["imu"], day=day, dest=dest)
    return oid


def answered(db, u, case=None, result: str = "bez mutacije", **fields) -> int:
    """A send-out whose result the Imunolab has written down."""
    oid = sent(db, u, case, **fields)
    db.lab.result_arrived(oid, u["imu"], result=result)
    return oid


def _plain(t: str) -> str:
    return unescape(re.sub(r"<[^>]+>", "", t.replace("<br>", "\n"))).replace("\xa0", " ")


def _labels(widget) -> list[str]:
    return [_plain(lb.text()) for lb in widget.findChildren(QLabel)]


def _items(combo) -> list[str]:
    return [combo.itemText(i) for i in range(combo.count())]


def _listed(d, kind: str) -> list[str]:
    return [d.lists[kind].item(i).text() for i in range(d.lists[kind].count())]


def _shown(widget) -> bool:
    return not widget.isHidden()


def _ids(w, key) -> list[int]:
    return [c.order["id"] for c in w.columns[key].cards]


def _card(w, oid):
    for key, col in w.columns.items():
        for c in col.cards:
            if c.order["id"] == oid:
                return key, c
    return None, None


def _menu(card) -> list[str]:
    return [a.text() for a in card.buttons["more"].menu().actions()]


def _menu_action(card, text):
    return next(a for a in card.buttons["more"].menu().actions() if a.text() == text)


def _choose(panel, service):
    """Picks the analysis (laboratory, name) in the strip's menu."""
    lab_, name = service
    i = next(i for i in range(panel.service.count())
             if (panel.service.itemData(i) or {}).get("lab") == lab_ and panel.service.itemData(i)["name"] == name)
    panel.service.setCurrentIndex(i)


def _rows(panel):
    out = []
    for i in range(panel.track_lay.count()):
        w = panel.track_lay.itemAt(i).widget()
        if w is not None and not isinstance(w, QLabel):
            out.append(w)
    return out


def _row_of(panel, order_id):
    rows = _rows(panel)
    assert len(rows) == len(panel.orders)
    return next(r for r, o in zip(rows, panel.orders) if o["id"] == order_id)


def _buttons(row) -> list[str]:
    return [b.text() for b in row.findChildren(QPushButton)]


def _click(row, text):
    next(b for b in row.findChildren(QPushButton) if b.text() == text).click()


def _row_text(row) -> str:
    return _plain(row.findChildren(QLabel)[0].text())


def _marks(row) -> list[str]:
    """The marks „u nalazu je raniji tekst” of a row of the strip."""
    return [lb.text() for lb in row.findChildren(QLabel) if lb.objectName() == "labStale"]


def _mark(row):
    return next(lb for lb in row.findChildren(QLabel) if lb.objectName() == "labStale")


def _pick_protocol(w, protocol_id):
    i = w.f_protocol.findData(protocol_id, Qt.UserRole)
    w.f_protocol.setCurrentIndex(i)
    w._protocol_changed(i)


def _away(*a, **k):
    raise sqlite3.OperationalError("database is locked")


def _once_away(real):
    """A method of the register that fails the first time (the share dropped) and works after that."""
    state = {"away": True}

    def call(*a, **k):
        if state["away"]:
            state["away"] = False
            raise sqlite3.OperationalError("database is locked")
        return real(*a, **k)
    return call


# ================================================================ the board: cards
def test_card_of_a_send_out_that_waits_to_be_sent(lab, boards, said):
    db, u = lab
    blank = send(db, u["pat"])
    named = send(db, u["pat"], material="both", dest="Institut <X>", request="HER2 FISH")
    w = boards(db, u["imu"])
    assert _ids(w, "ordered") == [blank, named]
    key, card = _card(w, blank)
    assert key == "ordered" and card.property("state") == "ordered"         # yellow, as every new order
    texts = _labels(card)
    assert {"dr Petar Petrović", "77/26", "Kalup: A3", "ID pacijenta: 0099"} <= set(texts)
    assert "Spoljna laboratorija: EGFR" in texts
    assert "Šalje se: kalup(i) · Odredište se upisuje pri slanju" in texts
    assert not any(t.startswith(("Poslato", "Preuzeo", "Predviđeno")) for t in texts)
    assert list(card.buttons) == ["sent", "more"] and card.buttons["sent"].text() == "Poslato…"
    assert _menu(card) == ["Nije moguće…"]                                  # nothing to give back yet
    assert all(b.isEnabled() for b in card.buttons.values())
    texts = _labels(_card(w, named)[1])
    assert "Spoljna laboratorija: HER2 FISH" in texts
    assert "Šalje se: kalup(i) i pločice · Odredište: Institut <X>" in texts
    assert said.messages() == []


def test_card_of_a_send_out_that_waits_for_its_result(lab, boards, said):
    db, u = lab
    plain = S.order(db, u["pat"], ("imuno", S.BLOCK_VIEW), block="B1")
    oid = sent(db, u, day=ago(4))
    db.lab.take(plain, u["imu"])                                            # taken after the send-out had left
    w = boards(db, u["imu"])
    assert _ids(w, "working") == [plain, oid]                               # … and still above it
    key, card = _card(w, oid)
    assert key == "working" and card.property("state") == "sent"            # its own tint
    assert _card(w, plain)[1].property("state") == "working"
    from sinoptik.ui import theme
    assert 'QFrame#labCard[state="sent"]' in theme.stylesheet(theme.LIGHT)
    texts = _labels(card)
    assert f"Poslato: {dmy(ago(4))} · Mara Marković" in texts and "Čeka se rezultat" in texts
    assert "Šalje se: kalup(i) · Odredište: Institut X" in texts
    assert not any(t.startswith(("Preuzeo", "Predviđeno")) for t in texts)   # no predicted time for what is outside
    assert list(card.buttons) == ["result", "more"] and card.buttons["result"].text() == "Rezultat stigao…"
    assert _menu(card) == ["Vrati u naručene", "Nije moguće…"]
    assert w.columns["working"].head.text() == "U radu (2)"


def test_card_of_a_send_out_with_its_result(lab, boards, said):
    db, u = lab
    oid = sent(db, u, S.new_case(db, u["pat"]), day=ago(9))
    db.lab.result_arrived(oid, u["pat"], day=ago(1), result="EGFR <ex 19>: delecija\nMetoda: PCR")
    w = boards(db, u["imu"])
    key, card = _card(w, oid)
    assert key == "done" and card.property("state") == "done"               # green, with the finished ones
    texts = _labels(card)
    assert f"Poslato: {dmy(ago(9))} · Mara Marković" in texts
    assert f"Rezultat stigao: {dmy(ago(1))} · upisao: dr Petar Petrović" in texts
    assert "EGFR <ex 19>: delecija\nMetoda: PCR" in texts
    assert "EGFR &lt;ex 19&gt;: delecija<br>Metoda: PCR" in [lb.text() for lb in card.findChildren(QLabel)]
    assert not any(t.startswith(("Završio i predao", "Čeka se")) for t in texts)
    assert list(card.buttons) == ["correct"] and card.buttons["correct"].text() == "Ispravi rezultat…"


def test_card_says_that_a_result_was_corrected(lab, boards, said):
    db, u = lab
    plain, fixed = answered(db, u), answered(db, u, block="B1", result="detektovana mutacija")
    db.lab.correct_result(fixed, u["oba"], result="nije detektovana mutacija")
    w = boards(db, u["imu"])
    texts = _labels(_card(w, fixed)[1])
    arrived = f"Rezultat stigao: {dmy(today())} · upisao: Mara Marković"
    corrected = f"Ispravljeno: {dmy(today())} · Olga Obe"
    assert texts[texts.index(arrived) + 1] == corrected                     # right under who wrote it first
    assert "nije detektovana mutacija" in texts and "detektovana mutacija" not in texts
    assert not any(t.startswith("Ispravljeno") for t in _labels(_card(w, plain)[1]))
    assert list(_card(w, fixed)[1].buttons) == ["correct"]


def test_card_of_a_send_out_that_was_not_possible(lab, boards, said):
    db, u = lab
    oid = sent(db, u)
    db.lab.impossible(oid, u["imu"], "pošiljka je vraćena")
    w = boards(db, u["imu"])
    key, card = _card(w, oid)
    assert key == "done" and card.property("state") == "impossible" and card.buttons == {}
    assert any(t.startswith("Nije moguće: pošiljka je vraćena (Mara Marković") for t in _labels(card))


def test_send_outs_come_to_the_board_of_the_laboratory_they_go_through(lab, boards, said):
    db, u = lab
    imuno, histo = send(db, u["pat"]), send(db, u["pat"], service=HSEND)
    assert _ids(boards(db, u["imu"]), "ordered") == [imuno]
    assert _ids(boards(db, u["his"]), "ordered") == [histo]
    both = boards(db, u["oba"])
    assert _ids(both, "ordered") == [imuno, histo]
    tags = [[lb.text() for lb in c.findChildren(QLabel) if lb.objectName() == "labTag" and _shown(lb)]
            for c in both.columns["ordered"].cards]
    assert tags == [["Imunolab"], ["Histolab"]]


def test_locked_board_does_nothing_with_a_send_out(lab, boards, said):
    db, u = lab
    waiting, out, back = send(db, u["pat"]), sent(db, u), answered(db, u)
    w = boards(db, u["imu"])
    w.lock()
    for oid in (waiting, out, back):
        assert not any(b.isEnabled() for b in _card(w, oid)[1].buttons.values())
    before, stamp = [db.lab.get(i) for i in (waiting, out, back)], db.lab.stamp()
    w.send_out(waiting, _card(w, waiting)[1].order)                         # tried anyway
    w.result_arrived(out, _card(w, out)[1].order)
    w.correct_result(back, _card(w, back)[1].order)
    w.a_sendouts.trigger()
    assert said.messages() == []                                            # no dialog was opened
    assert [db.lab.get(i) for i in (waiting, out, back)] == before and db.lab.stamp() == stamp


# ================================================================ the board: dialogs
def test_dialog_poslato_without_a_destination_from_the_doctor(lab, made):
    db, u = lab
    d = LW.SentDialog(db.lab.get(send(db, u["pat"], material="both")), ["Institut X", "Zavod Y"])
    made.append(d)
    qtoday = qdate(today())
    assert d.windowTitle() == "Poslato u spoljnu laboratoriju"
    assert "77/26 · Spoljna laboratorija: EGFR · kalup A3 · šalje se: kalup(i) i pločice" in _labels(d)
    assert d.day.date() == qtoday and d.day.maximumDate() == qtoday
    assert _items(d.dest) == ["Institut X", "Zavod Y"]
    assert d.dest.currentText() == "" and d.dest.lineEdit().maxLength() == 120
    assert d.note.text() == "Lekar nije upisao odredište – upišite ga ili izaberite sa spiska."
    d._ok()                                                                 # „Sačuvaj” without a destination
    assert d.result() == 0 and d.note.text() == "Upišite kome se materijal šalje."
    d.dest.setEditText("   ")
    d._ok()
    assert d.result() == 0 and d.note.text() == "Upišite kome se materijal šalje."
    d.dest.setEditText("Zavod Y")
    assert d.note.text() == ""                                              # the remark goes as soon as he types
    d.day.setDate(qtoday.addDays(1))
    assert d.day.date() == qtoday                                            # never a later day
    d.day.setDate(qtoday.addDays(-3))
    d._ok()
    assert d.result() == 1 and d.values() == {"day": ago(3), "dest": "Zavod Y"}


def test_dialog_poslato_with_the_doctors_destination(lab, made):
    db, u = lab
    d = LW.SentDialog(db.lab.get(send(db, u["pat"], dest="KCS – Molekularna patologija")), ["Institut X"])
    made.append(d)
    assert d.dest.currentText() == "KCS – Molekularna patologija" and d.note.text() == ""    # not on the list: kept
    d._ok()
    assert d.result() == 1 and d.values() == {"day": today(), "dest": "KCS – Molekularna patologija"}
    listed = LW.SentDialog(db.lab.get(send(db, u["pat"], dest="Zavod Y")), ["Institut X", "Zavod Y"])
    made.append(listed)
    assert listed.dest.currentText() == "Zavod Y" and listed.values()["dest"] == "Zavod Y"
    listed.dest.setCurrentIndex(0)                                          # the technician picks another one
    assert listed.values()["dest"] == "Institut X"


def test_dialog_rezultat_stigao(lab, made):
    db, u = lab
    d = LW.ResultDialog(db.lab.get(sent(db, u, day=ago(5), material="slides")))
    made.append(d)
    qtoday = qdate(today())
    assert d.windowTitle() == "Rezultat spoljne laboratorije"
    assert ("77/26 · Spoljna laboratorija: EGFR · kalup A3 · šalje se: pločice\n"
            f"Poslato: {dmy(ago(5))} – Institut X") in _labels(d)
    assert d.day.date() == qtoday and d.day.maximumDate() == qtoday and d.day.minimumDate() == qdate(ago(5))
    assert d.text.toPlainText() == ""
    assert d.note.text() == ("Patolog vidi rezultat na slučaju i može da ga prenese u nalaz. Znakova: 0 od najviše "
                             "1000.")
    d._ok()                                                                 # „Sačuvaj” without a result
    assert d.result() == 0 and d.note.text() == "Upišite rezultat koji je stigao."
    d.text.setPlainText("  EGFR: bez mutacije \n")
    assert d.note.text().endswith("Znakova: 18 od najviše 1000.")
    d.day.setDate(qtoday.addDays(-9))
    assert d.day.date() == qdate(ago(5))                                    # never before the material was sent
    d.day.setDate(qtoday.addDays(-2))
    d._ok()
    assert d.result() == 1 and d.values() == {"day": ago(2), "result": "  EGFR: bez mutacije \n"}


def test_dialog_ispravi_rezultat_starts_with_what_is_written(lab, made):
    db, u = lab
    oid = sent(db, u, day=ago(5))
    db.lab.result_arrived(oid, u["imu"], day=ago(2), result="EGFR: detektovana mutacija\nMetoda: PCR")
    d = LW.ResultDialog(db.lab.get(oid), correcting=True)
    made.append(d)
    assert d.windowTitle() == "Ispravka rezultata spoljne laboratorije"
    assert d.text.toPlainText() == "EGFR: detektovana mutacija\nMetoda: PCR" and d.day.date() == qdate(ago(2))
    assert d.day.minimumDate() == qdate(ago(5)) and d.note.text().endswith("Znakova: 38 od najviše 1000.")
    assert d.values() == {"day": ago(2), "result": "EGFR: detektovana mutacija\nMetoda: PCR"}


def test_dialog_spoljne_laboratorije_shows_the_two_lists_of_a_laboratory(lab, said, made):
    db, u = lab
    db.lab.add_sendout_item("imuno", "dest", "Institut X", u["imu"])
    db.lab.add_sendout_item("histo", "dest", "Zavod Y", u["his"])
    db.lab.add_sendout_item("histo", "request", "ALK FISH", u["his"])
    d = LW.SendoutListsDialog(db, u["imu"], "imuno")
    his = LW.SendoutListsDialog(db, u["his"], "histo")
    both = LW.SendoutListsDialog(db, u["oba"], "histo")
    admin = LW.SendoutListsDialog(db, u["admin"], "both")                   # his board showed both laboratories
    made.extend([d, his, both, admin])
    assert d.windowTitle() == "Spoljne laboratorije"
    assert _items(d.lab) == ["Imunolab"] and not d.lab.isEnabled()          # only his own laboratory
    assert _listed(d, "dest") == ["Institut X"] and _listed(d, "request") == SEEDED
    assert not d.remove_btns["dest"].isEnabled() and not d.remove_btns["request"].isEnabled()
    assert _listed(his, "dest") == ["Zavod Y"] and _listed(his, "request") == ["ALK FISH", *SEEDED]
    assert both.lab.isEnabled() and both.lab.currentData() == "histo" and _listed(both, "dest") == ["Zavod Y"]
    both.lab.setCurrentIndex(both.lab.findData("imuno"))
    assert _listed(both, "dest") == ["Institut X"] and _listed(both, "request") == SEEDED
    assert _items(admin.lab) == ["Imunolab", "Histolab"] and admin.lab.currentData() == "imuno"
    assert said.messages() == []


def test_dialog_spoljne_laboratorije_adds_and_removes(lab, said, made):
    db, u = lab
    d = LW.SendoutListsDialog(db, u["imu"], "imuno")
    made.append(d)
    said.input_reply = ("  Institut   za onkologiju ", True)
    d.add("dest")
    assert said.inputs == ["Ustanova ili laboratorija kojoj se materijal šalje:"]
    assert _listed(d, "dest") == ["Institut za onkologiju"]
    assert [i["name"] for i in db.lab.sendout_items("imuno", "dest")] == ["Institut za onkologiju"]
    said.input_reply = ("ROS1 FISH", True)
    [b for b in d.findChildren(QPushButton) if b.text() == "Dodaj…"][1].click()      # the button of the right list
    assert said.inputs[-1] == "Analiza koja se traži od spoljne laboratorije:"
    assert _listed(d, "request") == [*SEEDED, "ROS1 FISH"]
    said.input_reply = ("egfr", True)                                       # already there
    d.add("request")
    assert said.warnings == ["„EGFR” je već na spisku."] and _listed(d, "request") == [*SEEDED, "ROS1 FISH"]
    for reply in (("Zavod Y", False), ("   ", True)):                       # given up; nothing typed
        said.input_reply = reply
        d.add("dest")
    assert _listed(d, "dest") == ["Institut za onkologiju"] and len(said.warnings) == 1
    # a row has to be chosen before it is removed
    d.remove("request")
    assert _listed(d, "request") == [*SEEDED, "ROS1 FISH"]
    d.lists["request"].setCurrentRow(3)
    assert d.lists["request"].currentItem().text() == "KRAS"
    assert d.remove_btns["request"].isEnabled() and not d.remove_btns["dest"].isEnabled()
    d.remove_btns["request"].click()
    assert _listed(d, "request") == ["EGFR", "HER2 FISH", "Konsultacija", "ROS1 FISH"]
    assert [i["name"] for i in db.lab.sendout_items("imuno", "request")] == _listed(d, "request")
    assert not d.remove_btns["request"].isEnabled()                         # read again: nothing is chosen
    assert [i["name"] for i in db.lab.sendout_items("histo", "request")] == SEEDED     # the other laboratory's stay


def test_dialog_spoljne_laboratorije_while_the_database_is_away(lab, said, made, monkeypatch):
    db, u = lab
    d = LW.SendoutListsDialog(db, u["imu"], "imuno")
    made.append(d)
    monkeypatch.setattr(db.lab, "add_sendout_item", _away)
    said.input_reply = ("Institut X", True)
    d.add("dest")
    assert said.infos == [DB_AWAY] and _listed(d, "dest") == [] and said.warnings == []


# ================================================================ the board: „Poslato…”
def test_poslato_from_the_card(lab, boards, said, monkeypatch):
    db, u = lab
    db.lab.add_sendout_item("imuno", "dest", "Institut X", u["imu"])
    db.lab.add_sendout_item("histo", "dest", "Zavod Y", u["his"])
    oid = send(db, u["pat"])
    w = boards(db, u["imu"])
    opened = script(monkeypatch, LW.SentDialog, lambda d: (d.dest.setCurrentIndex(0), d._ok()))
    _card(w, oid)[1].buttons["sent"].click()
    assert len(opened) == 1 and _items(opened[0].dest) == ["Institut X"]    # the list of this laboratory
    o = db.lab.get(oid)
    assert (o["status"], o["sent_on"], o["dest"], o["taken_by"]) == ("working", today(), "Institut X", "imu")
    key, card = _card(w, oid)
    assert key == "working" and card.property("state") == "sent" and list(card.buttons) == ["result", "more"]
    assert said.messages() == []


def test_poslato_offers_the_destinations_of_the_laboratory_the_order_went_to(lab, boards, said, monkeypatch):
    db, u = lab
    db.lab.add_sendout_item("imuno", "dest", "Institut X", u["imu"])
    db.lab.add_sendout_item("histo", "dest", "Zavod Y", u["his"])
    oid = send(db, u["pat"], service=HSEND, dest="Klinika Z")
    w = boards(db, u["oba"])                                                # shows both laboratories
    opened = script(monkeypatch, LW.SentDialog, lambda d: (d.day.setDate(qdate(ago(2))), d._ok()))
    _card(w, oid)[1].buttons["sent"].click()
    assert _items(opened[0].dest) == ["Zavod Y"] and opened[0].dest.currentText() == "Klinika Z"
    o = db.lab.get(oid)
    assert (o["status"], o["sent_on"], o["dest"], o["taken_name"]) == ("working", ago(2), "Klinika Z", "Olga Obe")


def test_poslato_given_up_changes_nothing(lab, boards, said, monkeypatch):
    db, u = lab
    oid = send(db, u["pat"])
    w = boards(db, u["imu"])
    before, stamp = db.lab.get(oid), db.lab.stamp()
    opened = script(monkeypatch, LW.SentDialog, lambda d: d.reject())
    _card(w, oid)[1].buttons["sent"].click()
    assert len(opened) == 1 and db.lab.get(oid) == before and db.lab.stamp() == stamp
    opened = script(monkeypatch, LW.SentDialog, lambda d: d._ok())          # „Sačuvaj” without a destination
    _card(w, oid)[1].buttons["sent"].click()
    assert opened[0].note.text() == "Upišite kome se materijal šalje."
    assert db.lab.get(oid) == before and db.lab.stamp() == stamp and said.messages() == []
    assert _card(w, oid)[0] == "ordered"


def test_poslato_when_a_colleague_was_faster(lab, boards, said, monkeypatch):
    db, u = lab
    oid = send(db, u["pat"])
    w = boards(db, u["imu"])

    def step(d):
        db.lab.send_out(oid, u["oba"], dest="Zavod Y")                      # at the other computer, meanwhile
        d.dest.setEditText("Institut X")
        d._ok()
    opened = script(monkeypatch, LW.SentDialog, step)
    _card(w, oid)[1].buttons["sent"].click()
    assert len(opened) == 1                                                 # the dialog does not come back
    assert len(said.infos) == 1 and said.infos[0].startswith(CHANGED + "poslato ") and said.warnings == []
    o = db.lab.get(oid)
    assert (o["dest"], o["taken_by"]) == ("Zavod Y", "oba")
    assert _card(w, oid)[0] == "working"                                    # … and the board shows the new state


def test_poslato_on_a_card_that_is_out_of_date(lab, boards, said):
    db, u = lab
    oid, gone = send(db, u["pat"]), send(db, u["pat"], block="B1")
    w = boards(db, u["imu"])
    first, second = _card(w, oid)[1], _card(w, gone)[1]
    db.lab.send_out(oid, u["oba"], dest="Zavod Y")                          # the board has not reloaded yet
    first.buttons["sent"].click()
    assert said.infos == [CARD_CHANGED + L.state_text(db.lab.get(oid)) + "."] and "Zavod Y" in said.infos[0]
    assert _card(w, oid)[0] == "working"
    db.conn.execute("DELETE FROM lab_orders WHERE id=?", (gone,))
    db.conn.commit()
    w.send_out(gone, second.order)
    assert said.infos[1:] == ["Narudžbenica više ne postoji."] and said.unexpected == []
    assert _card(w, gone) == (None, None)


def test_poslato_when_the_board_locked_itself_meanwhile(lab, boards, said, monkeypatch):
    db, u = lab
    oid = send(db, u["pat"])
    w = boards(db, u["imu"])

    def step(d):
        w.lock()                                                            # 15 minutes passed with the dialog open
        d.dest.setEditText("Institut X")
        d._ok()
    opened = script(monkeypatch, LW.SentDialog, step)
    _card(w, oid)[1].buttons["sent"].click()
    assert said.infos == [LOCKED_NOW] and len(opened) == 1
    assert db.lab.get(oid)["status"] == "ordered" and db.lab.get(oid)["dest"] is None


def test_poslato_while_the_database_is_away(lab, boards, said, monkeypatch):
    db, u = lab
    oid = send(db, u["pat"])
    w = boards(db, u["imu"])
    monkeypatch.setattr(db.lab, "send_out", _once_away(db.lab.send_out))

    def step(d):
        d.dest.setEditText("Institut X")
        d._ok()
    opened = script(monkeypatch, LW.SentDialog, step, lambda d: d._ok())
    _card(w, oid)[1].buttons["sent"].click()
    assert said.infos == [DB_AWAY] and said.warnings == []
    assert len(opened) == 2 and opened[0] is opened[1]                      # the dialog came back as it was filled
    o = db.lab.get(oid)
    assert (o["status"], o["dest"]) == ("working", "Institut X")


def test_poslato_when_the_destinations_cannot_be_read(lab, boards, said, monkeypatch):
    db, u = lab
    oid = send(db, u["pat"])
    w = boards(db, u["imu"])
    monkeypatch.setattr(db.lab, "sendout_items", _away)
    _card(w, oid)[1].buttons["sent"].click()
    assert said.infos == [DB_AWAY] and said.unexpected == [] and db.lab.get(oid)["status"] == "ordered"


# ================================================================ the board: the result and its correction
def test_rezultat_stigao_from_the_card(lab, boards, said, monkeypatch):
    db, u = lab
    oid = sent(db, u, day=ago(3))
    w = boards(db, u["imu"])

    def step(d):
        d.day.setDate(qdate(ago(1)))
        d.text.setPlainText("EGFR: bez mutacije\nMetoda: PCR")
        d._ok()
    opened = script(monkeypatch, LW.ResultDialog, step)
    _card(w, oid)[1].buttons["result"].click()
    assert len(opened) == 1 and opened[0].windowTitle() == "Rezultat spoljne laboratorije"
    o = db.lab.get(oid)
    assert (o["status"], o["result_on"], o["result"], o["done_by"]) == (
        "done", ago(1), "EGFR: bez mutacije\nMetoda: PCR", "imu")
    key, card = _card(w, oid)
    assert key == "done" and list(card.buttons) == ["correct"] and said.messages() == []
    assert w.columns["working"].cards == []


def test_rezultat_that_the_register_refuses_comes_back_as_typed(lab, boards, said, monkeypatch):
    db, u = lab
    oid = sent(db, u)
    w = boards(db, u["imu"])
    long = "x" * 1001

    def too_long(d):
        d.text.setPlainText(long)
        d._ok()

    def shorter(d):
        assert d.text.toPlainText() == long                                 # what was typed is still there
        d.text.setPlainText("x" * 1000)
        d._ok()
    opened = script(monkeypatch, LW.ResultDialog, too_long, shorter)
    _card(w, oid)[1].buttons["result"].click()
    assert said.warnings == [TOO_LONG] and said.infos == []
    assert len(opened) == 2 and opened[0] is opened[1]
    o = db.lab.get(oid)
    assert o["status"] == "done" and len(o["result"]) == 1000


def test_rezultat_given_up_after_a_refusal_changes_nothing(lab, boards, said, monkeypatch):
    db, u = lab
    oid = sent(db, u)
    w = boards(db, u["imu"])
    before = db.lab.get(oid)
    opened = script(monkeypatch, LW.ResultDialog, lambda d: (d.text.setPlainText("x" * 1001), d._ok()),
                    lambda d: d.reject())
    _card(w, oid)[1].buttons["result"].click()
    assert said.warnings == [TOO_LONG] and len(opened) == 2 and db.lab.get(oid) == before
    assert _card(w, oid)[0] == "working"


def test_rezultat_on_a_card_that_is_out_of_date(lab, boards, said):
    db, u = lab
    oid = sent(db, u)
    w = boards(db, u["imu"])
    card = _card(w, oid)[1]
    db.lab.give_back(oid, u["oba"])                                         # sent by mistake …
    db.lab.send_out(oid, u["oba"], dest="Zavod Y")                          # … and sent again, by a colleague
    card.buttons["result"].click()                                          # the board has not reloaded yet
    assert said.infos == [CARD_CHANGED + L.state_text(db.lab.get(oid)) + "."] and "Zavod Y" in said.infos[0]
    card = _card(w, oid)[1]                                                 # the card as it is now
    db.lab.result_arrived(oid, u["admin"], result="upisao administrator")
    card.buttons["result"].click()
    assert said.infos[1].startswith(CARD_CHANGED + "rezultat stigao ") and said.unexpected == []
    assert db.lab.get(oid)["result"] == "upisao administrator" and _card(w, oid)[0] == "done"


def test_rezultat_when_someone_wrote_it_while_the_dialog_was_open(lab, boards, said, monkeypatch):
    db, u = lab
    oid = sent(db, u, S.new_case(db, u["pat"]))
    w = boards(db, u["imu"])

    def step(d):
        db.lab.result_arrived(oid, u["pat"], result="upisao patolog")      # on the case, meanwhile
        d.text.setPlainText("upisuje tehničar")
        d._ok()
    opened = script(monkeypatch, LW.ResultDialog, step)
    _card(w, oid)[1].buttons["result"].click()
    assert len(opened) == 1 and len(said.infos) == 1 and said.infos[0].startswith(CHANGED + "rezultat stigao ")
    o = db.lab.get(oid)
    assert (o["result"], o["done_by"]) == ("upisao patolog", "pat") and _card(w, oid)[0] == "done"


def test_rezultat_while_the_database_is_away(lab, boards, said, monkeypatch):
    db, u = lab
    oid = sent(db, u)
    w = boards(db, u["imu"])
    monkeypatch.setattr(db.lab, "result_arrived", _once_away(db.lab.result_arrived))

    def step(d):
        d.text.setPlainText("bez mutacije")
        d._ok()
    opened = script(monkeypatch, LW.ResultDialog, step, lambda d: d._ok())
    _card(w, oid)[1].buttons["result"].click()
    assert said.infos == [DB_AWAY] and len(opened) == 2
    assert (db.lab.get(oid)["status"], db.lab.get(oid)["result"]) == ("done", "bez mutacije")


def test_ispravi_rezultat_from_the_card(lab, boards, said, monkeypatch):
    db, u = lab
    oid = answered(db, u, result="detektovana mutacija")
    w = boards(db, u["imu"])

    def step(d):
        assert d.windowTitle() == "Ispravka rezultata spoljne laboratorije"
        assert d.text.toPlainText() == "detektovana mutacija"
        d.text.setPlainText("nije detektovana mutacija")
        d._ok()
    opened = script(monkeypatch, LW.ResultDialog, step)
    _card(w, oid)[1].buttons["correct"].click()
    assert len(opened) == 1 and db.lab.get(oid)["result"] == "nije detektovana mutacija"
    last = db.lab.history(oid)[-1]
    assert (last["action"], last["name"]) == ("rezultat ispravljen", "Mara Marković") and said.messages() == []
    key, card = _card(w, oid)
    assert key == "done" and "nije detektovana mutacija" in _labels(card)
    assert f"Ispravljeno: {dmy(today())} · Mara Marković" in _labels(card)


def test_ispravi_rezultat_when_a_colleague_corrected_it_meanwhile(lab, boards, said, monkeypatch):
    db, u = lab
    oid = answered(db, u, result="prvi tekst")
    w = boards(db, u["imu"])

    def step(d):
        db.lab.correct_result(oid, u["oba"], result="tekst koleginice")
        d.text.setPlainText("moj tekst")
        d._ok()
    opened = script(monkeypatch, LW.ResultDialog, step)
    _card(w, oid)[1].buttons["correct"].click()
    assert len(opened) == 1 and len(said.infos) == 1 and said.infos[0].startswith(CHANGED + "rezultat stigao ")
    assert db.lab.get(oid)["result"] == "tekst koleginice" and "tekst koleginice" in _labels(_card(w, oid)[1])


def test_exceptions_of_a_send_out_from_the_menu_of_its_card(lab, boards, said):
    db, u = lab
    out, never = sent(db, u, day=ago(2)), send(db, u["pat"], block="B1")
    w = boards(db, u["imu"])
    _menu_action(_card(w, out)[1], "Vrati u naručene").trigger()
    o = db.lab.get(out)
    assert (o["status"], o["sent_on"], o["taken_by"], o["dest"]) == ("ordered", None, None, "Institut X")
    key, card = _card(w, out)
    assert key == "ordered" and list(card.buttons) == ["sent", "more"]
    assert "Šalje se: kalup(i) · Odredište: Institut X" in _labels(card)   # „Poslato…” will offer it again
    said.input_reply = ("u kalupu više nema tkiva", True)
    _menu_action(_card(w, never)[1], "Nije moguće…").trigger()             # before it was ever sent
    o = db.lab.get(never)
    assert (o["status"], o["reason"]) == ("impossible", "u kalupu više nema tkiva")
    assert _card(w, never)[0] == "done" and said.warnings == [] and said.infos == []


@pytest.mark.parametrize("who, labs", [("imu", ["Imunolab"]), ("his", ["Histolab"]),
                                       ("oba", ["Imunolab", "Histolab"]), ("admin", ["Imunolab", "Histolab"])])
def test_spoljne_laboratorije_in_the_toolbar_of_the_board(lab, boards, said, monkeypatch, who, labs):
    db, u = lab
    w = boards(db, u[who], standalone=who != "admin")
    assert w.a_sendouts.text() == "Spoljne laboratorije…" and w.a_sendouts.isVisible()
    opened = script(monkeypatch, LW.SendoutListsDialog, lambda d: d.accept())
    w.a_sendouts.trigger()
    assert len(opened) == 1 and _items(opened[0].lab) == labs
    assert opened[0].lab.currentData() == {"Imunolab": "imuno", "Histolab": "histo"}[labs[0]]
    assert said.messages() == []


# ================================================================ the strip: ordering
def test_strip_shows_the_fields_of_a_send_out(lab, strips, said):
    db, u = lab
    db.lab.add_sendout_item("imuno", "dest", "Institut X", u["imu"])
    db.lab.add_sendout_item("histo", "dest", "Zavod Y", u["his"])
    db.lab.add_sendout_item("histo", "request", "ALK FISH", u["his"])
    p = strips(db, u["pat"], S.new_case(db, u["pat"]))
    assert p.sendout_row.isHidden()
    assert {"Imunolab · Spoljna laboratorija", "Histolab · Spoljna laboratorija"} <= set(_items(p.service))
    _choose(p, SEND)
    assert _shown(p.sendout_row) and _shown(p.block) and _shown(p.block_label)
    assert p.levels.isHidden() and p.reserve.isHidden() and p.grid_area.isHidden()
    assert (p.send_blocks.text(), p.send_slides.text()) == ("kalup(i)", "pločice")
    assert not p.send_blocks.isChecked() and not p.send_slides.isChecked()   # the doctor says what goes
    assert _items(p.request) == SEEDED and _items(p.dest) == ["Institut X"]
    assert p.request.currentText() == "" and p.dest.currentText() == ""
    assert p.request.lineEdit().maxLength() == 120 and p.dest.lineEdit().maxLength() == 120
    assert p.request.insertPolicy() == QComboBox.NoInsert and p.dest.insertPolicy() == QComboBox.NoInsert
    assert p.note.text() == ("Materijal šalje Imunolab i upisuje kada je poslat i kada je rezultat stigao. Rezultat "
                             "zatim vidite ovde i prenosite ga u nalaz.") and _shown(p.note)
    assert p.send_btn.text() == "Pošalji" and p.send_btn.isEnabled()
    _choose(p, HSEND)                                                       # the other laboratory: its own lists
    assert _items(p.request) == ["ALK FISH", *SEEDED] and _items(p.dest) == ["Zavod Y"]
    assert p.note.text().startswith("Materijal šalje Histolab ")
    _choose(p, ("histo", S.BLOCK_VIEW))
    assert p.sendout_row.isHidden() and _shown(p.block) and p.note.isHidden()
    assert said.messages() == []


def test_strip_checks_a_send_out_before_it_asks_how_to_send(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    _choose(p, SEND)
    p.send_btn.click()
    p.block.setText("A3")
    p.send_btn.click()
    p.send_blocks.setChecked(True)
    p.send_btn.click()
    assert said.warnings == ["Upišite broj kalupa.", "Označite šta se šalje: kalup(i), pločice ili oboje.",
                             "Upišite koja se analiza traži od spoljne laboratorije."]
    assert said.sends == [] and db.lab.for_case(case["case_id"]) == []
    assert (p.block.text(), p.send_blocks.isChecked()) == ("A3", True)      # what was entered stays
    p.request.setEditText("EGFR")
    p.send_slides.setChecked(True)
    p.dest.setEditText(" Institut  X ")
    p.send_btn.click()
    assert said.sends == [("imuno", "Slučaj 1234/26 · Spoljna laboratorija: EGFR · kalup A3 · "
                                    "šalje se: kalup(i) i pločice · odredište: Institut X")]
    [o] = db.lab.for_case(case["case_id"])
    assert (o["kind"], o["status"], o["lab"], o["block"], o["material"], o["request"], o["dest"]) == (
        "sendout", "ordered", "imuno", "A3", "both", "EGFR", "Institut X")
    assert p.win.statusBar().currentMessage() == "Narudžbenica je poslata u Imunolab."
    # the strip is ready for the next order
    assert p.service.currentData() is None and p.block.text() == "" and p.sendout_row.isHidden()
    assert not p.send_blocks.isChecked() and not p.send_slides.isChecked()
    assert p.request.currentText() == "" and p.dest.currentText() == ""
    assert len(said.warnings) == 3


@pytest.mark.parametrize("blocks, slides, material, words", [
    (True, False, "blocks", "kalup(i)"), (False, True, "slides", "pločice"),
    (True, True, "both", "kalup(i) i pločice")])
def test_strip_sends_what_is_ticked(lab, strips, said, blocks, slides, material, words):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    _choose(p, SEND)
    p.block.setText("B2")
    p.send_blocks.setChecked(blocks)
    p.send_slides.setChecked(slides)
    p.request.setEditText("KRAS")
    p.send_btn.click()
    [o] = db.lab.for_case(case["case_id"])
    assert (o["material"], o["request"], o["dest"]) == (material, "KRAS", None)      # the laboratory writes where
    assert said.sends == [("imuno", f"Slučaj 1234/26 · Spoljna laboratorija: KRAS · kalup B2 · šalje se: {words}")]
    assert _row_text(_row_of(p, o["id"])).startswith(
        f"Imunolab · Spoljna laboratorija: KRAS · kalup B2 · šalje se: {words}\nnaručeno ")
    assert said.warnings == []


def test_strip_takes_what_is_on_the_lists_or_what_the_doctor_types(lab, strips, said):
    db, u = lab
    db.lab.add_sendout_item("imuno", "dest", "Institut X", u["imu"])
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    _choose(p, SEND)
    p.block.setText("A1")
    p.send_blocks.setChecked(True)
    p.request.setCurrentIndex(p.request.findText("HER2 FISH"))
    p.dest.setCurrentIndex(0)
    p.send_btn.click()
    _choose(p, SEND)
    assert p.request.currentText() == "" and p.dest.currentText() == ""     # nothing is left from the last order
    p.block.setText("A2")
    p.send_slides.setChecked(True)
    p.request.setEditText("ROS1 FISH")
    p.dest.setEditText("KCS – Molekularna patologija")
    p.send_btn.click()
    by_block = {o["block"]: o for o in db.lab.for_case(case["case_id"])}
    assert (by_block["A1"]["request"], by_block["A1"]["dest"]) == ("HER2 FISH", "Institut X")
    assert (by_block["A2"]["request"], by_block["A2"]["dest"]) == ("ROS1 FISH", "KCS – Molekularna patologija")
    # what a doctor types stays on that order: the laboratory's lists are as they were
    assert [i["name"] for i in db.lab.sendout_items("imuno", "request")] == SEEDED
    assert [i["name"] for i in db.lab.sendout_items("imuno", "dest")] == ["Institut X"]
    assert said.warnings == []


def test_strip_reads_the_lists_again_and_keeps_what_is_typed(lab, strips, said):
    db, u = lab
    p = strips(db, u["pat"], S.new_case(db, u["pat"]))
    _choose(p, SEND)
    p.block.setText("A3")
    p.send_slides.setChecked(True)
    p.request.setEditText("ROS")
    p.dest.setEditText("Inst")
    db.lab.add_sendout_item("imuno", "dest", "Institut X", u["imu"])       # the laboratory fills its lists
    db.lab.add_sendout_item("imuno", "request", "ROS1 FISH", u["imu"])
    p.reload()                                                              # the 20-second tick
    assert _items(p.dest) == ["Institut X"] and _items(p.request) == [*SEEDED, "ROS1 FISH"]
    assert (p.request.currentText(), p.dest.currentText()) == ("ROS", "Inst")
    assert (p.block.text(), p.send_slides.isChecked()) == ("A3", True) and _shown(p.sendout_row)
    assert p.service.currentData()["kind"] == "sendout" and said.messages() == []


def test_resident_proposes_a_send_out_and_changes_it(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["rez"])
    p = strips(db, u["rez"], case)
    _choose(p, SEND)
    assert p.send_btn.text() == "Predloži patologu"
    p.block.setText("A3")
    p.send_blocks.setChecked(True)
    p.request.setEditText("EGFR")
    p.dest.setEditText("Institut X")
    p.send_btn.click()
    [o] = db.lab.for_case(case["case_id"])
    assert (o["status"], o["proposed_by"], o["material"], o["request"], o["dest"]) == (
        "proposed", "rez", "blocks", "EGFR", "Institut X")
    assert said.sends == []                                                 # nothing is sent to the laboratory yet
    assert p.win.statusBar().currentMessage() == "Predlog čeka potvrdu patologa (dr Petar Petrović)."
    row = _row_of(p, o["id"])
    assert _buttons(row) == ["Izmeni", "Povuci"]
    _click(row, "Izmeni")                                                   # the proposal is back in the form
    assert p.editing["id"] == o["id"] and not p.service.isEnabled() and p.service.currentData()["kind"] == "sendout"
    assert (p.block.text(), p.send_blocks.isChecked(), p.send_slides.isChecked()) == ("A3", True, False)
    assert (p.request.currentText(), p.dest.currentText()) == ("EGFR", "Institut X") and _shown(p.sendout_row)
    assert p.send_btn.text() == "Sačuvaj izmenu predloga"
    p.send_slides.setChecked(True)
    p.request.setEditText("KRAS")
    p.dest.setEditText("")
    p.send_btn.click()
    o = db.lab.get(o["id"])
    assert (o["status"], o["material"], o["request"], o["dest"]) == ("proposed", "both", "KRAS", None)
    assert p.win.statusBar().currentMessage() == "Predlog je izmenjen." and p.editing is None
    assert said.warnings == [] and not p.send_blocks.isChecked() and p.request.currentText() == ""


def test_pathologist_confirms_and_cancels_a_send_out_with_the_whole_order_in_the_question(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["rez"])
    oid = send(db, u["rez"], case, material="both", dest="Institut X")
    whole = ("Slučaj 1234/26 · Spoljna laboratorija: EGFR · kalup A3 · šalje se: kalup(i) i pločice · "
             "odredište: Institut X")
    p = strips(db, u["pat"], case)
    row = _row_of(p, oid)
    assert _buttons(row) == ["Potvrdi i pošalji", "Izmeni", "Odbij"]
    _click(row, "Potvrdi i pošalji")
    assert said.sends == [("imuno", whole)] and db.lab.get(oid)["status"] == "ordered"
    assert _buttons(_row_of(p, oid)) == ["Otkaži"]
    _click(_row_of(p, oid), "Otkaži")
    assert said.questions == [f"Otkazati narudžbenicu?\n\n{whole}"] and db.lab.get(oid)["status"] == "cancelled"


def test_order_in_a_line_for_the_questions():
    o = {"case_number": "1234/26", "service": "Spoljna laboratorija", "kind": "sendout", "block": "A3",
         "request": "EGFR", "material": "both", "dest": "Institut X"}
    assert LO.order_line(o) == ("Slučaj 1234/26 · Spoljna laboratorija: EGFR · kalup A3 · šalje se: kalup(i) i "
                                "pločice · odredište: Institut X")
    assert LO.order_line({**o, "dest": None, "material": "slides"}) == (
        "Slučaj 1234/26 · Spoljna laboratorija: EGFR · kalup A3 · šalje se: pločice")
    plain = {"case_number": "1234/26", "service": "Kalup(i) na uvid", "kind": "plain", "block": "A1", "dest": "X"}
    assert LO.order_line(plain) == "Slučaj 1234/26 · Kalup(i) na uvid · kalup A1"     # nothing of a send-out
    assert LO.order_summary("1/26", "Analiza", more="šalje se: pločice") == (
        "Slučaj 1/26 · Analiza · šalje se: pločice")
    assert LO.order_summary("1/26", "Analiza", "A1") == "Slučaj 1/26 · Analiza · kalup A1"


# ================================================================ the strip: the rows of the open case
def test_rows_of_a_send_out_in_the_strip(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = send(db, u["pat"], case, material="both")
    p = strips(db, u["pat"], case)
    row = _row_of(p, oid)
    assert _row_text(row).startswith(
        "Imunolab · Spoljna laboratorija: EGFR · kalup A3 · šalje se: kalup(i) i pločice\nnaručeno ")
    assert _buttons(row) == ["Otkaži"] and p.summary.text() == "Narudžbenice ovog slučaja: 1 naručeno"
    db.lab.send_out(oid, u["imu"], day=ago(2), dest="Institut X")
    p.reload()
    row = _row_of(p, oid)
    assert _row_text(row) == (
        "Imunolab · Spoljna laboratorija: EGFR · kalup A3 · šalje se: kalup(i) i pločice · "
        "odredište: Institut X\n"
        f"poslato {dmy(ago(2))} – Institut X (Mara Marković) · čeka se rezultat")
    assert _buttons(row) == ["Rezultat stigao…"]                            # no „Otkaži”: it left the hospital
    assert p.summary.text() == "Narudžbenice ovog slučaja: 1 poslato, čeka se rezultat"
    db.lab.result_arrived(oid, u["imu"], day=ago(1), result="EGFR: bez mutacije\nMetoda: PCR")
    p.reload()
    row = _row_of(p, oid)
    assert _row_text(row).split("\n")[1:] == [f"rezultat stigao {dmy(ago(1))} (Mara Marković)",
                                               "EGFR: bez mutacije Metoda: PCR"]
    assert row.findChildren(QLabel)[0].toolTip() == "Spoljna laboratorija: EGFR\n\nEGFR: bez mutacije\nMetoda: PCR"
    assert _buttons(row) == ["U nalaz…", "Ispravi…"]
    assert p.summary.text() == "Narudžbenice ovog slučaja: 1 završeno"
    assert said.messages() == []


def test_summary_counts_the_send_outs_that_wait_apart_from_what_the_laboratory_works_on(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    plain = S.order(db, u["pat"], ("imuno", S.BLOCK_VIEW), case, block="B1")
    db.lab.take(plain, u["imu"])
    sent(db, u, case)
    sent(db, u, case, block="C1", request="KRAS")
    send(db, u["pat"], case, block="D1")
    p = strips(db, u["pat"], case)
    assert p.summary.text() == "Narudžbenice ovog slučaja: 1 naručeno · 1 u radu · 2 poslato, čeka se rezultat"
    assert p.track_area.minimumHeight() >= 3 * 38                           # a send-out's row says more: it is taller


@pytest.mark.parametrize("who, waiting, back", [
    ("pat", ["Rezultat stigao…"], ["U nalaz…", "Ispravi…"]),                # the pathologist of the case
    ("admin", ["Rezultat stigao…"], ["U nalaz…", "Ispravi…"]),
    ("pat2", [], ["U nalaz…"]),                                             # a colleague who only looks
    ("rez", [], ["U nalaz…"]),
])
def test_who_writes_the_result_from_the_strip(lab, strips, said, who, waiting, back):
    db, u = lab
    case = S.new_case(db, u["pat"])
    out, done = sent(db, u, case), answered(db, u, case, block="B1")
    p = strips(db, u[who], case)
    assert _buttons(_row_of(p, out)) == waiting and _buttons(_row_of(p, done)) == back


def test_long_result_is_short_in_the_row_and_whole_in_its_tooltip(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    words = " ".join(["delecija"] * 40)                                     # 359 characters
    oid = answered(db, u, case, result=words)
    p = strips(db, u["pat"], case)
    label = _row_of(p, oid).findChildren(QLabel)[0]
    shown = _plain(label.text()).split("\n")[2]
    assert shown.endswith(" …") and len(shown) <= 162 and words.startswith(shown[:-2])
    assert label.toolTip().endswith("\n\n" + words)
    assert LO.short_text("a  b\n c") == "a b c" and LO.short_text("") == "" and LO.short_text(None) == ""
    assert LO.short_text("abcd efgh ijkl", most=10) == "abcd efgh …" and LO.short_text("abcd", most=4) == "abcd"


# ================================================================ the strip: the pathologist writes the result
def test_pathologist_writes_the_result_from_the_strip(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = sent(db, u, case, day=ago(3))
    p = strips(db, u["pat"], case)
    opened = script(monkeypatch, LW.ResultDialog, lambda d: (d.text.setPlainText("EGFR: bez mutacije"), d._ok()))
    _click(_row_of(p, oid), "Rezultat stigao…")
    assert len(opened) == 1 and opened[0].windowTitle() == "Rezultat spoljne laboratorije"
    assert opened[0].day.minimumDate() == qdate(ago(3))
    o = db.lab.get(oid)
    assert (o["status"], o["result"], o["result_on"], o["done_by"], o["done_name"]) == (
        "done", "EGFR: bez mutacije", today(), "pat", "dr Petar Petrović")
    assert p.win.statusBar().currentMessage() == "Rezultat je upisan. U nalaz ga prenosite dugmetom „U nalaz…”."
    assert _buttons(_row_of(p, oid)) == ["U nalaz…", "Ispravi…"] and said.messages() == []
    assert p.win.answers == {} and not p.win.dirty                          # the report is the next step, his own


def test_result_from_the_strip_given_up_or_refused(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = sent(db, u, case)
    p = strips(db, u["pat"], case)
    before, stamp = db.lab.get(oid), db.lab.stamp()
    script(monkeypatch, LW.ResultDialog, lambda d: d.reject())
    _click(_row_of(p, oid), "Rezultat stigao…")
    assert db.lab.get(oid) == before and db.lab.stamp() == stamp and said.messages() == []
    long = "x" * 1001
    opened = script(monkeypatch, LW.ResultDialog, lambda d: (d.text.setPlainText(long), d._ok()),
                    lambda d: d.reject())
    _click(_row_of(p, oid), "Rezultat stigao…")
    assert said.warnings == [TOO_LONG]
    assert len(opened) == 2 and opened[0] is opened[1] and opened[1].text.toPlainText() == long   # came back as typed
    assert db.lab.get(oid) == before and _buttons(_row_of(p, oid)) == ["Rezultat stigao…"]


def test_result_from_the_strip_when_the_laboratory_was_faster(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid, back = sent(db, u, case), sent(db, u, case, block="B1")
    p = strips(db, u["pat"], case)

    def step(d):
        db.lab.result_arrived(oid, u["imu"], result="upisala laboratorija")
        d.text.setPlainText("upisuje patolog")
        d._ok()
    opened = script(monkeypatch, LW.ResultDialog, step)
    _click(_row_of(p, oid), "Rezultat stigao…")
    assert len(opened) == 1 and len(said.warnings) == 1 and said.warnings[0].startswith(CHANGED + "rezultat stigao ")
    assert db.lab.get(oid)["result"] == "upisala laboratorija"
    assert _buttons(_row_of(p, oid)) == ["U nalaz…", "Ispravi…"]            # the row shows what the lab wrote
    # a row that is out of date: the laboratory took the other send-out back meanwhile
    row = _row_of(p, back)
    db.lab.give_back(back, u["imu"])
    _click(row, "Rezultat stigao…")
    assert len(opened) == 1 and said.warnings[1] == CHANGED + L.state_text(db.lab.get(back)) + "."
    assert _buttons(_row_of(p, back)) == ["Otkaži"]


def test_result_from_the_strip_while_the_database_is_away(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = sent(db, u, case)
    p = strips(db, u["pat"], case)
    monkeypatch.setattr(db.lab, "result_arrived", _once_away(db.lab.result_arrived))

    def step(d):
        d.text.setPlainText("bez mutacije")
        d._ok()
    opened = script(monkeypatch, LW.ResultDialog, step, lambda d: d._ok())
    _click(_row_of(p, oid), "Rezultat stigao…")
    assert said.warnings == [DB_AWAY] and len(opened) == 2
    assert (db.lab.get(oid)["status"], db.lab.get(oid)["result"]) == ("done", "bez mutacije")


def test_pathologist_corrects_the_result_from_the_strip(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = answered(db, u, case, result="detektovana mutacija")
    p = strips(db, u["pat"], case)

    def step(d):
        assert d.windowTitle() == "Ispravka rezultata spoljne laboratorije"
        assert d.text.toPlainText() == "detektovana mutacija"
        d.text.setPlainText("nije detektovana mutacija")
        d._ok()
    script(monkeypatch, LW.ResultDialog, step)
    _click(_row_of(p, oid), "Ispravi…")
    assert db.lab.get(oid)["result"] == "nije detektovana mutacija"
    assert db.lab.history(oid)[-1]["name"] == "dr Petar Petrović"
    assert p.win.statusBar().currentMessage() == "Rezultat je ispravljen." and said.messages() == []
    assert _row_text(_row_of(p, oid)).endswith("\nnije detektovana mutacija")
    # „Sačuvaj” without a change is no correction
    p.win.statusBar().clearMessage()
    stamp = db.lab.stamp()
    script(monkeypatch, LW.ResultDialog, lambda d: d._ok())
    _click(_row_of(p, oid), "Ispravi…")
    assert db.lab.stamp() == stamp and p.win.statusBar().currentMessage() == "" and said.messages() == []


def test_correction_of_a_result_that_is_already_in_the_report(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = answered(db, u, case, result="detektovana mutacija")
    p = strips(db, u["pat"], case)
    w = p.win

    def fix(text):
        def step(d):
            d.text.setPlainText(text)
            d._ok()
        return step
    old = L.sendout_report_line(db.lab.get(oid))
    w.answers[CS.SENDOUT_KEY] = "Molekularne analize:\n" + old              # „U nalaz…” was pressed earlier
    script(monkeypatch, LW.ResultDialog, fix("nije detektovana mutacija"))
    _click(_row_of(p, oid), "Ispravi…")
    assert said.infos == [LO.CORRECTED_DRAFT] and "„Spoljne laboratorije u nalazu…”" in LO.CORRECTED_DRAFT
    assert w.answers[CS.SENDOUT_KEY] == "Molekularne analize:\n" + old      # a report never changes by itself
    assert _marks(_row_of(p, oid)) == [LO.STALE]                            # … and the row keeps saying so
    # signed: the result went under the report as an addendum
    w.answers, w.status, w.addenda = {}, "final", [L.sendout_report_line(db.lab.get(oid))]
    script(monkeypatch, LW.ResultDialog, fix("treći tekst"))
    _click(_row_of(p, oid), "Ispravi…")
    assert said.infos[1:] == [LO.CORRECTED_SIGNED] and "kao dodatak" in LO.CORRECTED_SIGNED
    # the report has nothing of this result: nothing to say
    w.addenda = []
    script(monkeypatch, LW.ResultDialog, fix("četvrti tekst"))
    _click(_row_of(p, oid), "Ispravi…")
    assert len(said.infos) == 2 and db.lab.get(oid)["result"] == "četvrti tekst" and said.warnings == []
    # … and a correction that was given up says nothing either
    w.addenda = [L.sendout_report_line(db.lab.get(oid))]
    script(monkeypatch, LW.ResultDialog, lambda d: d.reject())
    _click(_row_of(p, oid), "Ispravi…")
    assert len(said.infos) == 2


def test_row_says_that_a_result_was_corrected(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = answered(db, u, case, result="detektovana mutacija")
    p = strips(db, u["pat"], case)
    assert "ispravljeno" not in _row_text(_row_of(p, oid)) and _marks(_row_of(p, oid)) == []
    db.lab.correct_result(oid, u["imu"], result="nije detektovana mutacija")       # on the laboratory's board
    p.reload()
    row = _row_of(p, oid)
    assert _row_text(row).split("\n")[1:] == [
        f"rezultat stigao {dmy(today())} (Mara Marković) · ispravljeno {dmy(today())} (Mara Marković)",
        "nije detektovana mutacija"]
    assert _marks(row) == []                                                # the report has nothing of this result
    assert _buttons(row) == ["U nalaz…", "Ispravi…"] and said.messages() == []


def test_strip_marks_a_report_that_holds_the_earlier_text(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = answered(db, u, case, result="detektovana mutacija")
    other = answered(db, u, case, block="B1", request="KRAS", result="divlji tip")
    p = strips(db, u["pat"], case)
    w = p.win
    old, kras = (L.sendout_report_line(db.lab.get(i)) for i in (oid, other))
    script(monkeypatch, LO.ReportSectionDialog, lambda d: d.ok.click(), lambda d: d.ok.click())
    _click(_row_of(p, oid), "U nalaz…")
    _click(_row_of(p, other), "U nalaz…")
    assert w.answers[CS.SENDOUT_KEY] == f"{old}\n{kras}" and _marks(_row_of(p, oid)) == []
    db.lab.correct_result(oid, u["imu"], result="nije detektovana mutacija")       # the laboratory, on its board
    p.reload()
    row = _row_of(p, oid)
    assert _marks(row) == ["u nalazu je raniji tekst"] and _marks(_row_of(p, other)) == []
    assert _mark(row).toolTip() == LO.STALE_DRAFT and "zamenjen ispravljenim" in LO.STALE_DRAFT
    assert w.answers[CS.SENDOUT_KEY] == f"{old}\n{kras}"                    # a report never changes by itself
    assert said.messages() == []
    # „U nalaz…”: the corrected line stands where the earlier one stood
    new = L.sendout_report_line(db.lab.get(oid))
    w.dirty = False
    opened = script(monkeypatch, LO.ReportSectionDialog, lambda d: d.ok.click())
    _click(row, "U nalaz…")
    assert opened[0].edit.toPlainText() == f"{new}\n{kras}"
    assert _labels(opened[0])[0].startswith("Raniji tekst ovog rezultata je zamenjen ispravljenim. Tekst ide u ")
    assert w.answers[CS.SENDOUT_KEY] == f"{new}\n{kras}" and w.dirty
    assert _marks(_row_of(p, oid)) == [] and said.messages() == []


def test_mark_stays_while_the_earlier_line_is_in_the_section(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = answered(db, u, case, result="detektovana mutacija")
    p = strips(db, u["pat"], case)
    w = p.win
    old = L.sendout_report_line(db.lab.get(oid))
    db.lab.correct_result(oid, u["imu"], result="nije detektovana mutacija")
    new = L.sendout_report_line(db.lab.get(oid))
    w.answers[CS.SENDOUT_KEY] = old
    p.reload(force=True)
    assert _marks(_row_of(p, oid)) == [LO.STALE]
    opened = script(monkeypatch, LO.ReportSectionDialog, lambda d: d.reject())
    _click(_row_of(p, oid), "U nalaz…")                                     # looked at, and given up
    assert opened[0].edit.toPlainText() == new
    assert w.answers[CS.SENDOUT_KEY] == old and not w.dirty and _marks(_row_of(p, oid)) == [LO.STALE]
    for text, marks in ((f"{new}\n{old}", [LO.STALE]),                      # the old line beside the new: it has to go
                        ("EGFR: nije detektovana mutacija (ispravljeno)", []),   # rewritten by hand: nothing earlier
                        (old + " – ponoviti", []),                          # only begins like the earlier line
                        (new, [])):
        w.answers[CS.SENDOUT_KEY] = text
        p.reload(force=True)
        assert _marks(_row_of(p, oid)) == marks, text
    # a colleague who only looks at the case sees the mark too
    w.answers[CS.SENDOUT_KEY] = old
    p2 = strips(db, u["pat2"], case)
    p2.win.answers[CS.SENDOUT_KEY] = old
    p2.reload(force=True)
    assert _marks(_row_of(p2, oid)) == [LO.STALE] and _buttons(_row_of(p2, oid)) == ["U nalaz…"]


def test_strip_marks_a_signed_report_until_the_corrected_result_is_under_it(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = answered(db, u, case, result="detektovana mutacija")
    p = strips(db, u["pat"], case)
    w = p.win
    old = L.sendout_report_line(db.lab.get(oid))
    w.answers[CS.SENDOUT_KEY] = old                                         # signed with the result as it read then
    w.status = "final"
    p.reload(force=True)
    assert _marks(_row_of(p, oid)) == []
    db.lab.correct_result(oid, u["imu"], result="nije detektovana mutacija")
    p.reload()
    row = _row_of(p, oid)
    assert _mark(row).text() == LO.STALE and _mark(row).toolTip() == LO.STALE_SIGNED
    new = L.sendout_report_line(db.lab.get(oid))
    _click(row, "U nalaz…")
    assert w.addenda == [f"Ispravka rezultata spoljne laboratorije:\n{new}"] and said.questions == []
    assert w.answers[CS.SENDOUT_KEY] == old and not w.dirty                 # the signed text is as it was
    assert _marks(_row_of(p, oid)) == []                                    # the corrected result is under it
    said.question_reply = QMessageBox.No
    _click(_row_of(p, oid), "U nalaz…")
    assert said.questions == [ASK_AGAIN] and len(w.addenda) == 1
    # corrected again: the addendum is an earlier text now, and the next one corrects it
    db.lab.correct_result(oid, u["pat"], result="nije detektovana mutacija (ex 18–21)")
    p.reload()
    assert _marks(_row_of(p, oid)) == [LO.STALE]
    _click(_row_of(p, oid), "U nalaz…")
    newest = L.sendout_report_line(db.lab.get(oid))
    assert w.addenda[1:] == [f"{LO.CORRECTION}\n{newest}"] and _marks(_row_of(p, oid)) == []
    assert len(said.questions) == 1


def test_resident_sees_the_mark_on_a_signed_report_and_leaves_it_to_the_pathologist(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["rez"])
    oid = answered(db, u, case, result="detektovana mutacija")
    p = strips(db, u["rez"], case)
    p.win.answers[CS.SENDOUT_KEY] = L.sendout_report_line(db.lab.get(oid))
    p.win.status = "final"
    db.lab.correct_result(oid, u["imu"], result="nije detektovana mutacija")
    p.reload()
    assert _marks(_row_of(p, oid)) == [LO.STALE]
    _click(_row_of(p, oid), "U nalaz…")
    assert said.warnings == ["Izveštaj je potpisan. Rezultat u nalaz dodaje patolog, kao dodatak."]
    assert p.win.addenda == [] and _marks(_row_of(p, oid)) == [LO.STALE]


# ================================================================ the strip: „U nalaz…”
def test_u_nalaz_puts_the_result_into_the_section_of_an_unsigned_report(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = answered(db, u, case, result="EGFR: bez mutacije")
    p = strips(db, u["pat"], case)
    w = p.win
    line = L.sendout_report_line(db.lab.get(oid))
    assert line == f"EGFR – Institut X (kalup A3), rezultat od {dmy(today())}: EGFR: bez mutacije"
    assert p.section_btn.isHidden()
    opened = script(monkeypatch, LO.ReportSectionDialog, lambda d: d.ok.click())
    _click(_row_of(p, oid), "U nalaz…")
    assert len(opened) == 1 and opened[0].edit.toPlainText() == line        # he sees it before it goes in
    assert _labels(opened[0])[0].startswith("Rezultat je dodat na kraj teksta. Tekst ide u nalaz kao odeljak ")
    assert w.answers == {CS.SENDOUT_KEY: line} and w.dirty
    assert w.statusBar().currentMessage() == IN_REPORT
    assert _shown(p.section_btn) and "REZULTATI SPOLJNIH LABORATORIJA\n" + line in w.report_text()
    assert w.addenda == []
    # pressed again: the result is in the section once
    w.dirty = False
    opened = script(monkeypatch, LO.ReportSectionDialog, lambda d: d.ok.click())
    _click(_row_of(p, oid), "U nalaz…")
    assert opened[0].edit.toPlainText() == line
    assert _labels(opened[0])[0].startswith("Ovaj rezultat je već u odeljku, pa nije dodat ponovo. ")
    assert w.answers == {CS.SENDOUT_KEY: line} and not w.dirty and said.messages() == []


def test_u_nalaz_adds_the_next_result_after_what_the_pathologist_wrote(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    first = answered(db, u, case, result="EGFR: bez mutacije")
    second = answered(db, u, case, block="B1", request="KRAS", material="slides", result="divlji tip\nmetoda: PCR")
    p = strips(db, u["pat"], case)
    w = p.win
    line1, line2 = (L.sendout_report_line(db.lab.get(i)) for i in (first, second))
    assert line2 == (f"KRAS – Institut X (pločice kalupa B1), rezultat od {dmy(today())}:\n"
                     "    divlji tip\n    metoda: PCR")

    def edited(d):                                                          # the text is his to change
        d.edit.setPlainText("  Molekularne analize:  \n" + d.edit.toPlainText() + "\n\n\n")
        d.ok.click()
    script(monkeypatch, LO.ReportSectionDialog, edited)
    _click(_row_of(p, first), "U nalaz…")
    assert w.answers[CS.SENDOUT_KEY] == "  Molekularne analize:\n" + line1  # kept tidy
    opened = script(monkeypatch, LO.ReportSectionDialog, lambda d: d.ok.click())
    _click(_row_of(p, second), "U nalaz…")
    assert opened[0].edit.toPlainText() == f"  Molekularne analize:\n{line1}\n{line2}"
    assert w.answers[CS.SENDOUT_KEY] == f"  Molekularne analize:\n{line1}\n{line2}"
    assert w.report_text().endswith(f"REZULTATI SPOLJNIH LABORATORIJA\n  Molekularne analize:\n{line1}\n{line2}")


def test_u_nalaz_given_up_leaves_the_report_as_it_was(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = answered(db, u, case)
    p = strips(db, u["pat"], case)
    w = p.win
    opened = script(monkeypatch, LO.ReportSectionDialog, lambda d: (d.edit.setPlainText("nešto drugo"), d.reject()))
    _click(_row_of(p, oid), "U nalaz…")
    assert len(opened) == 1 and w.answers == {} and not w.dirty and p.section_btn.isHidden()
    assert w.statusBar().currentMessage() == "" and said.messages() == []


def test_section_is_changed_and_removed_through_its_button(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    w = p.win
    w.answers[CS.SENDOUT_KEY] = "EGFR – Institut X (kalup A3), rezultat od 25.11.2026.: bez mutacije"
    p.reload(force=True)                                                    # as when the case is opened
    assert _shown(p.section_btn) and p.section_btn.text() == "Spoljne laboratorije u nalazu…"

    def change(d):
        assert d.edit.toPlainText() == w.answers[CS.SENDOUT_KEY]
        assert _labels(d)[0].startswith("Tekst ide u nalaz kao odeljak „Rezultati spoljnih laboratorija”")
        d.edit.setPlainText("EGFR: bez mutacije (Institut X)")
        d.ok.click()
    script(monkeypatch, LO.ReportSectionDialog, change)
    p.section_btn.click()
    assert w.answers[CS.SENDOUT_KEY] == "EGFR: bez mutacije (Institut X)" and w.dirty
    assert w.statusBar().currentMessage() == IN_REPORT
    w.dirty = False
    script(monkeypatch, LO.ReportSectionDialog, lambda d: (d.edit.setPlainText(" \n"), d.ok.click()))
    p.section_btn.click()                                                   # saved empty: the section goes
    assert CS.SENDOUT_KEY not in w.answers and w.dirty and p.section_btn.isHidden()
    assert w.statusBar().currentMessage() == OUT_OF_REPORT and "REZULTATI SPOLJNIH" not in w.report_text()
    assert said.messages() == []


def test_u_nalaz_on_a_case_that_cannot_be_changed_now(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = answered(db, u, case)
    p = strips(db, u["pat"], case)
    w = p.win
    w.read_only = True                                                      # a colleague holds the case
    _click(_row_of(p, oid), "U nalaz…")
    assert said.warnings == [LO.READ_ONLY] and said.unexpected == [] and w.answers == {} and not w.dirty
    w.read_only, w.status = False, "final"                                  # signed: its section is closed
    w.answers[CS.SENDOUT_KEY] = "tekst"
    p.edit_section()
    assert said.warnings[1:] == [LO.SIGNED] and "„Izmeni izveštaj”" in LO.SIGNED
    assert w.answers == {CS.SENDOUT_KEY: "tekst"} and not w.dirty and said.unexpected == []


def test_u_nalaz_on_a_signed_report_offers_an_addendum(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = answered(db, u, case, result="EGFR: bez mutacije")
    p = strips(db, u["pat"], case)
    w = p.win
    w.status = "final"
    line = L.sendout_report_line(db.lab.get(oid))
    _click(_row_of(p, oid), "U nalaz…")
    assert w.addenda == [line] and w.answers == {} and not w.dirty         # the signed text is not touched
    assert said.messages() == []
    said.question_reply = QMessageBox.No                                    # pressed again by mistake
    _click(_row_of(p, oid), "U nalaz…")
    assert said.questions == [ASK_AGAIN] and w.addenda == [line]
    said.question_reply = QMessageBox.Yes
    _click(_row_of(p, oid), "U nalaz…")
    assert said.questions == [ASK_AGAIN] * 2 and w.addenda == [line, line]


def test_u_nalaz_on_a_signed_report_is_the_pathologists(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["rez"])                                         # prepared by the resident
    oid = answered(db, u, case)
    p = strips(db, u["rez"], case)
    p.win.status = "final"
    _click(_row_of(p, oid), "U nalaz…")
    assert said.warnings == ["Izveštaj je potpisan. Rezultat u nalaz dodaje patolog, kao dodatak."]
    assert p.win.addenda == [] and p.win.answers == {}


def test_resident_puts_the_result_into_the_report_he_prepares(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["rez"])
    oid = answered(db, u, case)
    p = strips(db, u["rez"], case)
    assert _buttons(_row_of(p, oid)) == ["U nalaz…"]                        # the result itself is not his to write
    script(monkeypatch, LO.ReportSectionDialog, lambda d: d.ok.click())
    _click(_row_of(p, oid), "U nalaz…")
    assert p.win.answers == {CS.SENDOUT_KEY: L.sendout_report_line(db.lab.get(oid))} and said.messages() == []


def test_dialog_of_the_section(said, made):
    d = LO.ReportSectionDialog("prvi\n   \n\n\ndrugi  \n")
    added, known = LO.ReportSectionDialog("x", added=True), LO.ReportSectionDialog("x", known=True)
    made.extend([d, added, known])
    assert d.windowTitle() == "Rezultati spoljnih laboratorija u nalazu" and d.ok.text() == "Sačuvaj u nalaz"
    assert d.edit.toPlainText() == "prvi\n   \n\n\ndrugi  \n" and d.text() == "prvi\n\ndrugi"
    hint = _labels(d)[0]
    assert hint.startswith("Tekst ide u nalaz kao odeljak „Rezultati spoljnih laboratorija”, "
                           "posle odeljaka protokola.")
    assert hint.endswith("prazan tekst uklanja odeljak iz nalaza.")
    assert _labels(added)[0] == "Rezultat je dodat na kraj teksta. " + hint
    assert _labels(known)[0] == "Ovaj rezultat je već u odeljku, pa nije dodat ponovo. " + hint
    swapped = LO.ReportSectionDialog("x", replaced=True, added=True, known=True)       # the correction comes first
    made.append(swapped)
    assert _labels(swapped)[0] == "Raniji tekst ovog rezultata je zamenjen ispravljenim. " + hint
    d.edit.setPlainText("  \n ")
    assert d.text() == ""
    d.ok.click()
    assert d.result() == 1


# ================================================================ the overview and the register
def test_overview_shows_a_send_out_and_its_result(lab, tmp_path, said, made):
    db, u = lab
    case = S.new_case(db, u["pat"])
    out = sent(db, u, case, day=ago(2))
    done = answered(db, u, case, block="B1", request="KRAS", result="divlji tip\nmetoda: PCR")
    w = S.fake_window(db, u["pat"], tmp_path, case)
    d = LO.LabOverviewDialog(w)
    made.extend([w, d])
    assert [o["id"] for o in d._rows] == [out]                              # waiting for the answer is still open
    d.open_only.setChecked(False)
    rows = {o["id"]: i for i, o in enumerate(d._rows)}
    assert set(rows) == {out, done}
    assert d.table.item(rows[out], 3).text() == "Spoljna laboratorija: EGFR"
    assert d.table.item(rows[out], 5).text() == (
        f"poslato {dmy(ago(2))} – Institut X (Mara Marković) · čeka se rezultat")
    assert d.table.item(rows[out], 5).toolTip() == ""
    assert d.table.item(rows[done], 3).text() == "Spoljna laboratorija: KRAS"
    assert d.table.item(rows[done], 5).text() == f"rezultat stigao {dmy(today())} (Mara Marković)"
    assert d.table.item(rows[done], 5).toolTip() == "divlji tip\nmetoda: PCR"     # the result itself
    d.table.selectRow(rows[out])
    assert d.b_open.isEnabled() and not d.b_cancel.isEnabled()              # it left: nothing to cancel


def test_overview_says_that_a_result_was_corrected(lab, tmp_path, said, made):
    db, u = lab
    case = S.new_case(db, u["pat"])
    done = answered(db, u, case, result="staro")
    db.lab.correct_result(done, u["oba"], result="novo")
    w = S.fake_window(db, u["pat"], tmp_path, case)
    d = LO.LabOverviewDialog(w)
    made.extend([w, d])
    d.open_only.setChecked(False)
    [row] = [i for i, o in enumerate(d._rows) if o["id"] == done]
    assert d.table.item(row, 5).text() == (f"rezultat stigao {dmy(today())} (Mara Marković) · "
                                           f"ispravljeno {dmy(today())} (Olga Obe)")
    assert d.table.item(row, 5).toolTip() == "novo"


def test_register_dialog_shows_the_columns_of_a_send_out(lab, said, made):
    db, u = lab
    oid = sent(db, u, S.new_case(db, u["pat"]), day=ago(2))
    db.lab.result_arrived(oid, u["imu"], day=ago(1), result="bez mutacije")
    d = LO.LabRegistryDialog(db)
    made.append(d)
    head = [d.table.horizontalHeaderItem(i).text() for i in range(d.table.columnCount())]
    at = head.index("Odredište")
    assert head[at:at + 6] == list(L.SENDOUT_COLUMNS) and d.table.rowCount() == 1
    assert [d.table.item(0, at + i).text() for i in range(6)] == [
        "Institut X", "kalup(i)", "EGFR", dmy(ago(2)), dmy(ago(1)), "bez mutacije"]
    assert any("slanju u spoljnu laboratoriju" in t for t in _labels(d))


# ================================================================ the reporting window
def test_window_says_when_the_report_can_be_changed(lab, windows, said):
    db, u = lab
    said.warning_reply = QMessageBox.Yes                                    # „Finalizovati ipak?”
    w = windows(db, u["pat"])
    w.f_case.setText("410/26")
    assert w.report_editable()                                              # a new case
    w.dirty = False
    w.set_case_section(CS.SENDOUT_KEY, "EGFR: bez mutacije")
    assert w.answers[CS.SENDOUT_KEY] == "EGFR: bez mutacije" and w.dirty
    assert "\n\nREZULTATI SPOLJNIH LABORATORIJA\nEGFR: bez mutacije\n" in w.preview.toPlainText()
    w.set_case_section(CS.SENDOUT_KEY, "")
    assert CS.SENDOUT_KEY not in w.answers and "REZULTATI SPOLJNIH" not in w.preview.toPlainText()
    w.set_case_section(CS.SENDOUT_KEY, "tekst")
    w.lock_holder = {"username": "pat2", "display": "dr Jelena Jovanović", "host": "PC2", "since": None}
    assert not w.report_editable()                                          # a colleague holds the case
    w.set_case_section(CS.SENDOUT_KEY, "drugi tekst")
    assert w.answers[CS.SENDOUT_KEY] == "tekst"
    w.lock_holder = None
    w.finalize()
    assert db.get(w.case_id)["status"] == "final" and not w.report_editable()
    w.set_case_section(CS.SENDOUT_KEY, "posle potpisa")                     # a signed report is never changed so
    assert w.answers[CS.SENDOUT_KEY] == "tekst" and not w.dirty
    assert "posle potpisa" not in w.preview.toPlainText()


def test_resident_may_change_the_section_of_a_draft(lab, windows, said):
    db, u = lab
    w = windows(db, u["rez"])
    w.f_case.setText("414/26")
    assert w.report_editable()
    w.set_case_section(CS.SENDOUT_KEY, "tekst")
    assert w.answers[CS.SENDOUT_KEY] == "tekst"


def test_saved_section_comes_back_with_the_case(lab, windows, said):
    db, u = lab
    w = windows(db, u["pat"])
    w.f_case.setText("413/26")
    _pick_protocol(w, "stomach")
    w.set_case_section(CS.SENDOUT_KEY, "KRAS: divlji tip")
    assert w.save("draft") and not w.dirty
    cid = w.case_id
    row = db.get(cid)
    assert row["answers"][CS.SENDOUT_KEY] == "KRAS: divlji tip"
    assert "\n\nREZULTATI SPOLJNIH LABORATORIJA\nKRAS: divlji tip\n" in row["report_text"]
    assert _shown(w.lab_panel.section_btn)
    w.new_case(ask=False)
    assert w.lab_panel.section_btn.isHidden() and CS.SENDOUT_KEY not in w.answers
    assert "REZULTATI SPOLJNIH" not in w.report_text()
    w.open_case(cid)
    assert w.answers[CS.SENDOUT_KEY] == "KRAS: divlji tip" and _shown(w.lab_panel.section_btn) and not w.dirty
    assert "REZULTATI SPOLJNIH LABORATORIJA\nKRAS: divlji tip" in w.report_text()
    assert said.messages() == []


def test_change_of_protocol_keeps_the_section_of_the_case(lab, windows, said):
    db, u = lab
    w = windows(db, u["pat"])
    w.f_case.setText("411/26")
    _pick_protocol(w, "breast_invasive_res")
    w.dirty = False
    w.set_case_section(CS.SENDOUT_KEY, "KRAS: divlji tip")
    _pick_protocol(w, "stomach")
    assert w.protocol.id == "stomach" and said.questions == []              # no answer of the form is lost
    assert w.answers.get(CS.SENDOUT_KEY) == "KRAS: divlji tip" and w.dirty   # … and the section is still to be saved
    assert "REZULTATI SPOLJNIH LABORATORIJA\nKRAS: divlji tip" in w.report_text()
    w.answers["bilo_koji_odgovor"] = "da"                                   # with answers in the form he is asked
    w.dirty = False
    _pick_protocol(w, "breast_invasive_res")
    assert said.questions == ["Promena protokola briše unete odgovore. Nastaviti?"]
    assert w.answers.get(CS.SENDOUT_KEY) == "KRAS: divlji tip" and "bilo_koji_odgovor" not in w.answers and w.dirty
    # a case without the section and without answers: a change of protocol is no change, as before
    w.set_case_section(CS.SENDOUT_KEY, "")
    w.dirty = False
    _pick_protocol(w, "stomach")
    assert not w.dirty and CS.SENDOUT_KEY not in w.answers
    # … and a section that is saved already does not make the case changed by itself
    w.set_case_section(CS.SENDOUT_KEY, "KRAS: divlji tip")
    assert w.save("draft") and not w.dirty
    _pick_protocol(w, "breast_invasive_res")
    assert not w.dirty and w.answers.get(CS.SENDOUT_KEY) == "KRAS: divlji tip"


def test_addendum_starts_with_the_text_it_is_given(lab, windows, said, monkeypatch):
    db, u = lab
    said.warning_reply = QMessageBox.Yes
    w = windows(db, u["pat"])
    w.f_case.setText("412/26")
    w.finalize()
    cid = w.case_id
    assert db.get(cid)["status"] == "final"
    signed = db.get(cid)["report_text"]
    line = "EGFR – Institut X (kalup A3), rezultat od 25.11.2026.: bez mutacije"
    opened = script(monkeypatch, AddendumDialog, lambda d: d._ok())
    w.add_addendum(text=line)
    assert len(opened) == 1 and opened[0].edit.toPlainText() == line and opened[0].protocol_id is None
    [a] = db.addenda(cid)
    assert (a["n"], a["kind"], a["text"], a["signed_by"]) == (1, "addendum", line, "pat")
    assert db.get(cid)["report_text"] == signed                             # the signed report itself is as it was
    whole = w.report_text()
    assert whole.startswith(signed.rstrip()) and "DODATAK 1 (" in whole and line in whole
    opened = script(monkeypatch, AddendumDialog, lambda d: d.reject())
    w.a_addendum.trigger()                                                  # the button „Dodatak”: empty, as before
    assert len(opened) == 1 and opened[0].edit.toPlainText() == "" and len(db.addenda(cid)) == 1
    opened = script(monkeypatch, AddendumDialog, lambda d: (d.edit.setPlainText("izmenjeno pre potpisa"), d._ok()))
    w.add_addendum(text=line)                                               # the text is his to change before he signs
    assert [a["text"] for a in db.addenda(cid)] == [line, "izmenjeno pre potpisa"]
    assert said.unexpected == []


def test_addendum_with_a_text_is_refused_as_any_other(lab, windows, said, monkeypatch):
    db, u = lab
    w = windows(db, u["pat"])
    w.f_case.setText("415/26")
    assert w.save("draft")
    opened = script(monkeypatch, AddendumDialog, lambda d: d._ok())
    w.add_addendum(text="tekst")                                            # not signed: no addendum
    assert opened == [] and db.addenda(w.case_id) == []


def test_send_out_from_the_order_to_the_signed_report_and_its_addendum(lab, windows, boards, said, monkeypatch):
    db, u = lab
    said.warning_reply = QMessageBox.Yes                                    # „Finalizovati ipak?”
    db.lab.add_sendout_item("imuno", "dest", "Institut X", u["imu"])
    w = windows(db, u["pat"])
    w.new_case(ask=False)
    w.f_case.setText("300/26")
    w.f_pid.setText("0007")
    _pick_protocol(w, "breast_invasive_res")
    p = w.lab_panel
    _choose(p, SEND)
    p.block.setText("A3")
    p.send_slides.setChecked(True)
    p.request.setCurrentIndex(p.request.findText("EGFR"))
    p.send_btn.click()                                                      # saves the new case first
    cid = w.case_id
    [o] = db.lab.for_case(cid)
    oid = o["id"]
    assert (o["status"], o["material"], o["request"], o["dest"], o["case_number"], o["pathologist_user"]) == (
        "ordered", "slides", "EGFR", None, "300/26", "pat")
    assert said.sends == [("imuno", "Slučaj 300/26 · Spoljna laboratorija: EGFR · kalup A3 · šalje se: pločice")]
    # the Imunolab sends the slides …
    board = boards(db, u["imu"])
    script(monkeypatch, LW.SentDialog, lambda d: (d.dest.setCurrentIndex(0), d._ok()))
    _card(board, oid)[1].buttons["sent"].click()
    assert (db.lab.get(oid)["status"], db.lab.get(oid)["dest"]) == ("working", "Institut X")
    # … and the pathologist, who got the answer, writes it down on the case
    p.reload()
    assert _buttons(_row_of(p, oid)) == ["Rezultat stigao…"]
    script(monkeypatch, LW.ResultDialog, lambda d: (d.text.setPlainText("EGFR: bez mutacije"), d._ok()))
    _click(_row_of(p, oid), "Rezultat stigao…")
    board.reload()
    key, card = _card(board, oid)
    assert key == "done" and f"Rezultat stigao: {dmy(today())} · upisao: dr Petar Petrović" in _labels(card)
    # „U nalaz…”: the section of the report that is not signed yet
    line = f"EGFR – Institut X (pločice kalupa A3), rezultat od {dmy(today())}: EGFR: bez mutacije"
    opened = script(monkeypatch, LO.ReportSectionDialog, lambda d: d.ok.click())
    _click(_row_of(p, oid), "U nalaz…")
    assert opened[0].edit.toPlainText() == line and w.answers[CS.SENDOUT_KEY] == line and w.dirty
    assert "\n\nREZULTATI SPOLJNIH LABORATORIJA\n" + line + "\n" in w.preview.toPlainText()
    assert w.statusBar().currentMessage() == IN_REPORT
    w.finalize()
    row = db.get(cid)
    assert row["status"] == "final" and row["answers"][CS.SENDOUT_KEY] == line
    signed = row["report_text"]
    assert signed.index("REZULTATI SPOLJNIH LABORATORIJA\n" + line) < signed.index("Elektronski potpisao: dr Petar")
    # a second answer comes after the report was signed: it goes under it, as an addendum
    second = sent(db, u, w.lab_case(), block="B1", request="KRAS")
    db.lab.result_arrived(second, u["imu"], result="divlji tip")
    p.reload()
    line2 = L.sendout_report_line(db.lab.get(second))
    opened = script(monkeypatch, AddendumDialog, lambda d: d._ok())
    _click(_row_of(p, second), "U nalaz…")
    assert len(opened) == 1 and opened[0].edit.toPlainText() == line2
    assert [a["text"] for a in db.addenda(cid)] == [line2]
    assert db.get(cid)["report_text"] == signed and db.get(cid)["answers"] == row["answers"]
    whole = w.report_text()
    assert whole.index(line) < whole.index("DODATAK 1 (") < whole.index(line2)
    # the first result is in the signed text already: he is asked before it goes in a second time
    said.question_reply = QMessageBox.No
    _click(_row_of(p, oid), "U nalaz…")
    assert said.questions == [ASK_AGAIN] and len(db.addenda(cid)) == 1 and len(opened) == 1
    assert said.unexpected == []


def test_result_corrected_after_signing_goes_under_the_report_as_an_addendum(lab, windows, said, monkeypatch):
    db, u = lab
    said.warning_reply = QMessageBox.Yes                                    # „Finalizovati ipak?”
    w = windows(db, u["pat"])
    w.f_case.setText("416/26")
    assert w.save("draft")
    cid = w.case_id
    oid = sent(db, u, w.lab_case())
    db.lab.result_arrived(oid, u["imu"], result="detektovana mutacija")
    p = w.lab_panel
    p.reload()
    old = L.sendout_report_line(db.lab.get(oid))
    script(monkeypatch, LO.ReportSectionDialog, lambda d: d.ok.click())
    _click(_row_of(p, oid), "U nalaz…")
    w.finalize()
    signed = db.get(cid)["report_text"]
    assert db.get(cid)["status"] == "final" and old in signed and _marks(_row_of(p, oid)) == []
    db.lab.correct_result(oid, u["imu"], result="nije detektovana mutacija")       # on the board, later
    p.reload()
    assert _marks(_row_of(p, oid)) == [LO.STALE] and _mark(_row_of(p, oid)).toolTip() == LO.STALE_SIGNED
    new = L.sendout_report_line(db.lab.get(oid))
    opened = script(monkeypatch, AddendumDialog, lambda d: d._ok())
    _click(_row_of(p, oid), "U nalaz…")
    assert opened[0].edit.toPlainText() == f"{LO.CORRECTION}\n{new}"
    assert [a["text"] for a in db.addenda(cid)] == [f"{LO.CORRECTION}\n{new}"]
    assert db.get(cid)["report_text"] == signed and _marks(_row_of(p, oid)) == []
    whole = w.report_text()
    assert whole.index(old) < whole.index("DODATAK 1 (") < whole.index(new)
    w.new_case(ask=False)                                                   # the case opened again, later
    w.open_case(cid)
    assert _marks(_row_of(w.lab_panel, oid)) == [] and said.unexpected == []


def test_result_corrected_before_signing_is_marked_when_the_case_is_opened(lab, windows, said, monkeypatch):
    db, u = lab
    w = windows(db, u["pat"])
    w.f_case.setText("417/26")
    assert w.save("draft")
    cid = w.case_id
    oid = sent(db, u, w.lab_case())
    db.lab.result_arrived(oid, u["imu"], result="detektovana mutacija")
    p = w.lab_panel
    p.reload()
    old = L.sendout_report_line(db.lab.get(oid))
    script(monkeypatch, LO.ReportSectionDialog, lambda d: d.ok.click())
    _click(_row_of(p, oid), "U nalaz…")
    assert w.save("draft")
    w.new_case(ask=False)
    db.lab.correct_result(oid, u["imu"], result="nije detektovana mutacija")       # while the case was closed
    w.open_case(cid)
    p = w.lab_panel
    assert _marks(_row_of(p, oid)) == [LO.STALE] and not w.dirty
    assert db.get(cid)["answers"][CS.SENDOUT_KEY] == old
    new = L.sendout_report_line(db.lab.get(oid))
    opened = script(monkeypatch, LO.ReportSectionDialog, lambda d: d.ok.click())
    _click(_row_of(p, oid), "U nalaz…")
    assert opened[0].edit.toPlainText() == new and w.answers[CS.SENDOUT_KEY] == new and w.dirty
    assert _marks(_row_of(p, oid)) == [] and new in w.preview.toPlainText() and old not in w.preview.toPlainText()


# ================================================================ more cases found by planting errors in the code
def test_result_on_a_card_that_a_colleague_sent_again_meanwhile(lab, boards, said, monkeypatch):
    db, u = lab
    oid = sent(db, u)
    w = boards(db, u["imu"])

    def step(d):
        db.lab.give_back(oid, u["imu"])                                     # at the other computer, meanwhile
        db.lab.send_out(oid, u["oba"], dest="Zavod Y")
        d.text.setPlainText("bez mutacije")
        d._ok()
    opened = script(monkeypatch, LW.ResultDialog, step)
    _card(w, oid)[1].buttons["result"].click()
    assert len(opened) == 1 and len(said.infos) == 1 and said.infos[0].startswith(CHANGED)
    o = db.lab.get(oid)
    assert (o["status"], o["result"], o["taken_by"]) == ("working", None, "oba")


def test_result_from_the_strip_on_a_send_out_that_was_sent_again_meanwhile(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = sent(db, u, case)
    p = strips(db, u["pat"], case)

    def step(d):
        db.lab.give_back(oid, u["imu"])
        db.lab.send_out(oid, u["oba"], dest="Zavod Y")
        d.text.setPlainText("bez mutacije")
        d._ok()
    opened = script(monkeypatch, LW.ResultDialog, step)
    _click(_row_of(p, oid), "Rezultat stigao…")
    assert len(opened) == 1 and len(said.warnings) == 1 and said.warnings[0].startswith(CHANGED)
    assert (db.lab.get(oid)["status"], db.lab.get(oid)["result"]) == ("working", None)


def test_correction_from_the_strip_when_the_laboratory_corrected_it_meanwhile(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = answered(db, u, case, result="prvi tekst")
    p = strips(db, u["pat"], case)

    def step(d):
        db.lab.correct_result(oid, u["imu"], result="tekst laboratorije")
        d.text.setPlainText("tekst patologa")
        d._ok()
    opened = script(monkeypatch, LW.ResultDialog, step)
    _click(_row_of(p, oid), "Ispravi…")
    assert len(opened) == 1 and len(said.warnings) == 1 and said.warnings[0].startswith(CHANGED)
    assert db.lab.get(oid)["result"] == "tekst laboratorije"


def test_spoljne_laboratorije_opens_on_the_laboratory_the_board_shows(lab, boards, said, monkeypatch):
    db, u = lab
    w = boards(db, u["oba"])
    w.scope_box.setCurrentIndex(w.scope_box.findData("histo"))
    w.scope_box.activated.emit(w.scope_box.currentIndex())                  # as a click on the list does
    opened = script(monkeypatch, LW.SendoutListsDialog, lambda d: d.accept())
    w.a_sendouts.trigger()
    assert len(opened) == 1 and opened[0].lab.currentData() == "histo" and said.messages() == []


def test_dialog_spoljne_laboratorije_removes_only_a_chosen_row(lab, said, made):
    db, u = lab
    d = LW.SendoutListsDialog(db, u["imu"], "imuno")
    made.append(d)
    d.lists["request"].setCurrentRow(1)
    d.lists["request"].clearSelection()                                     # the row is current, but not chosen
    d.remove("request")
    assert _listed(d, "request") == SEEDED and said.messages() == []


def test_proposal_that_sends_blocks_and_slides_comes_back_with_both(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["rez"])
    oid = send(db, u["rez"], case, material="both", dest="Institut X")
    p = strips(db, u["rez"], case)
    _click(_row_of(p, oid), "Izmeni")
    assert (p.send_blocks.isChecked(), p.send_slides.isChecked()) == (True, True) and said.messages() == []
