"""RFZO 4a-2: the „RFZO unos” paste panel (sinoptik/rfzo_unos.py, ui/rfzo_unos.py).

Covers: the BIRPIS settings (Administrator only), the match of the window in front (title text ignoring case, the
optional program name), the pastes of a case (code, then quantity; quantity step off), skip and undo, a correction
pasting only what was added and listing what to remove, and the panel: delayed rendering (the text is produced only
when asked), a paste into BIRPIS takes the line and puts the next one on the clipboard, a paste elsewhere leaves it,
the case is marked „uneto u BIRPIS” when it is empty and the panel moves to the next case."""
import os
from datetime import date

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import rfzo as R  # noqa: E402
from sinoptik import rfzo_unos as U  # noqa: E402
from sinoptik.auth import AuthError  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402


@pytest.fixture
def today():
    """Today's date when the test runs (not when the file is imported: a run that crosses midnight UTC saved the rows
    under the new day and looked them up under the old one – v0.136.0 main build, 11 Dec 2026)."""
    return date.today().isoformat()


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("rfzo_unos") / "base.db", protocols)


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


def _ihc(db, u, names, number="77/26"):
    ids = S.add_antibodies(db, u["imu"])
    case = S.new_case(db, u["pat"], number=number, patient="P" + number[:3]) if number != "77/26" else None
    oid = S.order(db, u["pat"], S.IHC, case=case, block="A1", antibodies=[ids[n] for n in names])
    db.lab.take(oid, u["imu"])
    db.lab.finish(oid, u["imu"])


class FakeClipboard:
    def __init__(self):
        self.mime = None

    def setMimeData(self, mime):            # noqa: N802 (Qt)
        self.mime = mime

    def mimeData(self):                      # noqa: N802 (Qt)
        return self.mime

    def clear(self):
        self.mime = None

    def peek(self) -> str:                    # what is offered, without asking for it (no paste)
        return self.mime._text

    def paste(self) -> str:
        return self.mime.retrieveData("text/plain", None)


# ---------------------------------------------------------------- settings and the window in front
def test_settings_and_match(lab):
    db, u = lab
    cfg = U.settings(db.conn)
    assert cfg == dict(title="BIRPIS", exe="", quantity=True)
    assert U.is_birpis("Birpis – Klinički centar", "x.exe", cfg)
    assert not U.is_birpis("Beležnica", "notepad.exe", cfg)
    with pytest.raises(AuthError):
        U.save_settings(db.conn, u["imu"], "BIRPIS", "", True)
    with pytest.raises(R.RfzoError):
        U.save_settings(db.conn, u["admin"], "  ", "", True)
    U.save_settings(db.conn, u["admin"], "Bolnički IS", r"C:\Program Files\BIRPIS\birpis.exe", False)
    cfg = U.settings(db.conn)
    assert cfg == dict(title="Bolnički IS", exe="birpis.exe", quantity=False)
    assert U.is_birpis("prozor", "BIRPIS.EXE", cfg) and U.is_birpis("bolnički is – unos", "", cfg)
    assert U.foreground() == ("", "") or os.name == "nt"


# ---------------------------------------------------------------- the pastes of a case
def test_queue_code_then_quantity_skip_undo(lab, today):
    db, u = lab
    _ihc(db, u, ("ER", "PR", "CD3"))
    q = U.day_queues(db.conn, "imunolab", today, today, True)[0]
    assert [s.text() for s in q.todo] == ["L025179", "2", "L029587", "1"]
    assert q.todo[1].label() == "količina 2 (L025179)"
    q.skip()                                          # a code moves with its quantity
    assert [s.text() for s in q.todo] == ["L029587", "1", "L025179", "2"]
    q.taken("2026-12-04T10:00:00")
    assert q.next.text() == "1" and [s.text() for s in q.done] == ["L029587"]
    assert q.undo().text() == "L029587" and q.next.text() == "L029587" and not q.done
    only_codes = U.day_queues(db.conn, "imunolab", today, today, False)[0]
    assert [s.text() for s in only_codes.todo] == ["L025179", "L029587"]


def test_correction_pastes_only_what_was_added(lab, today):
    db, u = lab
    _ihc(db, u, ("ER", "CD3", "CK7"))
    R.mark_entered(db.conn, u["imu"], "imunolab", ["77/26"])
    assert U.day_queues(db.conn, "imunolab", today, today, True) == []
    _ihc(db, u, ("CD20",))
    db.conn.execute("UPDATE lab_orders SET status='cancelled' WHERE id=(SELECT MIN(id) FROM lab_orders)")
    db.conn.commit()
    q = U.day_queues(db.conn, "imunolab", today, today, True)[0]
    assert [s.text() for s in q.todo] == []
    assert [(c, k) for c, _name, k in q.remove] == [("L025179", 1), ("L029587", 1)]


# ---------------------------------------------------------------- the panel
def test_panel_pastes_into_birpis_only(lab, qapp, monkeypatch, today):
    from sinoptik.ui import rfzo_unos as P
    # what the panel sees as BRPIS's own active window is set by the test: a window an earlier test on the same
    # worker left active would make every paste below count as "BRPIS itself" (flaky, 6 Dec 2026)
    active = {"window": None}
    monkeypatch.setattr(P.QApplication, "activeWindow", staticmethod(lambda: active["window"]))
    db, u = lab
    _ihc(db, u, ("ER", "CD3"))
    _ihc(db, u, ("CK7",), number="701/26")
    front = {"title": "BIRPIS – unos usluga", "exe": "birpis.exe"}
    clip = FakeClipboard()
    w = P.PastePanel(db, u["imu"], "imunolab", today, today, foreground=lambda: (front["title"], front["exe"]),
                     clipboard=clip)
    assert w.case_label.text().startswith("Slučaj 1 od 2") and "77/26" in w.case_label.text()
    assert w.todo.count() == 4 and w.todo.item(0).text().startswith("▶ L025179")
    w.copy_next()
    assert isinstance(clip.mime, P.DelayedText) and clip.mime.formats() == ["text/plain"]
    # BRPIS itself in front (its own paste, or a clipboard history tool): nothing is counted, nothing is said
    active["window"] = w
    assert clip.paste() == "L025179"
    assert w.queue.next.text() == "L025179" and not w.queue.done and "nalepite u BIRPIS" in w.status.text()
    active["window"] = None
    # pasted into another program: the line stays
    front.update(title="Beležnica", exe="notepad.exe")
    assert clip.paste() == "L025179"
    assert w.queue.next.text() == "L025179" and "van BIRPIS-a" in w.status.text()
    # pasted into BIRPIS: taken, and after a moment the quantity is on the clipboard
    front.update(title="BIRPIS – unos usluga", exe="birpis.exe")
    assert clip.paste() == "L025179"
    assert clip.paste() == "L025179" and len(w.queue.done) == 1      # asked again: counted once
    w._after_paste()
    assert clip.peek() == "1" and w.done.count() == 1
    w.undo()
    assert w.queue.next.text() == "L025179" and w.done.count() == 0
    w.copy_next()
    for _ in range(4):                                # code, quantity, code, quantity: only Ctrl+V in BIRPIS
        clip.paste()
        w._after_paste()
    # the case is empty: marked as entered, the panel shows the next one
    assert R.entered(db.conn, "imunolab")["77/26"]["codes"] == {"L025179": 1, "L029587": 1}
    assert "701/26" in w.case_label.text() and "označen kao unet" in w.status.text()
    assert w.case_label.text().startswith("Slučaj 1 od 1")
    w.go_number("999/26")
    assert "nije na listi" in w.status.text()
    w.copy_next()
    w.close()                                         # its text leaves the clipboard with it
    assert clip.mime is None


def test_sheet_opens_the_panel_and_admin_tab(lab, qapp):
    from sinoptik.ui import rfzo as RU
    db, u = lab
    _ihc(db, u, ("CD3",))
    d = RU.SheetDialog(db, u["imu"])
    panel = d.open_paste(clipboard=FakeClipboard())
    assert panel.isVisible() and panel.workplace == "imunolab" and panel.todo.count() == 2
    assert bool(panel.windowFlags() & panel.windowFlags().WindowStaysOnTopHint)
    panel.close()
    a = RU.AdminDialog(db, u["admin"])
    assert a.birpis_title.text() == "BIRPIS" and a.qty_step.isChecked()
    a.birpis_title.setText("BIRPIS bolnica")
    a.qty_step.setChecked(False)
    assert a.save_birpis()
    assert U.settings(db.conn) == dict(title="BIRPIS bolnica", exe="", quantity=False)
    a.close()


@pytest.mark.serial                                   # the system clipboard is shared by the parallel test workers
def test_real_clipboard_asks_only_when_pasted(lab, qapp, monkeypatch, today):
    from sinoptik.ui import rfzo_unos as P
    # no window of BRPIS is active (an earlier test's window could be): the paste comes from the program in front
    monkeypatch.setattr(P.QApplication, "activeWindow", staticmethod(lambda: None))
    db, u = lab
    _ihc(db, u, ("CD3",))
    w = P.PastePanel(db, u["imu"], "imunolab", today, today, foreground=lambda: ("BIRPIS", "birpis.exe"))
    w.copy_next()
    assert len(w.queue.done) == 0                     # on the clipboard, nobody has asked yet
    assert qapp.clipboard().text() == "L029587"       # asked = pasted into BIRPIS
    assert [s.text() for s in w.queue.done] == ["L029587"]
    w.close()
    assert qapp.clipboard().text() == ""
