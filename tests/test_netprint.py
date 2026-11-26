"""v0.40.1: laboratory printers given by IP address and port (sinoptik/netprint.py and its use in
sinoptik/ui/lab_orders.py).

The network printer is a small TCP server on 127.0.0.1 started by the test: it collects what a printer's raw
port (9100) would get. Covers the checks of the address and the port, the stored text, PJL around the PDF,
sending, the errors in words (refused, timeout, unknown name), the probe for Provera i dijagnostika, the
printers dialog with „Mrežni štampač”, printer_name/printer_ready/print_html for a network printer, the order
that stays with the laboratory when the paper fails (print_fallback) and the lines in Provera i dijagnostika."""
import socket
import threading

import pytest

import lab_support as S
from sinoptik import lab as L
from sinoptik import netprint as NP
from sinoptik.engine import load_all

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QGroupBox, QMessageBox, QPushButton  # noqa: E402

import sinoptik.ui.lab_orders as LO  # noqa: E402
from sinoptik.ui.lab_orders import LabDesk, LabPrintersDialog, printer_name, printer_ready  # noqa: E402

NOW = "2026-11-26T10:15:00"


# ---------------------------------------------------------------- a printer on 127.0.0.1
class FakePrinter:
    """Accepts connections like a JetDirect port and keeps the bytes of each job."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.jobs: list[bytes] = []
        self.done = threading.Event()
        self._t = threading.Thread(target=self._serve, daemon=True)
        self._t.start()

    def _serve(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            with c:
                data = b""
                while True:
                    b = c.recv(65536)
                    if not b:
                        break
                    data += b
            self.jobs.append(data)
            self.done.set()

    def wait(self, n=1, timeout=5.0):
        for _ in range(int(timeout * 20)):
            if len(self.jobs) >= n:
                return True
            self.done.wait(0.05)
        return len(self.jobs) >= n

    @property
    def target(self):
        return NP.target("127.0.0.1", self.port)

    def close(self):
        self.sock.close()


@pytest.fixture
def printer():
    p = FakePrinter()
    yield p
    p.close()


def closed_port() -> int:
    """A port on 127.0.0.1 where nobody listens: the connection is refused."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# ---------------------------------------------------------------- the address and the stored text
@pytest.mark.parametrize("host", ["10.0.12.34", "192.168.1.250", "stampac-imuno", "hp4003.bolnica.local", "::1",
                                  "fe80::1"])
def test_good_addresses(host):
    assert NP.host_problem(host) == ""


@pytest.mark.parametrize("host,word", [("", "Upišite"), ("192.168.1.300", "nije ispravna IP adresa"),
                                       ("10.0.12", "nije ispravna IP adresa"), ("stampac imuno", "nije ispravna"),
                                       ("-hp", "nije ispravna"), ("hp_4003", "nije ispravna"),
                                       ("a" * 64, "nije ispravna"), ("http://10.0.0.1", "nije ispravna")])
def test_bad_addresses_say_why(host, word):
    assert word in NP.host_problem(host)


def test_ports():
    assert NP.port_problem(9100) == "" and NP.port_problem(1) == "" and NP.port_problem(65535) == ""
    assert "između" in NP.port_problem(0) and "između" in NP.port_problem(65536)
    assert "broj" in NP.port_problem("x")


def test_stored_text_goes_there_and_back():
    assert NP.target(" 10.0.12.34 ", 9100) == "tcp://10.0.12.34:9100"
    assert NP.parse("tcp://10.0.12.34:9100") == ("10.0.12.34", 9100)
    assert NP.parse("TCP://hp4003:9101") == ("hp4003", 9101)
    assert NP.parse("tcp://hp4003") == ("hp4003", NP.DEFAULT_PORT)
    assert NP.target("fe80::1", 9100) == "tcp://[fe80::1]:9100" and NP.parse("tcp://[fe80::1]:9100") == ("fe80::1",
                                                                                                         9100)
    assert NP.shown("tcp://[fe80::1]:9100") == "[fe80::1]:9100" and NP.shown("tcp://10.0.0.5:9100") == "10.0.0.5:9100"


@pytest.mark.parametrize("value", ["HP LaserJet Pro 4003dn", "", None, "\\\\server\\hp"])
def test_a_windows_name_is_not_a_network_printer(value):
    assert NP.parse(value) is None and not NP.is_network(value) and NP.shown(value) == (value or "")


@pytest.mark.parametrize("value", ["tcp://", "tcp://10.0.0.300:9100", "tcp://10.0.0.1:x", "tcp://10.0.0.1:0",
                                   "tcp://10.0.0.1:70000"])
def test_a_spoilt_network_value_is_not_used(value):
    assert NP.is_network(value) and NP.parse(value) is None


def test_pjl_around_the_pdf():
    job = NP.pjl_pdf(b"%PDF-1.4 x %%EOF", 'Narudzbenica 7"; @PJL')
    assert job.startswith(b"\x1b%-12345X@PJL\r\n@PJL JOB NAME=\"Narudzbenica 7__ _PJL\"\r\n@PJL ENTER LANGUAGE=PDF\r\n")
    assert b"%PDF-1.4 x %%EOF" in job and job.endswith(b"@PJL EOJ NAME=\"Narudzbenica 7__ _PJL\"\r\n\x1b%-12345X")


# ---------------------------------------------------------------- sending
def test_send_reaches_the_printer(printer):
    NP.send(printer.target, b"%PDF-1.4 strana %%EOF", "Probna")
    assert printer.wait()
    [job] = printer.jobs
    assert job == NP.pjl_pdf(b"%PDF-1.4 strana %%EOF", "Probna")


def test_refused_says_so():
    port = closed_port()
    with pytest.raises(NP.PrintError) as e:
        NP.send(NP.target("127.0.0.1", port), b"%PDF")
    assert "odbio vezu" in str(e.value) and f"127.0.0.1:{port}" in str(e.value) and "9100" in str(e.value)


def test_timeout_says_so(monkeypatch):
    def slow(*a, **k):
        raise socket.timeout("timed out")
    monkeypatch.setattr(socket, "create_connection", slow)
    with pytest.raises(NP.PrintError) as e:
        NP.send("tcp://10.0.12.34:9100", b"%PDF")
    assert "ne odgovara" in str(e.value) and "5 s" in str(e.value) and "10.0.12.34:9100" in str(e.value)


def test_unknown_name_says_so(monkeypatch):
    def unknown(*a, **k):
        raise socket.gaierror(11001, "getaddrinfo failed")
    monkeypatch.setattr(socket, "create_connection", unknown)
    with pytest.raises(NP.PrintError) as e:
        NP.send("tcp://hp-nema:9100", b"%PDF")
    assert "nije pronađen" in str(e.value) and "hp-nema" in str(e.value)


def test_unreachable_network(monkeypatch):
    def away(*a, **k):
        raise OSError(10065, "No route to host")
    monkeypatch.setattr(socket, "create_connection", away)
    with pytest.raises(NP.PrintError) as e:
        NP.send("tcp://10.9.9.9:9100", b"%PDF")
    assert "nije dostupan" in str(e.value)


def test_send_to_a_spoilt_value_is_refused():
    with pytest.raises(NP.PrintError):
        NP.send("tcp://10.0.0.300:9100", b"%PDF")


def test_probe(printer, monkeypatch):
    ok, text = NP.probe(printer.target)
    assert ok and "dostupan" in text
    ok, text = NP.probe(NP.target("127.0.0.1", closed_port()))
    assert not ok and "odbija vezu" in text
    assert NP.probe("tcp://x:0")[0] is False

    def slow(*a, **k):
        raise socket.timeout()
    monkeypatch.setattr(socket, "create_connection", slow)
    ok, text = NP.probe("tcp://10.0.12.34:9100")
    assert not ok and "ne odgovara" in text


# ---------------------------------------------------------------- in the program
@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("netlab") / "base.db", protocols)


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def lab(base, protocols, tmp_path, monkeypatch):
    monkeypatch.setattr(L, "_now", lambda: NOW)
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    db.conn.close()


@pytest.fixture
def boxes(monkeypatch, qapp):
    """Every message box answers by itself: warnings/infos are collected, exec() clicks press['text']."""
    said = {"warnings": [], "infos": [], "boxes": []}
    press = {"text": "Zatvori"}
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said["warnings"].append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: said["infos"].append(a[2]) or QMessageBox.Ok)

    def exec_(box):
        buttons = {b.text(): b for b in box.buttons()}
        said["boxes"].append({"text": box.text(), "info": box.informativeText(), "buttons": list(buttons)})
        buttons[press["text"]].click()
        return 0
    monkeypatch.setattr(QMessageBox, "exec", exec_)
    return said, press


@pytest.fixture
def dialog(lab, boxes, monkeypatch, tmp_path):
    db, _u = lab
    monkeypatch.setattr(LO, "installed_printers", lambda: ["Stampac A"])
    settings = QSettings(str(tmp_path / "printers.ini"), QSettings.IniFormat)
    made = []

    def make():
        d = LabPrintersDialog(db, settings)
        made.append(d)
        return d
    yield db, settings, make
    for d in made:
        d.close()
        d.deleteLater()


def _visible(d, lab_, w):
    return d.forms[lab_].isRowVisible(w)


def test_dialog_network_printer_is_saved_as_ip_and_port(dialog):
    db, settings, make = dialog
    settings.setValue("lab_printer_imuno", "Moj-imuno")
    d = make()
    assert d.mode["imuno"].currentIndex() == 0 and _visible(d, "imuno", d.shared["imuno"])
    assert not _visible(d, "imuno", d.host["imuno"])
    d.mode["imuno"].setCurrentIndex(1)
    assert _visible(d, "imuno", d.host["imuno"]) and _visible(d, "imuno", d.port["imuno"])
    assert not _visible(d, "imuno", d.shared["imuno"]) and not _visible(d, "imuno", d.local["imuno"])
    assert d.port["imuno"].value() == 9100
    d.host["imuno"].setText(" 10.0.12.34 ")
    d.port["imuno"].setValue(9101)
    assert d.name("imuno") == "tcp://10.0.12.34:9101"
    d.save()
    assert db.setting("lab_printer_imuno") == "tcp://10.0.12.34:9101"
    assert not settings.contains("lab_printer_imuno")          # a network printer is the same for every computer
    assert printer_name(db, settings, "imuno") == "tcp://10.0.12.34:9101"


def test_dialog_shows_a_stored_network_printer(dialog):
    db, settings, make = dialog
    db.set_setting("lab_printer_histo", "tcp://hp-m404:9100")
    d = make()
    assert d.mode["histo"].currentIndex() == 1 and d.host["histo"].text() == "hp-m404"
    assert d.port["histo"].value() == 9100 and d.shared["histo"].currentText() == ""
    assert d.mode["imuno"].currentIndex() == 0


def test_dialog_refuses_a_bad_address(dialog):
    db, settings, make = dialog
    d = make()
    d.mode["histo"].setCurrentIndex(1)
    d.host["histo"].setText("192.168.1.300")
    assert not d.ok.isEnabled() and "nije ispravna IP adresa" in d.problem["histo"].text()
    assert _visible(d, "histo", d.problem["histo"])
    d.save()
    assert db.setting("lab_printer_histo") is None and d.result() == 0
    d.host["histo"].setText("192.168.1.30")
    assert d.ok.isEnabled() and not _visible(d, "histo", d.problem["histo"])
    d.mode["histo"].setCurrentIndex(0)                 # back to Windows: the typed address does not matter
    d.host["histo"].setText("x y")
    assert d.ok.isEnabled()


def test_dialog_empty_address_means_no_printer(dialog):
    db, settings, make = dialog
    db.set_setting("lab_printer_imuno", "tcp://10.0.0.5:9100")
    d = make()
    d.host["imuno"].setText("")
    assert d.ok.isEnabled()
    d.save()
    assert db.setting("lab_printer_imuno") is None


def _test_button(d, lab_):
    box = next(b for b in d.findChildren(QGroupBox) if b.title() == L.LABS[lab_])
    return next(b for b in box.findChildren(QPushButton) if b.text() == "Probna strana")


def test_dialog_test_page_reaches_the_network_printer(dialog, boxes, printer):
    db, settings, make = dialog
    said, _ = boxes
    d = make()
    d.mode["imuno"].setCurrentIndex(1)
    _test_button(d, "imuno").click()
    assert said["infos"] == ["Prvo upišite IP adresu štampača."]
    d.host["imuno"].setText("127.0.0.1")
    d.port["imuno"].setValue(printer.port)
    _test_button(d, "imuno").click()
    assert printer.wait()
    [job] = printer.jobs
    assert job.startswith(NP.UEL + b"@PJL") and b"ENTER LANGUAGE=PDF" in job and b"%PDF" in job
    assert said["infos"][-1] == f"Probna strana je poslata na „127.0.0.1:{printer.port}”."
    assert said["warnings"] == []


def test_dialog_test_page_failure_is_told(dialog, boxes):
    db, settings, make = dialog
    said, _ = boxes
    d = make()
    d.mode["histo"].setCurrentIndex(1)
    port = closed_port()
    d.host["histo"].setText("127.0.0.1")
    d.port["histo"].setValue(port)
    _test_button(d, "histo").click()
    [w] = said["warnings"]
    assert w.startswith("Probna strana nije poslata:") and "odbio vezu" in w
    d.host["histo"].setText("10.0.0.300")
    _test_button(d, "histo").click()
    assert "nije ispravna IP adresa" in said["warnings"][-1]


def test_printer_name_network_wins_over_an_own_windows_name(lab, tmp_path):
    db, _u = lab
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    settings.setValue("lab_printer_imuno", "Moj-imuno")
    db.set_setting("lab_printer_imuno", "tcp://10.0.0.5:9100")
    assert printer_name(db, settings, "imuno") == "tcp://10.0.0.5:9100"
    db.set_setting("lab_printer_imuno", "Zajednicki")
    assert printer_name(db, settings, "imuno") == "Moj-imuno"


def test_printer_ready_for_a_network_printer():
    assert printer_ready("tcp://10.0.0.5:9100") is True        # not asked over the network at sending
    assert printer_ready("tcp://10.0.0.300:9100") is False


def test_ask_send_names_a_spoilt_network_printer(boxes, qapp):
    said, press = boxes
    press["text"] = "Samo elektronski"
    assert LO.ask_send(None, "imuno", "tcp://10.0.0.300:9100") == "electronic"
    assert "Mrežni štampač" in said["boxes"][0]["info"] and "nije ispravno podešen" in said["boxes"][0]["info"]


def test_print_order_to_a_network_printer(lab, qapp, printer):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    oid = S.order(db, u["pat"], S.IHC, block="A1", antibodies=[ab["ER"], ab["PR"]])
    LO.print_order(db.lab.get(oid), printer.target)
    assert printer.wait()
    [job] = printer.jobs
    assert f'@PJL JOB NAME="Narudzbenica {oid}"'.encode() in job
    pdf = job[job.index(b"%PDF"):job.rindex(b"%%EOF") + 5]
    assert len(pdf) > 1000


def test_print_html_to_a_dead_network_printer_is_a_lab_error(qapp):
    with pytest.raises(L.LabError) as e:
        LO.print_html("<p>x</p>", NP.target("127.0.0.1", closed_port()))
    assert "odbio vezu" in str(e.value)


def test_html_to_pdf(qapp):
    assert LO.html_to_pdf("<p>čćšđž</p>").startswith(b"%PDF")


# ---------------------------------------------------------------- a failed print never loses the order
def _desk(db, user, tmp_path):
    w = S.fake_window(db, user, tmp_path, None)
    return w, LabDesk(w)


def test_failed_network_print_offers_another_way_and_keeps_the_order(lab, qapp, boxes, tmp_path):
    db, u = lab
    said, press = boxes
    oid = S.order(db, u["pat"], ("histo", S.BLOCK_VIEW), block="A1")
    o = db.lab.get(oid)
    db.set_setting(LO.PRINTER_KEYS[o["lab"]], NP.target("127.0.0.1", closed_port()))
    w, desk = _desk(db, u["pat"], tmp_path)
    try:
        assert desk.print(oid) is False
        [b] = said["boxes"]
        assert b["text"].startswith("Štampa nije uspela:") and "odbio vezu" in b["text"]
        assert "poslata elektronski" in b["info"]
        assert b["buttons"] == ["Štampaj na drugom štampaču…", "Sačuvaj kao PDF…", "Zatvori"]
        o = db.lab.get(oid)
        assert o["printed_at"] is None and o["status"] == "ordered"
    finally:
        w.close()
        w.deleteLater()


def test_fallback_saves_a_pdf(lab, qapp, boxes, tmp_path, monkeypatch):
    said, press = boxes
    press["text"] = "Sačuvaj kao PDF…"
    out = tmp_path / "n.pdf"
    from PySide6.QtWidgets import QFileDialog
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), "PDF (*.pdf)"))
    assert LO.print_fallback(None, "<p>Narudžbenica</p>", "Štampač ne odgovara.") == "pdf"
    assert out.read_bytes().startswith(b"%PDF")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: ("", ""))
    assert LO.print_fallback(None, "<p>x</p>", "y") is None


def test_fallback_through_the_print_dialog(lab, qapp, boxes, tmp_path, monkeypatch):
    said, press = boxes
    press["text"] = "Štampaj na drugom štampaču…"
    from PySide6.QtPrintSupport import QPrintDialog
    from PySide6.QtWidgets import QDialog
    out = tmp_path / "d.pdf"

    def accept(dlg):
        from PySide6.QtPrintSupport import QPrinter
        dlg.printer().setOutputFormat(QPrinter.PdfFormat)
        dlg.printer().setOutputFileName(str(out))
        return QDialog.Accepted
    monkeypatch.setattr(QPrintDialog, "exec", accept)
    assert LO.print_fallback(None, "<p>Narudžbenica</p>", "x") == "printed"
    assert out.read_bytes().startswith(b"%PDF")
    monkeypatch.setattr(QPrintDialog, "exec", lambda dlg: QDialog.Rejected)
    assert LO.print_fallback(None, "<p>x</p>", "y") is None


def test_printed_through_the_fallback_counts_as_printed(lab, qapp, boxes, tmp_path, monkeypatch):
    db, u = lab
    oid = S.order(db, u["pat"], ("histo", S.BLOCK_VIEW), block="A1")
    monkeypatch.setattr(LO, "print_order", lambda *a, **k: (_ for _ in ()).throw(L.LabError("ne odgovara")))
    monkeypatch.setattr(LO, "print_fallback", lambda *a, **k: "printed")
    w, desk = _desk(db, u["pat"], tmp_path)
    try:
        assert desk.print(oid) is True and db.lab.get(oid)["printed_at"] == NOW
    finally:
        w.close()
        w.deleteLater()


# ---------------------------------------------------------------- Provera i dijagnostika
def test_diagnostics_has_a_line_per_laboratory_printer(lab, qapp, printer, tmp_path):
    db, _u = lab
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    db.set_setting("lab_printer_imuno", printer.target)
    db.set_setting("lab_printer_histo", "Sinoptik-test-nepostojeci-stampac-7f3a9c41e0")
    lines = dict(LO.printer_diagnostics(db, settings))
    assert lines[f"Štampač – {L.LABS['imuno']}"] == f"mrežni, 127.0.0.1:{printer.port} dostupan"
    assert "NIJE dodat" in lines[f"Štampač – {L.LABS['histo']}"]
    db.set_setting("lab_printer_imuno", NP.target("127.0.0.1", closed_port()))
    db.set_setting("lab_printer_histo", None)
    lines = dict(LO.printer_diagnostics(db, settings))
    assert "odbija vezu" in lines[f"Štampač – {L.LABS['imuno']}"]
    assert lines[f"Štampač – {L.LABS['histo']}"] == "nije podešen"


def test_run_check_adds_the_printer_lines(lab, qapp, monkeypatch, tmp_path):
    db, _u = lab
    from sinoptik import netcheck
    from sinoptik.ui import diagnostics
    monkeypatch.setattr(netcheck, "run", lambda *a, **k: netcheck.Report(tmp_path, "pc"))
    db.set_setting("lab_printer_histo", "tcp://10.0.0.300:9100")
    r = diagnostics.run_check(db, None, None, QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    lines = dict(r.info)
    assert lines[f"Štampač – {L.LABS['imuno']}"] == "nije podešen"
    assert "nije ispravno podešen" in lines[f"Štampač – {L.LABS['histo']}"]
    assert f"Štampač – {L.LABS['histo']}" in r.text()
