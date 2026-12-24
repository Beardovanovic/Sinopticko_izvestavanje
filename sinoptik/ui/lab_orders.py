"""The doctor's side of the laboratory orders (v0.34).

LabOrderPanel is the strip „Dodatna obrada materijala” right under the toolbar of the reporting window: the menu
of analyses, what the chosen analysis needs (block, number of levels, the case whose reserve is asked for, the
antibodies numbered 1 to 100) and, on the right, the orders of the open case with their state and predicted time.
A pathologist sends an order; a resident proposes one, and the laboratory gets it when the pathologist confirms.

Material for a laboratory outside the hospital (v0.38) is ordered in the same strip: the analysis „Spoljna
laboratorija” of either laboratory asks for the block, what is sent, the analysis that is wanted and (if known)
where it goes. When the answer is in, its row offers „U nalaz…”: the result becomes a line of the report's
section „Rezultati spoljnih laboratorija” (ReportSectionDialog), or an addendum when the report is signed.

Immunohistochemistry (v0.49): every order sent gives rows of the section „Imunohistohemija” of the report form by
themselves (lab_results.IhcSection, sinoptik/ihc.py); on a signed report „Imunohistohemija – dodatak…” offers the
orders that finished after signing as an addendum.

Several blocks (v0.56): „Dodaj kalup” under the antibody menus adds one more block of the same case, with its own
Kalup field and its own antibodies (BlockSection). One sending then gives one order per block (Lab.create_many),
so each block keeps its own card, paper order, stainer, ticks and rows in the report.

LabOverviewDialog lists all of one's orders („Laboratorija” in the toolbar), LabRegistryDialog shows the
laboratory register and exports it to Excel, LabPrintersDialog holds the printers of the laboratories: a Windows
printer by name, or (v0.40.1) a network printer by IP address and port (sinoptik/netprint.py).
"""
from __future__ import annotations

import re
from datetime import date
from html import escape as esc

from PySide6.QtCore import QDate, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QStandardItem, QStandardItemModel, QTextDocument
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QCompleter, QDateEdit, QDialog, QFileDialog,
                               QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
                               QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout,
                               QWidget)

from .. import case_sections as CS
from .. import hitno as H
from .. import lab as L
from .. import netprint as NP
from .. import storage
from ..auth import PRINT_REFUSED, may_print, sees_case, ui_visible
from .. import ihc as IHC
from . import dbguard
from . import hitno as hitno_ui
from . import theme
from .lab_results import IhcAddendumDialog
from .lab_window import DB_AWAY, PlainDialog, ResultDialog

REFRESH_MS = 20_000


def _refresh_ms(db) -> int:
    """v0.52: the shared live-refresh interval (Administrator, 15 s by default)."""
    from .. import live
    try:
        return live.interval_seconds(db) * 1000
    except Exception:  # noqa: BLE001 - a test double without settings
        return REFRESH_MS
def _block_word(label: QLabel, field: QLineEdit, service: dict | None) -> None:
    """The block field of the order form names a smear for an analysis of the cytology bench (cyto_bench.py)."""
    from .. import cyto_bench as CB
    lab = (service or {}).get("lab")
    label.setText(CB.block_word(lab) + ":")
    field.setPlaceholderText("npr. R1" if lab == CB.LAB else "npr. A3")
    field.setToolTip(CB.BLOCK_HINT.get(lab, "Broj kalupa, ili više njih (npr. A1, A2)"))


PRINTER_KEYS = {"imuno": "lab_printer_imuno", "histo": "lab_printer_histo",       # db.setting and QSettings
                "cyto": "lab_printer_cyto"}
IN_LAB = {"imuno": "u Imunolabu", "histo": "u Histolabu", "cyto": "u Citologiji"}
STATE_TONE = {k: f"state_{k}" for k in ("proposed", "ordered", "working", "done", "impossible", "rejected",
                                        "cancelled")}            # v0.55: theme tokens (light and dark)
STATE_SHORT = (("proposed", "čeka potvrdu patologa"), ("ordered", "naručeno"), ("working", "u radu"),
               ("sent", "poslato, čeka se rezultat"), ("done", "završeno"), ("impossible", "nije moguće"))
READ_ONLY = "Slučaj je sada otvoren samo za čitanje, pa se nalaz ne može menjati."
SIGNED = ("Izveštaj je potpisan, pa se ovaj odeljak više ne menja. Naknadni rezultat dodajete kao dodatak (dugme "
          "„U nalaz…”), a potpisani tekst menjate preko „Izmeni izveštaj”.")
CORRECTED_DRAFT = ("Rezultat je ispravljen u evidenciji laboratorije, a raniji tekst je već u nalazu, u odeljku "
                   "„Rezultati spoljnih laboratorija”. Ispravite ga i tamo: dugme „Spoljne laboratorije u nalazu…”.")
CORRECTED_SIGNED = ("Rezultat je ispravljen u evidenciji laboratorije, a raniji tekst je već u potpisanom izveštaju, "
                    "koji se ne menja sam. Ispravljeni rezultat dodajte dugmetom „U nalaz…”, kao dodatak.")
STALE = "u nalazu je raniji tekst"
STALE_DRAFT = ("Rezultat je ispravljen, a u nalazu je još raniji tekst. Dugme „U nalaz…” otvara odeljak u kome je "
               "raniji tekst zamenjen ispravljenim.")
STALE_SIGNED = ("Rezultat je ispravljen, a u potpisanom izveštaju je raniji tekst. Dugme „U nalaz…” otvara dodatak "
                "sa ispravljenim rezultatom.")
CORRECTION = "Ispravka rezultata spoljne laboratorije:"         # how the addendum with a corrected result starts
TO_PATHOLOGIST = "Izveštaj je potpisan. Rezultat u nalaz dodaje patolog, kao dodatak."
IHC_NONE_NEW = ("Izveštaj je potpisan, a novih rezultata imunohistohemije nema. Potpisani tekst menjate preko "
                "„Izmeni izveštaj”.")
IHC_EMPTY = "Nijedno antitelo nema rezultat, pa dodatak nije napravljen."
# v0.55: the strip's colours are in theme.py (QFrame#labStrip, #labTrack, #labStale …)


# ---------------------------------------------------------------- printing
def _print_support():
    try:
        from PySide6.QtPrintSupport import QPrinter, QPrinterInfo
    except ImportError as e:                         # a build without the print module: the order still goes
        raise L.LabError("Štampa nije dostupna u ovoj instalaciji programa.") from e
    return QPrinter, QPrinterInfo


def installed_printers() -> list[str]:
    try:
        return list(_print_support()[1].availablePrinterNames())
    except L.LabError:
        return []


def printer_name(db, settings, lab: str) -> str:
    """The laboratory's printer as this computer knows it: its own name (if set) wins over the common one – except
    over a network printer given by IP address and port (v0.40.1), which is the same for every computer."""
    key = PRINTER_KEYS[lab]
    shared = db.setting(key) or ""
    if NP.is_network(shared):
        return shared
    return (settings.value(key, "") if settings is not None else "") or shared


def printer_ready(name: str) -> bool:
    if not name:
        return False
    if NP.is_network(name):                          # a network printer: ready when it is set right
        return NP.parse(name) is not None
    try:
        return not _print_support()[1].printerInfo(name).isNull()
    except L.LabError:
        return False


def _document(html: str) -> QTextDocument:
    doc = QTextDocument()
    doc.setDefaultFont(QFont("Segoe UI", 11))
    doc.setHtml(html)
    return doc


def html_to_pdf(html: str) -> bytes:
    """The page as a PDF (A4), as it would come out of a Windows printer."""
    import os
    import tempfile
    QPrinter, _ = _print_support()
    from PySide6.QtGui import QPageSize
    fd, path = tempfile.mkstemp(prefix="sinoptik-", suffix=".pdf")
    os.close(fd)
    try:
        printer = QPrinter(QPrinter.HighResolution)
        printer.setOutputFormat(QPrinter.PdfFormat)
        printer.setOutputFileName(path)
        printer.setPageSize(QPageSize(QPageSize.A4))
        _document(html).print_(printer)
        with open(path, "rb") as f:
            data = f.read()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    if not data.startswith(b"%PDF"):
        raise L.LabError("Stranica za štampu nije napravljena.")
    return data


def print_html(html: str, name: str = "", printer=None, job: str = "BRPIS") -> None:
    """Prints on the printer `name` (a Windows printer, or a network printer "tcp://host:port"); tests pass a
    prepared QPrinter that writes a PDF file."""
    if printer is None and NP.is_network(name):
        try:
            NP.send(name, html_to_pdf(html), job)
        except NP.PrintError as e:
            raise L.LabError(str(e)) from e
        return
    QPrinter, QPrinterInfo = _print_support()
    if printer is None:
        info = QPrinterInfo.printerInfo(name)
        if info.isNull():
            raise L.LabError(f"Štampač „{name}” nije dodat na ovom računaru.")
        printer = QPrinter(info, QPrinter.HighResolution)
    _document(html).print_(printer)


def print_order(order: dict, name: str = "", printer=None) -> None:
    print_html(L.order_html(order), name, printer, f"Narudzbenica {order.get('id', '')}")


def print_fallback(parent, html: str, problem: str, title: str = "Štampa narudžbenice") -> str | None:
    """After a failed print: the error, and the page through the Windows print dialog or as a PDF file. Returns
    "printed", "pdf" or None (closed)."""
    box = QMessageBox(QMessageBox.Warning, title, f"Štampa nije uspela: {problem}", parent=parent)
    box.setInformativeText("Narudžbenica je poslata elektronski i laboratorija je vidi na tabli. Papir možete "
                           "odštampati na drugom štampaču ili sačuvati kao PDF.")
    dialog = box.addButton("Štampaj na drugom štampaču…", QMessageBox.AcceptRole)
    pdf = box.addButton("Sačuvaj kao PDF…", QMessageBox.AcceptRole)
    box.addButton("Zatvori", QMessageBox.RejectRole)
    box.exec()
    clicked = box.clickedButton()
    try:
        if clicked is dialog:
            QPrinter, _ = _print_support()
            from PySide6.QtPrintSupport import QPrintDialog
            printer = QPrinter(QPrinter.HighResolution)
            if QPrintDialog(printer, parent).exec() != QDialog.Accepted:
                return None
            _document(html).print_(printer)
            return "printed"
        if clicked is pdf:
            path, _ = QFileDialog.getSaveFileName(parent, "Sačuvaj narudžbenicu", "narudzbenica.pdf", "PDF (*.pdf)")
            if not path:
                return None
            with open(path, "wb") as f:
                f.write(html_to_pdf(html))
            return "pdf"
    except Exception as e:  # noqa: BLE001 - the order itself is safe; say what went wrong with the paper
        QMessageBox.warning(parent, title, f"Ni ovo nije uspelo: {e}")
    return None


def printer_diagnostics(db, settings) -> list[tuple[str, str]]:
    """Provera i dijagnostika: one line per laboratory printer (reachable or not)."""
    out = []
    for lab, title in L.LABS.items():
        try:
            name = printer_name(db, settings, lab)
        except Exception as e:  # noqa: BLE001 - the base is away for a moment
            out.append((f"Štampač – {title}", f"podešavanje nije pročitano ({e})"))
            continue
        if not name:
            text = "nije podešen"
        elif NP.is_network(name):
            ok, detail = NP.probe(name)
            text = f"mrežni, {detail}"
        else:
            text = f"Windows „{name}”, " + ("dodat na ovom računaru" if printer_ready(name) else
                                            "NIJE dodat na ovom računaru")
        out.append((f"Štampač – {title}", text))
    return out


def order_summary(case_number: str, analysis: str, block: str = "", more: str = "", num: str = "") -> str:
    """What is about to be sent, confirmed or cancelled – in the question the doctor answers. more: what else
    the order says (a send-out: what is sent and where); num: the number of a range case it is for."""
    if len(analysis) > 320:                          # 100 antibodies do not fit a question
        analysis = analysis[:320].rsplit(",", 1)[0] + " …"
    return (f"Slučaj {case_number or '?'} · {analysis}" + (f" · broj {num}" if num else "")
            + (f" · kalup {block}" if block else "") + (f" · {more}" if more else ""))


def order_line(order: dict) -> str:
    """An order that is in the register, in the question about it (confirm, reject, cancel)."""
    return order_summary(order["case_number"], L.analysis_text(order), order.get("block") or "",
                         L.sendout_text(order) if order.get("kind") == "sendout" else "", order.get("num") or "")


def short_text(text: str, most: int = 160) -> str:
    """A text of several lines in one, cut at a word when it is long (the whole text is in the tooltip)."""
    text = " ".join((text or "").split())
    return text if len(text) <= most else text[:most].rsplit(" ", 1)[0] + " …"


EXPIRED_TONE = "expired"                      # the warning colour of the laboratory's lists (theme.py)


def ask_expired(parent, expired) -> bool:
    """The one notice for an order with antibodies past the date of their lot: True = send it anyway."""
    if not expired:
        return True
    box = QMessageBox(QMessageBox.Warning, "Istekao rok antitela", L.expired_notice(expired), parent=parent)
    go = box.addButton("Pošalji", QMessageBox.AcceptRole)
    box.addButton("Otkaži", QMessageBox.RejectRole)
    box.setDefaultButton(go)
    box.exec()
    return box.clickedButton() is go


def ask_send(parent, lab: str, name: str, settings=None, what: str = "") -> str | None:
    """The question at sending: only electronically, or also on the laboratory's printer. what: the order in a
    line (order_summary), so that the doctor sees what goes. Returns "electronic", "print" or None (not sent)."""
    ready = printer_ready(name)
    box = QMessageBox(QMessageBox.Question, "Slanje narudžbenice",
                      (what + "\n\n" if what else "") + f"Narudžbenica ide u {L.LABS[lab]}. Kako je šaljete?",
                      parent=parent)
    electronic = box.addButton("Samo elektronski", QMessageBox.AcceptRole)
    paper = box.addButton(f"Elektronski i odštampaj {IN_LAB[lab]}", QMessageBox.AcceptRole)
    box.addButton("Odustani", QMessageBox.RejectRole)
    if not ready:
        paper.setEnabled(False)
        box.setInformativeText(
            ("Štampač ove laboratorije još nije podešen" if not name else
             f"Mrežni štampač „{name}” nije ispravno podešen" if NP.is_network(name) else
             f"Štampač „{name}” nije dodat na ovom računaru")
            + ", pa narudžbenica može samo elektronski. Štampače podešava administrator "
              "(Podešavanja ▸ Štampači laboratorija).")
    last_paper = settings is not None and settings.value("lab_send_print", "0") == "1"
    box.setDefaultButton(paper if ready and last_paper else electronic)
    box.exec()
    clicked = box.clickedButton()
    choice = "electronic" if clicked is electronic else "print" if clicked is paper else None
    if choice and settings is not None and ready:
        settings.setValue("lab_send_print", "1" if choice == "print" else "0")
    return choice


class LabDesk:
    """What the reporting window does with orders – shared by the strip and by the overview."""

    def __init__(self, win):
        self.win, self.db, self.user = win, win.db, win.user

    @property
    def settings(self):
        return self.win.settings          # asked each time: the window may get another settings object (tests)

    def warn(self, text: str, title: str = "Dodatna obrada materijala") -> None:
        QMessageBox.warning(self.win, title, text)

    def say(self, text: str) -> None:
        self.win.statusBar().showMessage(text, 7000)

    def run(self, fn, *args, **kw) -> tuple[bool, object]:
        """A change in the register: (True, its result), or (False, None) after the user was told why not – the
        register refused it, or the database is away for a moment (another computer is writing, the share)."""
        try:
            return True, fn(*args, **kw)
        except L.LabError as e:
            self.warn(str(e))
        except storage.Errors:
            self.warn(DB_AWAY)
        return False, None

    def choice(self, lab: str, what: str = "") -> str | None:
        try:
            name = printer_name(self.db, self.settings, lab)
        except storage.Errors:
            name = ""                                # the question still comes; sending says if the base is away
        return ask_send(self.win, lab, name, self.settings, what)

    @dbguard.guard(default=False)
    def print(self, order_id: int) -> bool:
        """The paper order on the printer of the laboratory the order is addressed to."""
        if not may_print(self.user):                 # v0.46.1: the resident prints nothing
            self.warn(PRINT_REFUSED)
            return False
        o = self.db.lab.get(order_id)
        if o is None:
            return False
        try:
            print_order(o, printer_name(self.db, self.settings, o["lab"]))
        except Exception as e:  # noqa: BLE001 - the order is already with the laboratory; only the paper is missing
            if print_fallback(self.win, L.order_html(o), str(e)) != "printed":
                return False
        try:
            self.db.lab.mark_printed(order_id, self.user)
        except (L.LabError, *storage.Errors):        # printed; only the note „odštampano” is missing
            pass
        return True

    def expired(self, antibody_ids) -> list | None:
        """[[name, expires], …] of these antibodies that are past the date of their lot today; None when the
        register could not be read (the user was told)."""
        if not antibody_ids:
            return []
        done, expired = self.run(self.db.lab.expired_antibodies, list(antibody_ids))
        return expired if done else None

    def confirm(self, order: dict) -> bool:
        """A pathologist confirms a resident's proposal – from then on it is with the laboratory."""
        expired = self.expired([a["antibody_id"] for a in order.get("antibodies") or [] if a.get("antibody_id")])
        if expired is None or not ask_expired(self.win, expired):
            return False
        choice = self.choice(order["lab"], order_line(order))
        if choice is None:
            return False
        mine = self.user is not None and self.user.role == "pathologist"
        # expected_rev: he confirms the proposal as he sees it, not as it was changed meanwhile
        if not self.run(self.db.lab.confirm, order["id"], self.user, self.user.display if mine else "",
                        self.user.username if mine else None, expected_rev=order.get("rev"))[0]:
            return False
        printed = choice == "print" and self.print(order["id"])
        self.say(f"Predlog je potvrđen i poslat u {L.LABS[order['lab']]}" + (", i odštampan." if printed else "."))
        return True

    def reject(self, order: dict) -> bool:
        what = order_line(order)
        reason, ok = QInputDialog.getText(self.win, "Odbij predlog",
                                          f"{what}\n\nRazlog (vidi ga lekar koji je predložio), može i prazno:")
        if not ok:
            return False
        if not self.run(self.db.lab.reject, order["id"], self.user, reason, expected_rev=order.get("rev"))[0]:
            return False
        self.say("Predlog je odbijen.")
        return True

    def cancel(self, order: dict) -> bool:
        what = "predlog" if order["status"] == "proposed" else "narudžbenicu"
        text = order_line(order)
        if QMessageBox.question(self.win, "Otkaži", f"Otkazati {what}?\n\n{text}") != QMessageBox.Yes:
            return False
        if not self.run(self.db.lab.cancel, order["id"], self.user)[0]:
            return False
        self.say("Otkazano.")
        return True

    def switch_hitno(self, order: dict) -> bool:
        """„Označi kao hitno” / „Ukloni oznaku hitno” (schema 21): no question – it is undone with the same click."""
        on = not H.is_on(order)
        if not self.run(self.db.lab.set_hitno, order["id"], self.user, on)[0]:
            return False
        self.say("Narudžbenica je označena kao hitna." if on else "Oznaka „Hitno” je uklonjena.")
        return True

    def result(self, order: dict, correcting: bool = False) -> bool:
        """„Rezultat stigao…” on a send-out that waits for its answer, or (correcting) „Ispravi…” on one whose
        result is written: the doctor's side of what the laboratory does on its board. The dialog comes back
        with what was typed when the register refuses it (e.g. a day before the material was sent). True when
        the result was written (a correction that changed nothing is not one)."""
        ok, o = self.run(self.db.lab.get, order["id"])
        if not ok:
            return False
        if o is None or o["status"] != ("done" if correcting else "working"):
            self.warn("Narudžbenica više ne postoji." if o is None else
                      f"Narudžbenica je u međuvremenu promenjena – sada je: {L.state_text(o)}.")
            return False
        d = ResultDialog(o, self.win, correcting=correcting)
        while d.exec():
            changed = True
            try:
                if correcting:
                    changed = self.db.lab.correct_result(o["id"], self.user, expected_rev=o["rev"], **d.values())
                else:
                    self.db.lab.result_arrived(o["id"], self.user, seen=o, **d.values())
            except L.LabConflict as e:               # the laboratory was faster: its entry stays
                self.warn(str(e))
                return False
            except L.LabError as e:
                self.warn(str(e))
                continue
            except storage.Errors:
                self.warn(DB_AWAY)
                continue
            if changed:
                self.say("Rezultat je ispravljen." if correcting else
                         "Rezultat je upisan. U nalaz ga prenosite dugmetom „U nalaz…”.")
            return changed
        return False


# ---------------------------------------------------------------- antibodies 1 … 100
class AntibodyGrid(QWidget):
    """Menus numbered 1, 2, 3 … – one antibody each. „+” under the last one adds the next, up to
    MAX_ANTIBODIES. They fill a column of ROWS menus and go on in the next column to the right."""
    ROWS = 4
    # the mark behind a name: „Ki-67 (pri kraju)” and „CD30 (istekao rok 31.10.2026.)” can be ordered (an expired
    # one with a notice at sending); „(nije dostupno)” is grey and cannot
    SUFFIXES = {"low": " (pri kraju)", "out": " (nije dostupno)", "expired": " (istekao rok)"}
    MARK = re.compile(r"\s\((?:pri kraju|nije dostupno|istekao rok(?: [0-9.]+)?)\)$")
    added = Signal(QWidget)            # a new menu: whoever scrolls the grid shows it
    changed = Signal()                 # a menu was added, removed or its text changed

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: list[dict] = []                  # the list the doctors choose from: id, name, available, low …
        self._shown: list[tuple] = []                # its signature as the menus show it
        self.model = QStandardItemModel(self)        # one model for all the menus
        self.rows: list[tuple[QLabel, QComboBox]] = []
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.lay = QGridLayout()
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setHorizontalSpacing(6)
        self.lay.setVerticalSpacing(3)
        outer.addLayout(self.lay)
        outer.addStretch(1)
        self.plus = QToolButton()
        self.plus.setText("+")
        self.plus.setToolTip(f"Sledeće antitelo (do {L.MAX_ANTIBODIES})")
        self.plus.clicked.connect(lambda: self.add())
        self.minus = QToolButton()
        self.minus.setText("−")
        self.minus.setToolTip("Ukloni poslednje antitelo")
        self.minus.clicked.connect(self.remove_last)
        self.hint = QLabel(f"sledeće antitelo, do {L.MAX_ANTIBODIES}")
        self.hint.setObjectName("hint")
        self.tail = QWidget()
        tl = QHBoxLayout(self.tail)
        tl.setContentsMargins(22, 0, 0, 0)
        tl.addWidget(self.plus)
        tl.addWidget(self.minus)
        tl.addWidget(self.hint)
        tl.addStretch(1)
        self.add(focus=False)

    # --- the list
    @staticmethod
    def _signature(items: list[dict]) -> list[tuple]:
        day = L.today()                              # a lot that expired overnight changes the menu too
        return [(a["id"], a["name"], L.stock_state(a, day)) for a in items]

    def set_antibodies(self, antibodies: list[dict]) -> None:
        """A fresh list from the register. Nothing happens when the list is the same as before. Otherwise: what is
        chosen stays chosen, what is being typed stays as typed, and an antibody that the laboratory took off the
        list stays in its menu by name – sending then says that it is not on the list, instead of dropping it."""
        new = [dict(a) for a in antibodies]
        shown = self._signature(new)
        if shown == self._shown:
            return
        keep = []
        for _n, c in self.rows:
            a = self._known(c)
            keep.append((a["id"] if a else None, a["name"] if a else c.currentText(),
                         c.lineEdit().cursorPosition()))
        self.items, self._shown = new, shown
        for _n, c in self.rows:
            c.blockSignals(True)
        self.model.clear()                           # this empties the text of every menu; it is put back below
        for a, (_id, _name, state) in zip(self.items, shown):
            suffix = self.SUFFIXES.get(state, "")
            if state == "expired" and a.get("expires"):
                suffix = f" (istekao rok {L.fmt_date(a['expires'])})"
            it = QStandardItem(a["name"] + suffix)
            it.setData(a["id"], Qt.UserRole)
            if state == "out":                       # reagents used up: grey, cannot be chosen
                it.setFlags(Qt.NoItemFlags)
                theme.set_item_tone(it, "disabled")
            elif state == "expired":                 # past the date of its lot: can be chosen, in the warning colour
                theme.set_item_tone(it, EXPIRED_TONE)
            self.model.appendRow(it)
        for (_n, c), (aid, text, cursor) in zip(self.rows, keep):
            self._set(c, aid, text)
            if c.currentIndex() < 0:
                c.lineEdit().setCursorPosition(cursor)
            c.blockSignals(False)

    def _index(self, antibody_id) -> int:
        return next((i for i, a in enumerate(self.items) if a["id"] == antibody_id), -1)

    def _set(self, combo: QComboBox, antibody_id, text: str = "") -> None:
        """Shows an antibody of the list in a menu; one that is not on the list (any more): `text` as it is."""
        i = self._index(antibody_id) if antibody_id is not None else -1
        combo.setCurrentIndex(i)
        if i < 0:
            combo.setEditText(text)

    def _text(self, combo: QComboBox) -> str:
        """What a menu holds, without the mark the list writes behind a name."""
        text = " ".join(combo.currentText().split())
        return self.MARK.sub("", text).rstrip()

    def _find(self, combo: QComboBox) -> dict | None:
        """The antibody a menu holds: the one whose whole name is its text, letter case aside. A part of a name
        is not a choice – „CD5” typed for an antibody that is not on the list must never become „CD56”."""
        text = self._text(combo)
        if not text:
            return None
        key = text.casefold()
        for a in self.items:
            if a["name"].casefold() == key:
                return a
        near = [a["name"] for a in self.items if key in a["name"].casefold()]
        raise L.LabError(f"„{text}” nije na spisku antitela."
                         + (f" Slični nazivi: {', '.join(near[:4])}{' …' if len(near) > 4 else ''}." if near else "")
                         + " Izaberite antitelo iz menija.")

    def _known(self, combo: QComboBox) -> dict | None:
        try:
            return self._find(combo)
        except L.LabError:
            return None

    def _id(self, combo: QComboBox):
        a = self._known(combo)
        return a["id"] if a else None

    def _settle(self, combo: QComboBox) -> None:
        """Typed „ki-67” and left the field: the menu shows the name as the list writes it, „Ki-67”. Text that
        is not a whole name stays as typed, and sending says that it is not on the list."""
        aid = self._id(combo)
        if aid is not None and self._index(aid) != combo.currentIndex():
            combo.setCurrentIndex(self._index(aid))

    def _enter(self, combo: QComboBox) -> None:
        self._settle(combo)
        if self.rows and combo is self.rows[-1][1] and self._id(combo) is not None and self.plus.isEnabled():
            self.add()

    # --- the menus
    def add(self, focus: bool = True) -> QComboBox | None:
        if len(self.rows) >= L.MAX_ANTIBODIES:
            return None
        n = len(self.rows)
        number = QLabel(str(n + 1))
        number.setObjectName("labNumberTag")
        number.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        number.setMinimumWidth(22)
        c = QComboBox()
        c.setEditable(True)
        c.setInsertPolicy(QComboBox.NoInsert)
        c.setModel(self.model)
        c.setMaxVisibleItems(18)
        c.setMinimumWidth(210)
        comp = QCompleter(self.model, c)
        comp.setCaseSensitivity(Qt.CaseInsensitive)
        comp.setFilterMode(Qt.MatchContains)
        comp.setCompletionMode(QCompleter.PopupCompletion)
        c.setCompleter(comp)
        c.setCurrentIndex(-1)
        c.setEditText("")
        c.lineEdit().setPlaceholderText("antitelo – izaberite ili kucajte")
        c.lineEdit().editingFinished.connect(lambda c=c: self._settle(c))
        c.lineEdit().returnPressed.connect(lambda c=c: self._enter(c))
        c.editTextChanged.connect(lambda _t: self.changed.emit())
        self.lay.addWidget(number, n % self.ROWS, 2 * (n // self.ROWS))
        self.lay.addWidget(c, n % self.ROWS, 2 * (n // self.ROWS) + 1)
        self.rows.append((number, c))
        self._place_tail()
        if focus:
            c.setFocus()
        self.added.emit(self.tail)
        self.changed.emit()
        return c

    def remove_last(self) -> None:
        if len(self.rows) <= 1:
            if self.rows:
                self._set(self.rows[0][1], None)
            return
        number, c = self.rows.pop()
        for w in (number, c):
            self.lay.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        self._place_tail()
        self.changed.emit()

    def _place_tail(self) -> None:
        n = len(self.rows)
        self.lay.removeWidget(self.tail)
        self.lay.addWidget(self.tail, n % self.ROWS, 2 * (n // self.ROWS), 1, 2)
        self.plus.setEnabled(n < L.MAX_ANTIBODIES)
        self.minus.setEnabled(n > 1)
        self.hint.setText(f"sledeće antitelo, do {L.MAX_ANTIBODIES}" if n < L.MAX_ANTIBODIES
                          else f"najviše {L.MAX_ANTIBODIES} antitela u jednoj narudžbenici")

    def reset(self) -> None:
        while len(self.rows) > 1:
            self.remove_last()
        self._set(self.rows[0][1], None)

    def empty(self) -> bool:
        """No menu holds anything – not even text that is being typed."""
        return not any(self._text(c) for _n, c in self.rows)

    def picked(self) -> list[int]:
        """Ids of the chosen antibodies in the order of their numbers; empty menus are left out."""
        out = []
        for _n, c in self.rows:
            a = self._find(c)
            if a is None:
                continue
            refusal = L.cannot_order(a)
            if refusal:
                raise L.LabError(refusal)
            if a["id"] in out:
                raise L.LabError(f"Antitelo „{a['name']}” je izabrano dva puta.")
            out.append(a["id"])
        return out

    def set_picked(self, picked: list) -> None:
        """Fills the menus: with ids, or with the antibodies of an order ({antibody_id, name}). One that is no
        longer on the list is shown by its name, so that saving says so instead of leaving it out."""
        self.reset()
        for i, item in enumerate(picked):
            c = self.rows[0][1] if i == 0 else self.add(focus=False)
            if c is None:
                break
            if isinstance(item, dict):
                self._set(c, item.get("antibody_id"), item.get("name") or "")
            else:
                self._set(c, item)


def _antibody_area(grid: "AntibodyGrid") -> QScrollArea:
    """The menus of a block: they go on to the right in columns of AntibodyGrid.ROWS and scroll sideways."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.setWidget(grid)
    area.viewport().setAutoFillBackground(False)     # the colour of the strip shows through
    grid.setAutoFillBackground(False)
    area.setFixedHeight(AntibodyGrid.ROWS * 30 + 18)
    grid.added.connect(lambda w: QTimer.singleShot(0, w, lambda: area.ensureWidgetVisible(w, 12, 0)))
    return area


# ---------------------------------------------------------------- one more block (v0.56)
def num_combo() -> QComboBox:
    """„Broj”: which number of a range case (11123-11128/26) the block is from (schema 22); shown only then."""
    c = QComboBox()
    c.setToolTip("Broj iz raspona kome ovaj kalup pripada")
    c.setMinimumWidth(110)
    return c


def fill_num_combo(combo: QComboBox, numbers: list[str]) -> None:
    """The range's numbers, the choice kept when it is still one of them; the first entry asks for a choice."""
    keep = combo.currentData()
    combo.blockSignals(True)
    combo.clear()
    if numbers:
        combo.addItem("izaberite broj…", "")
        for n in numbers:
            combo.addItem(n, n)
        combo.setCurrentIndex(max(0, combo.findData(keep)) if keep else 0)
    combo.blockSignals(False)


class BlockSection(QFrame):
    """„Dodaj kalup”: one more block of the same immunohistochemistry sending – its Kalup field, its own antibody
    menus and „Ukloni kalup”, which takes it away again while none of its menus holds an antibody."""
    remove_requested = Signal(QWidget)

    def __init__(self, antibodies: list[dict], parent=None):
        super().__init__(parent)
        self.setObjectName("labBlock")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(6)
        self.block = QLineEdit()
        self.block.setPlaceholderText("npr. B2")
        self.block.setMaximumWidth(130)
        self.block.setToolTip("Broj ovog kalupa; antitela ispod idu na njega")
        self.remove = QToolButton()
        self.remove.setText("Ukloni kalup")
        self.remove.clicked.connect(lambda: self.remove_requested.emit(self))
        self.num_label = QLabel("Broj:")
        self.num = num_combo()
        head.addWidget(self.num_label)
        head.addWidget(self.num)
        head.addWidget(QLabel("Kalup:"))
        head.addWidget(self.block)
        head.addWidget(self.remove)
        head.addStretch(1)
        lay.addLayout(head)
        self.grid = AntibodyGrid()
        self.grid.set_antibodies(antibodies)
        self.area = _antibody_area(self.grid)
        lay.addWidget(self.area)
        self.grid.changed.connect(self._update)
        self._update()

    def set_numbers(self, numbers: list[str]) -> None:
        fill_num_combo(self.num, numbers)
        for w in (self.num_label, self.num):
            w.setVisible(bool(numbers))

    def _update(self) -> None:
        free = self.grid.empty()
        self.remove.setEnabled(free)
        self.remove.setToolTip("Uklanja ovaj kalup iz slanja" if free else
                               "Kalup se uklanja dok nema nijedno antitelo – prvo obrišite njegova antitela")


# ---------------------------------------------------------------- the strip under the toolbar
class LabOrderPanel(QFrame):
    """„Dodatna obrada materijala”. `win` is the reporting window: it gives the open case (lab_case), the
    signed-in user, the database and the settings."""
    orders_changed = Signal()

    def __init__(self, win):
        super().__init__(win)
        self.win, self.db, self.user = win, win.db, win.user
        self.desk = LabDesk(win)
        self.case_id: int | None = None
        self.orders: list[dict] = []
        self.qc: dict = {}                          # 3b: (order id, 0) → the control of a Histolab special stain
        self.editing: dict | None = None             # the proposal that is being changed
        self.extra: list[BlockSection] = []          # v0.56: the blocks added with „Dodaj kalup”
        self._stamp = None
        self._day = None                             # the day the menus were last read for
        self.proposes = not (self.user is None or self.user.can("lab_order"))
        self.setObjectName("labStrip")
        self._build()
        self._load_services()
        self._service_changed()
        if hasattr(win, "f_case"):                   # a range typed or corrected: its numbers in „Broj”
            win.f_case.textChanged.connect(lambda *_: self._numbers_changed())
        self._timer = QTimer(self, interval=_refresh_ms(self.db))
        self._timer.timeout.connect(dbguard.unless_away(self.refresh))   # H1: not while the server is away
        self._timer.start()

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 3, 8, 5)
        outer.setSpacing(3)
        head = QHBoxLayout()
        self.toggle = QToolButton()
        self.toggle.setObjectName("labToggle")
        self.toggle.setText("Dodatna obrada materijala")
        self.toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.toggle.setCheckable(True)
        self.toggle.setToolTip("Naručivanje dodatnih analiza od laboratorije i praćenje njihovog stanja. "
                               "Klik skuplja ili širi traku.")
        self.toggle.setChecked(self.win.settings.value("lab_strip_open", "1") != "0")
        self.toggle.toggled.connect(self._toggled)
        self.summary = QLabel()
        self.summary.setObjectName("hint")
        head.addWidget(self.toggle)
        head.addWidget(self.summary, 1)
        outer.addLayout(head)

        self.body = QWidget()
        bl = QHBoxLayout(self.body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(10)
        left = QVBoxLayout()
        left.setSpacing(4)
        row = QHBoxLayout()
        self.service = QComboBox()
        self.service.setMinimumWidth(340)
        self.service.setMaxVisibleItems(30)
        self.service.setToolTip("Sve analize koje laboratorije nude. Ime laboratorije ispred analize kaže kome "
                                "narudžbenica ide.")
        self.service.currentIndexChanged.connect(self._service_changed)
        self.num_label = QLabel("Broj:")              # schema 22: a range case – the number the block is from
        self.num = num_combo()
        self.block_label = QLabel("Kalup:")
        self.block = QLineEdit()
        self.block.setPlaceholderText("npr. A3")
        self.block.setMaximumWidth(130)
        self.block.setToolTip("Broj kalupa, ili više njih (npr. A1, A2)")
        self.levels_label = QLabel("Broj nivoa:")
        self.levels = QSpinBox()
        self.levels.setRange(1, L.MAX_LEVELS)
        self.levels.setValue(3)
        self.reserve_label = QLabel("Rezerva slučaja:")
        self.reserve = QLineEdit()
        self.reserve.setPlaceholderText("nnnn/yy")
        self.reserve.setMaximumWidth(130)
        self.hitno = hitno_ui.checkbox()            # schema 21: urgent – red HITNO, on top of every list
        self.hitno.setVisible(hitno_ui.may_set(self.user))       # Bojan: only a pathologist marks it
        self.send_btn = QPushButton()
        self.send_btn.setObjectName("labSend")
        self.send_btn.clicked.connect(self.send)
        self.back_btn = QPushButton("Odustani")
        self.back_btn.clicked.connect(self.stop_editing)
        self.back_btn.hide()
        for w in (self.service, self.num_label, self.num, self.block_label, self.block, self.levels_label,
                  self.levels, self.reserve_label,
                  self.reserve, self.hitno, self.send_btn, self.back_btn):
            row.addWidget(w)
        row.addStretch(1)
        left.addLayout(row)
        self.sendout_row = QWidget()                 # what a send-out asks for besides the block
        sr = QHBoxLayout(self.sendout_row)
        sr.setContentsMargins(0, 0, 0, 0)
        self.send_blocks = QCheckBox("kalup(i)")
        self.send_slides = QCheckBox("pločice")
        self.request = QComboBox()
        self.request.setToolTip("Analiza koja se traži od spoljne laboratorije: izaberite sa spiska laboratorije ili "
                                "upišite")
        self.dest = QComboBox()
        self.dest.setToolTip("Kome se materijal šalje: izaberite sa spiska laboratorije ili upišite. Može da ostane "
                             "prazno – tada odredište upisuje laboratorija kada materijal pošalje.")
        for combo, width, hint in ((self.request, 200, "npr. EGFR"), (self.dest, 260, "ako znate; inače laboratorija")):
            combo.setEditable(True)
            combo.setInsertPolicy(QComboBox.NoInsert)
            combo.setMinimumWidth(width)
            combo.lineEdit().setMaxLength(L.MAX_SENDOUT_TEXT)
            combo.lineEdit().setPlaceholderText(hint)
        for w in (QLabel("Šalje se:"), self.send_blocks, self.send_slides, QLabel("Tražena analiza:"), self.request,
                  QLabel("Odredište:"), self.dest):
            sr.addWidget(w)
        sr.addStretch(1)
        left.addWidget(self.sendout_row)
        self.grid = AntibodyGrid()
        self.grid_area = QScrollArea()
        self.grid_area.setWidgetResizable(True)
        self.grid_area.setFrameShape(QFrame.NoFrame)
        self.grid_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.grid_area.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self.grid_area.setWidget(self.grid)
        self.grid.added.connect(self._show_new_menu)
        left.addWidget(self.grid_area)
        # v0.56: more blocks of the same case, each with its own antibodies; two show, the rest scroll
        self.blocks_area = QScrollArea()
        self.blocks_area.setWidgetResizable(True)
        self.blocks_area.setFrameShape(QFrame.NoFrame)
        self.blocks_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.blocks_inner = QWidget()
        self.blocks_lay = QVBoxLayout(self.blocks_inner)
        self.blocks_lay.setContentsMargins(0, 0, 0, 0)
        self.blocks_lay.setSpacing(2)
        self.blocks_lay.addStretch(1)
        self.blocks_area.setWidget(self.blocks_inner)
        self.blocks_inner.setAutoFillBackground(False)  # after setWidget, which turns it on
        self.blocks_area.viewport().setAutoFillBackground(False)
        self.blocks_area.hide()
        left.addWidget(self.blocks_area)
        self.add_block_btn = QPushButton("Dodaj kalup")
        self.add_block_btn.setObjectName("labSmall")
        self.add_block_btn.setToolTip("Još jedan kalup ovog slučaja, sa svojim antitelima. Svaki kalup ide u "
                                      "laboratoriju kao posebna narudžbenica, a šalju se zajedno.")
        self.add_block_btn.clicked.connect(lambda _=False: self.add_block())
        add_row = QHBoxLayout()
        add_row.setContentsMargins(0, 0, 0, 0)
        add_row.addWidget(self.add_block_btn)
        add_row.addStretch(1)
        left.addLayout(add_row)
        self.note = QLabel()
        self.note.setObjectName("hint")
        self.note.setWordWrap(True)
        left.addWidget(self.note)
        left.addStretch(1)
        bl.addLayout(left, 3)

        track = QFrame()
        track.setObjectName("labTrack")
        tl = QVBoxLayout(track)
        tl.setContentsMargins(8, 4, 8, 4)
        tl.setSpacing(2)
        th = QHBoxLayout()
        th.addWidget(QLabel("<b>Narudžbenice ovog slučaja</b>"))
        th.addStretch(1)
        self.ihc_btn = QPushButton("Imunohistohemija – dodatak…")
        self.ihc_btn.setObjectName("labSmall")
        self.ihc_btn.setToolTip("Izveštaj je potpisan: rezultati antitela iz narudžbenica završenih posle potpisa idu "
                                "kao dodatak")
        self.ihc_btn.clicked.connect(lambda _=False: self.edit_ihc())
        self.ihc_btn.hide()
        th.addWidget(self.ihc_btn)
        self.section_btn = QPushButton("Spoljne laboratorije u nalazu…")
        self.section_btn.setObjectName("labSmall")
        self.section_btn.setToolTip("Odeljak „Rezultati spoljnih laboratorija” ovog nalaza: izmena ili uklanjanje")
        self.section_btn.clicked.connect(lambda _=False: self.edit_section())
        self.section_btn.hide()
        th.addWidget(self.section_btn)
        tl.addLayout(th)
        self.track_area = QScrollArea()
        self.track_area.setWidgetResizable(True)
        self.track_area.setFrameShape(QFrame.NoFrame)
        self.track_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.track_area.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self.track_inner = QWidget()
        self.track_lay = QVBoxLayout(self.track_inner)
        self.track_lay.setContentsMargins(0, 0, 0, 0)
        self.track_lay.setSpacing(4)
        self.track_area.setWidget(self.track_inner)
        self.track_area.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)   # as tall as its orders, see _fill_track
        tl.addWidget(self.track_area, 1)
        bl.addWidget(track, 2)
        outer.addWidget(self.body)
        self._show_body(self.toggle.isChecked())

    # ------------------------------------------------------------------ the form
    def _show_new_menu(self, widget):
        QTimer.singleShot(0, self, lambda: self.grid_area.ensureWidgetVisible(widget, 12, 0))

    def _show_body(self, on: bool):
        self.toggle.setArrowType(Qt.DownArrow if on else Qt.RightArrow)
        self.body.setVisible(on)

    def _toggled(self, on: bool):
        self._show_body(on)
        self.win.settings.setValue("lab_strip_open", "1" if on else "0")

    def _load_services(self):
        """The menu of analyses, Imunolab first; the laboratory's name tells where the order goes."""
        try:
            services = self.db.lab.services()
        except dbguard.errors():  # B1 (only the database): the share is away for a moment: the old menu stays
            return
        if services == [d for d in (self.service.itemData(i) for i in range(self.service.count())) if d]:
            return
        keep = (self.service.currentData() or {}).get("id")
        self.service.blockSignals(True)
        self.service.clear()
        self.service.addItem("— izaberite analizu —", None)
        last = None
        for s in services:
            if last is not None and s["lab"] != last:
                self.service.insertSeparator(self.service.count())
            last = s["lab"]
            self.service.addItem(L.service_label(s), s)
        i = next((i for i in range(self.service.count()) if (self.service.itemData(i) or {}).get("id") == keep), 0)
        self.service.setCurrentIndex(i)
        self.service.blockSignals(False)

    def _load_antibodies(self):
        try:
            antibodies = self.db.lab.antibodies()
        except dbguard.errors():  # B1: only the database; a fault of the program reaches the error hook
            return
        for grid in [self.grid] + [b.grid for b in self.extra]:
            grid.set_antibodies(antibodies)

    # ------------------------------------------------------------------ more blocks (v0.56)
    def _blocks_allowed(self) -> bool:
        s = self.service.currentData()
        return bool(s and s["kind"] == "antibodies" and self.editing is None
                    and ui_visible(self.user, "lab_blocks"))

    def add_block(self) -> BlockSection | None:
        """„Dodaj kalup”: one more block of this case with its own antibody menus."""
        if not self._blocks_allowed():
            return None
        section = BlockSection(self.grid.items, self.blocks_inner)
        section.set_numbers(self.numbers())
        section.remove_requested.connect(self.remove_block)
        self.blocks_lay.insertWidget(self.blocks_lay.count() - 1, section)
        self.extra.append(section)
        self._place_blocks()
        section.block.setFocus()
        QTimer.singleShot(0, section, lambda: self.blocks_area.ensureWidgetVisible(section, 0, 12))
        return section

    def remove_block(self, section) -> None:
        """„Ukloni kalup”: only while the block has no antibody (the button says so)."""
        if section not in self.extra or not section.grid.empty():
            return
        self.extra.remove(section)
        self.blocks_lay.removeWidget(section)
        section.setParent(None)
        section.deleteLater()
        self._place_blocks()

    def _clear_blocks(self) -> None:
        for section in self.extra:
            self.blocks_lay.removeWidget(section)
            section.setParent(None)
            section.deleteLater()
        self.extra = []
        self._place_blocks()

    def _place_blocks(self) -> None:
        allowed = self._blocks_allowed()
        self.add_block_btn.setVisible(allowed)
        shown = allowed and bool(self.extra)
        self.blocks_area.setVisible(shown)
        if shown:
            one = self.extra[0].sizeHint().height() + self.blocks_lay.spacing()
            self.blocks_area.setFixedHeight(min(len(self.extra), 2) * one + 4)

    def _parts(self) -> list[tuple[str, list[int]]]:
        """The first block and every block added, each with its chosen antibodies – [(block, ids), …]. A menu
        that holds no antibody of the list, or one chosen twice, is refused with the block it is in."""
        parts = [(self.block.text(), self.grid.picked())]
        for i, section in enumerate(self.extra, 2):     # (their numbers: _part_nums)
            try:
                parts.append((section.block.text(), section.grid.picked()))
            except L.LabError as e:
                name = " ".join(section.block.text().split()) or f"br. {i}"
                raise L.LabError(f"Kalup {name}: {e}") from None
        return parts

    def numbers(self) -> list[str]:
        """The numbers of the open case when it is a range (11123-11128/26); [] for one number."""
        return L.range_numbers(self.win.f_case.text()) if hasattr(self.win, "f_case") else []

    def _numbers_changed(self) -> None:
        nums = self.numbers()
        fill_num_combo(self.num, nums)
        for section in self.extra:
            section.set_numbers(nums)
        self._service_changed()

    def _num_of(self, combo: QComboBox) -> str:
        return (combo.currentData() or "") if self.numbers() else ""

    def _part_nums(self) -> list[str]:
        """The number of a range case of the first block and of every block added (schema 22)."""
        return [self._num_of(self.num)] + [self._num_of(section.num) for section in self.extra]

    def _service_changed(self, _i=None):
        s = self.service.currentData()
        kind = s["kind"] if s else None
        block = kind in ("plain", "antibodies", "levels", "sendout")
        for w in (self.block_label, self.block):
            w.setVisible(block)
        _block_word(self.block_label, self.block, s)          # „Razmaz” for an analysis of the cytology bench
        nums = self.numbers()
        if self.num.count() != (len(nums) + 1 if nums else 0):
            fill_num_combo(self.num, nums)
        for w in (self.num_label, self.num):           # every order of a range case names its number
            w.setVisible(bool(nums) and kind is not None)
        self.sendout_row.setVisible(kind == "sendout")
        if kind == "sendout":
            self._load_sendout_lists()
        for w in (self.levels_label, self.levels):
            w.setVisible(kind == "levels")
        for w in (self.reserve_label, self.reserve):
            w.setVisible(kind == "reserve")
        if kind == "reserve" and not self.reserve.text().strip() and self.editing is None:
            self.reserve.setText(self.win.f_case.text().strip())      # usually the reserve of this very case
        self.grid_area.setVisible(kind == "antibodies")
        if kind == "antibodies":
            self._load_antibodies()
            rows = min(AntibodyGrid.ROWS, 4)
            self.grid_area.setFixedHeight(rows * 30 + 18)
        self._place_blocks()
        if self.editing is not None:
            self.send_btn.setText("Sačuvaj izmenu predloga")
        else:
            self.send_btn.setText("Predloži patologu" if self.proposes else "Pošalji")
        self.send_btn.setEnabled(s is not None)
        self.send_btn.setToolTip(
            "" if s is None else
            "Predlog vidi patolog slučaja. Laboratorija ga dobija kada ga patolog potvrdi." if self.proposes else
            f"Narudžbenica ide u {L.LABS[s['lab']]}. Pre slanja birate: samo elektronski ili i na štampač laboratorije.")
        self.note.setText(
            "Antitelo koje nije dostupno je sivo u spisku, „(pri kraju)” znači da reagensa ima još malo, a antitelo "
            "kome je istekao rok može da se naruči uz upozorenje. Kucanjem se spisak sužava, a „+” dodaje sledeće "
            "antitelo." + (" „Dodaj kalup” dodaje još jedan kalup ovog slučaja sa njegovim antitelima."
                           if self._blocks_allowed() else "") if kind == "antibodies" else
            "Dubine su na po 50 µm." if kind == "levels" else
            f"Materijal šalje {L.LABS[s['lab']]} i upisuje kada je poslat i kada je rezultat stigao. Rezultat "
            "zatim vidite ovde i prenosite ga u nalaz." if kind == "sendout" else "")
        self.note.setVisible(bool(self.note.text()))

    def _load_sendout_lists(self):
        """The two lists of the laboratory the send-out goes through; what is typed in the fields stays."""
        s = self.service.currentData()
        if not s or s["kind"] != "sendout":
            return
        try:
            items = self.db.lab.sendout_items(s["lab"])
        except dbguard.errors():  # B1 (only the database): the share is away for a moment: the old lists stay
            return
        for combo, kind in ((self.request, "request"), (self.dest, "dest")):
            names = [i["name"] for i in items if i["kind"] == kind]
            if names == [combo.itemText(i) for i in range(combo.count())]:
                continue
            text = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(names)
            combo.setCurrentIndex(-1)
            combo.setEditText(text)
            combo.blockSignals(False)

    def _material(self) -> str:
        blocks, slides = self.send_blocks.isChecked(), self.send_slides.isChecked()
        return "both" if blocks and slides else "blocks" if blocks else "slides" if slides else ""

    def _fields(self, s: dict) -> dict:
        kind = s["kind"]
        fields = {"block": self.block.text() if kind != "reserve" else "", "num": self._num_of(self.num),
                  "antibodies": self.grid.picked() if kind == "antibodies" else (),
                  "levels": self.levels.value() if kind == "levels" else None,
                  "reserve": self.reserve.text() if kind == "reserve" else ""}
        if kind == "sendout":
            fields.update(dest=self.dest.currentText(), material=self._material(),
                          request=self.request.currentText())
        return fields

    def reset_form(self):
        was_editing, self.editing = self.editing is not None, None
        self.back_btn.hide()
        self.service.setEnabled(True)
        self.block.clear()
        self.num.setCurrentIndex(0)
        self.reserve.clear()
        self.levels.setValue(3)
        self.hitno.setChecked(False)
        self.grid.reset()
        self._clear_blocks()
        for box in (self.send_blocks, self.send_slides):
            box.setChecked(False)
        for combo in (self.request, self.dest):
            combo.setCurrentIndex(-1)
            combo.setEditText("")
        self.service.setCurrentIndex(0)
        self._service_changed()
        if was_editing:
            self._fill_track()                       # the proposal's row gets its buttons back

    def _summary(self, s: dict, fields: dict, case_number: str) -> str:
        """The order as it is about to go, for the question at sending."""
        names = {a["id"]: a["name"] for a in self.grid.items}
        tidy = lambda v: " ".join((v or "").split())      # noqa: E731
        order = {"service": s["name"], "kind": s["kind"], "levels": fields.get("levels"),
                 "reserve": fields.get("reserve", ""),
                 "antibodies": [{"n": i, "name": names.get(a, "?")} for i, a in enumerate(fields["antibodies"], 1)],
                 "request": tidy(fields.get("request")), "material": fields.get("material"),
                 "dest": tidy(fields.get("dest"))}
        text = order_summary(case_number, L.analysis_text(order), tidy(fields["block"]),
                             L.sendout_text(order) if s["kind"] == "sendout" else "", fields.get("num") or "")
        return f"{H.BADGE}\n{text}" if self.hitno.isChecked() else text

    # ------------------------------------------------------------------ sending
    def send(self):
        s = self.service.currentData()
        if not s:
            return
        if self.extra and self._blocks_allowed():
            self._send_blocks(s)
            return
        try:
            fields = self._fields(s)
        except L.LabError as e:                      # e.g. text in a menu that is not an antibody of the list
            self.desk.warn(str(e))
            return
        if not self.desk.run(self.db.lab.check, s["id"], case_number=self.win.f_case.text(), **fields)[0]:
            self._reload_lists()                     # an antibody ran out or left the list a moment ago
            return
        expired = self.desk.expired(fields["antibodies"] or [])
        if expired is None or not ask_expired(self.win, expired):
            return
        if self.editing is not None:
            done = self.desk.run(self.db.lab.update_proposal, self.editing["id"], self.user,
                                 expected_rev=self.editing.get("rev"), hitno=self.hitno.isChecked(), **fields)[0]
            if done:
                self.desk.say("Predlog je izmenjen.")
            self.reset_form()
            self.reload(force=True)
            return
        info = self.win.lab_case()                   # saves a new or changed case first
        if info is None:
            return
        if self.proposes and not info["pathologist_user"]:
            self.desk.warn("Izaberite patologa u polju „Patolog” i sačuvajte slučaj. Predlog potvrđuje patolog "
                           "kome je slučaj dodeljen.")
            return
        choice = "electronic" if self.proposes else self.desk.choice(
            s["lab"], self._summary(s, fields, info["case_number"]))
        if choice is None:
            return
        done, oid = self.desk.run(
            self.db.lab.create, case_number=info["case_number"], service_id=s["id"], user=self.user,
            case_id=info["case_id"], patient_id=info["patient_id"], organ=info["organ"],
            pathologist=info["pathologist"], pathologist_user=info["pathologist_user"], proposed=self.proposes,
            hitno=self.hitno.isChecked(), **fields)
        if not done:
            self._reload_lists()
            return
        printed = choice == "print" and self.desk.print(oid)
        if self.proposes:
            self.desk.say(f"Predlog čeka potvrdu patologa ({info['pathologist'] or 'patolog slučaja'}).")
        else:
            self.desk.say(f"Narudžbenica je poslata u {L.LABS[s['lab']]}" + (" i odštampana." if printed else "."))
        self.case_id = info["case_id"]
        self.reset_form()
        self.reload(force=True)

    def _send_blocks(self, s: dict):
        """v0.56: immunohistochemistry for several blocks at once – one check, one notice about expired
        antibodies, one question how to send, then one order per block, written together."""
        try:
            parts = self._parts()
        except L.LabError as e:
            self.desk.warn(str(e))
            return
        nums = self._part_nums()
        if not self.desk.run(self.db.lab.check_many, s["id"], parts, case_number=self.win.f_case.text(),
                             nums=nums)[0]:
            self._reload_lists()
            return
        ids = list(dict.fromkeys(a for _b, picked in parts for a in picked))
        expired = self.desk.expired(ids)
        if expired is None or not ask_expired(self.win, expired):
            return
        info = self.win.lab_case()
        if info is None:
            return
        if self.proposes and not info["pathologist_user"]:
            self.desk.warn("Izaberite patologa u polju „Patolog” i sačuvajte slučaj. Predlog potvrđuje patolog "
                           "kome je slučaj dodeljen.")
            return
        blocks = [" ".join(b.split()) for b, _p in parts]
        what = "\n".join(self._summary(s, {"block": b, "antibodies": p, "num": n}, info["case_number"])
                         for (b, p), n in zip(parts, nums))
        choice = "electronic" if self.proposes else self.desk.choice(
            s["lab"], f"Kalupa: {len(parts)}, svaki ide kao posebna narudžbenica.\n{what}")
        # (each summary line already starts with HITNO when the box is ticked)
        if choice is None:
            return
        done, oids = self.desk.run(
            self.db.lab.create_many, case_number=info["case_number"], service_id=s["id"], user=self.user,
            parts=parts, case_id=info["case_id"], patient_id=info["patient_id"], organ=info["organ"],
            pathologist=info["pathologist"], pathologist_user=info["pathologist_user"], proposed=self.proposes,
            hitno=self.hitno.isChecked(), nums=nums)
        if not done:
            self._reload_lists()
            return
        printed = choice == "print" and all([self.desk.print(oid) for oid in oids])   # every one is printed
        if self.proposes:
            self.desk.say(f"Predlozi za kalupe {', '.join(blocks)} čekaju potvrdu patologa "
                          f"({info['pathologist'] or 'patolog slučaja'}).")
        else:
            self.desk.say(f"Narudžbenice za kalupe {', '.join(blocks)} su poslate u {L.LABS[s['lab']]}"
                          + (" i odštampane." if printed else "."))
        self.case_id = info["case_id"]
        self.reset_form()
        self.reload(force=True)

    def edit(self, order: dict):
        """A proposal back in the form: its maker or the pathologist changes it before it is confirmed."""
        i = next((i for i in range(self.service.count())
                  if (self.service.itemData(i) or {}).get("id") == order["service_id"]), -1)
        if i < 0:
            self.desk.warn("Ova analiza više nije u ponudi laboratorije. Predlog odbijte ili povucite.")
            return
        if not self.toggle.isChecked():
            self.toggle.setChecked(True)
        self._clear_blocks()                         # a proposal is one block: it is changed on its own
        self.editing = order
        self.service.setCurrentIndex(i)
        self.service.setEnabled(False)
        self.block.setText(order.get("block") or "")
        fill_num_combo(self.num, self.numbers())
        self.num.setCurrentIndex(max(0, self.num.findData(order.get("num") or "")))
        self.levels.setValue(order.get("levels") or 3)
        self.reserve.setText(order.get("reserve") or "")
        self.hitno.setChecked(H.is_on(order))
        self._service_changed()
        if order["kind"] == "antibodies":
            self.grid.set_picked(order.get("antibodies") or [])
        elif order["kind"] == "sendout":
            self.send_blocks.setChecked(order.get("material") in ("blocks", "both"))
            self.send_slides.setChecked(order.get("material") in ("slides", "both"))
            self.request.setEditText(order.get("request") or "")
            self.dest.setEditText(order.get("dest") or "")
        self.back_btn.show()
        self._fill_track()                           # the row of this proposal waits without its buttons

    def stop_editing(self):
        self.reset_form()

    # ------------------------------------------------------------------ the orders of the open case
    def set_case(self, case_id: int | None, reset: bool | None = None):
        """The reporting window opened, saved or left a case. reset: clear what is entered in the strip – True
        for another case, False when the same case was only saved (it got its number in the database while an
        order is being sent); None decides by the case id."""
        if reset is None:
            reset = case_id != self.case_id
        self.case_id = case_id
        if reset:
            self.reset_form()
        self.reload(force=True)

    def refresh(self):
        """Every REFRESH_MS: reads again only when something changed in the register."""
        if self.isVisible():
            self.reload()
            if self.take_ihc():                      # e.g. „Izmeni izveštaj”: the table is open for rows again
                self._fill_track()

    def reload(self, force: bool = False):
        try:
            stamp, day = self.db.lab.stamp(), L.today()
            if not force and stamp == self._stamp and day == self._day:
                return
            self.orders = self.db.lab.for_case(self.case_id)
            from .. import ihc_runs                  # 3b: the controls of the special stains of this case
            self.qc = ihc_runs.states(self.db.conn, [o["id"] for o in self.orders
                                                     if o["lab"] == ihc_runs.HISTO and o["kind"] == "plain"])
            # the laboratory may have changed its analyses or antibodies – or a lot expired at midnight
            lists_changed = stamp != self._stamp or day != self._day
            self._stamp, self._day = stamp, day
        except dbguard.errors():  # B1 (only the database): the share is away for a moment: try at the next tick
            return
        if lists_changed:
            self._reload_lists()
        self.take_ihc()
        self._fill_track()
        self.orders_changed.emit()

    def _reload_lists(self):
        """What the laboratory offers now: a new analysis or antibody, one that is out of reagents. What is
        chosen or being typed in the strip stays; an analysis that is no longer offered leaves the menu."""
        before = (self.service.currentData() or {}).get("id")
        self._load_services()
        s = self.service.currentData()
        if (s or {}).get("id") != before:
            if self.editing is not None:              # the analysis of the proposal being changed is gone
                self.reset_form()
                self.desk.warn("Analiza predloga koji ste menjali više nije u ponudi laboratorije, pa izmena nije "
                               "sačuvana. Predlog povucite ili odbijte.")
            else:
                self._service_changed()
                self.desk.say("Analiza koju ste izabrali više nije u ponudi laboratorije.")
        elif s and s["kind"] == "antibodies":
            self._load_antibodies()
        elif s and s["kind"] == "sendout":
            self._load_sendout_lists()

    def _fill_track(self):
        while self.track_lay.count():
            w = self.track_lay.takeAt(0).widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        # a send-out that left the hospital is not „u radu” in the laboratory: it waits for the answer
        states = ["sent" if o["status"] == "working" and o["kind"] == "sendout" else o["status"] for o in self.orders]
        count = {k: states.count(k) for k, _t in STATE_SHORT}
        parts = [f"{count[k]} {t}" for k, t in STATE_SHORT if count[k]]
        self.section_btn.setVisible(bool(CS.sendout_text(self.win.answers)))
        self.ihc_btn.setVisible(self._ihc_shown())
        refresh_ihc = getattr(self.win, "refresh_ihc", None)     # v0.49: the rows of the report form
        if refresh_ihc is not None:
            refresh_ihc()
        self.summary.setText("Narudžbenice ovog slučaja: " + " · ".join(parts) if parts else "")
        if not self.orders:
            empty = QLabel("Za ovaj slučaj još nema narudžbenica." if self.case_id is not None
                           else "Slučaj još nije sačuvan. Sačuvaće se sam pri slanju prve narudžbenice.")
            empty.setObjectName("hint")
            empty.setWordWrap(True)
            self.track_lay.addWidget(empty)
        for o in self.orders:
            self.track_lay.addWidget(self._order_row(o))
        self.track_lay.addStretch(1)
        # the strip stays low: room for two orders, the rest scrolls (more show while antibodies are chosen).
        # A send-out says more (what goes where, and then its result), so its row counts as two.
        units = sum(2 if o["kind"] == "sendout" else 1 for o in self.orders[:2])
        self.track_area.setMinimumHeight(min(units, 3) * 38 if self.orders else 22)

    def _order_row(self, o: dict) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        block = f" · {L.place_text(o, esc)}" if L.place_text(o) else ""
        sendout = o["kind"] == "sendout"
        tail = (f" · {L.sendout_text(o)}" if L.sendout_text(o) else "") if sendout else _antibody_tail(o)
        result = (o.get("result") or "") if sendout and o["status"] == "done" else ""
        expired = L.expired_line(o)
        from .. import ihc_runs                      # 3b: „kontrola nije prošla – ponoviti” and the like
        qc = self.qc.get((o["id"], ihc_runs.STAIN_LINE))
        if qc == ihc_runs.OK or (qc == ihc_runs.PENDING and o["status"] != "done"):
            qc = None
        qc_text = f"Kontrola bojenja: {ihc_runs.STATE_TEXT[qc]}" if qc else ""
        text = QLabel()
        theme.bind_html(text, lambda t: (
            f"{esc(L.LABS.get(o['lab'], o['lab']))} · <b>{esc(L.analysis_text(o, antibodies=False))}</b>"
            f"{block}{esc(tail)}"
            + (f"<br><span style='color:{t[EXPIRED_TONE]}'>{esc(expired)}</span>" if expired else "")
            + (f"<br><span style='color:{t[EXPIRED_TONE]}'>{esc(qc_text)}</span>" if qc_text else "")
            + f"<br><span style='color:{t[STATE_TONE.get(o['status'], 'text')]}'>"
            f"{esc(L.state_text(o))}</span>" + (f"<br>{esc(short_text(result))}" if result else "")))
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        text.setToolTip(L.analysis_text(o) + (f"\n{L.expired_line(o)}" if o.get("expired") else "")
                        + (f"\n\n{result}" if result else ""))
        if H.is_on(o):                               # schema 21: the red mark before the text
            h.addWidget(hitno_ui.badge(), 0, Qt.AlignTop)
        h.addWidget(text, 1)
        if hitno_ui.may_switch(self.db.lab, self.user, o):
            # „Označi kao hitno” / „Ukloni oznaku hitno”: a right click on the row (a pathologist, the administrator)
            for target in (w, text):
                target.setContextMenuPolicy(Qt.CustomContextMenu)
                target.customContextMenuRequested.connect(
                    lambda pos, order=o, at=target: self._hitno_menu(order, at.mapToGlobal(pos)))

        def button(label, slot, tip=""):
            b = QPushButton(label)
            b.setObjectName("labSmall")
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, order=o: slot(order))
            h.addWidget(b, 0, Qt.AlignTop)

        u = self.user
        if self.editing is not None and o["id"] == self.editing["id"]:
            # no „Potvrdi i pošalji” beside a change that is not saved yet: it would send the old version
            note = QLabel("u izmeni – sačuvajte je ili odustanite")
            note.setObjectName("hint")
            h.addWidget(note, 0, Qt.AlignTop)
        elif o["status"] == "proposed":
            if u is None or u.can("lab_order"):
                button("Potvrdi i pošalji", self._confirm, "Predlog ide laboratoriji kao vaša narudžbenica")
                button("Izmeni", self.edit)
                button("Odbij", self._reject)
            elif u.username == o.get("proposed_by"):
                button("Izmeni", self.edit)
                button("Povuci", self._cancel, "Povlačite svoj predlog")
        elif o["status"] == "ordered" and L.may_cancel(u, o):
            button("Otkaži", self._cancel, "Dok laboratorija nije preuzela karticu")
        elif sendout and o["status"] == "working" and self._records(o):
            button("Rezultat stigao…", self._result,
                   "Odgovor spoljne laboratorije je stigao: upisujete datum i rezultat ukratko")
        elif result:
            if self._stale(o):
                mark = QLabel(STALE)
                mark.setObjectName("labStale")
                mark.setToolTip(STALE_SIGNED if self.win.status == "final" else STALE_DRAFT)
                h.addWidget(mark, 0, Qt.AlignTop)
            button("U nalaz…", self._to_report, "Rezultat ide u nalaz: u odeljak „Rezultati spoljnih laboratorija”, "
                                                "a kod potpisanog izveštaja kao dodatak")
            if self._records(o):
                button("Ispravi…", self._correct, "Ako su rezultat ili datum pogrešno upisani")
        return w

    def _hitno_menu(self, o: dict, where) -> None:
        menu = QMenu(self)
        menu.addAction(H.UNSET_TEXT if H.is_on(o) else H.SET_TEXT, lambda: self._switch_hitno(o))
        menu.exec(where)

    def _switch_hitno(self, o: dict) -> None:
        if self.desk.switch_hitno(o):
            self.reload(force=True)

    def _records(self, o: dict) -> bool:
        """Whether the signed-in doctor writes down the result of this send-out (the pathologist of the case)."""
        try:
            return self.db.lab.records_result(self.user, o)
        except dbguard.errors():  # B1 (only the database): the share is away for a moment: the next refresh asks again
            return False

    def _stale(self, o: dict) -> bool:
        """Whether the open report still says what this send-out's result read before it was corrected. In a
        report that is not signed the earlier line has to leave the section; a signed report keeps what it says,
        so there it is enough that the result as it reads now came after it (an addendum)."""
        if o.get("kind") != "sendout" or o.get("status") != "done" or not o.get("corrected_at"):
            return False
        try:
            win, earlier = self.win, L.earlier_report_lines(o)
            whole = win.report_text()
            if not any(CS.holds(whole, line) for line in earlier):
                return False
            if not CS.holds(whole, L.sendout_report_line(o)):
                return True
            section = CS.sendout_text(win.answers) if win.status != "final" else ""
            return any(CS.holds(section, line) for line in earlier)
        except dbguard.errors():  # B1 (only the database): the report cannot be read now: no mark rather than a wrong one
            return False

    def _result(self, o: dict):
        self._after(self.desk.result(o))

    def _correct(self, o: dict):
        before = L.sendout_report_line(o)            # the line „U nalaz…” has offered until now
        done = self.desk.result(o, correcting=True)
        self._after(done)
        try:
            carried = done and CS.holds(self.win.report_text(), before)
        except dbguard.errors():  # B1 (only the database): the report cannot be read now: nothing to compare with
            carried = False
        if carried:                                  # a report never follows the register by itself
            QMessageBox.information(self.win, "Ispravka rezultata", CORRECTED_SIGNED if self.win.status == "final"
                                    else CORRECTED_DRAFT)

    # ------------------------------------------------------------------ the result of a send-out in the report
    def _to_report(self, o: dict):
        """„U nalaz…”: the result becomes a line of the section „Rezultati spoljnih laboratorija” of the open
        report – the pathologist sees the section and changes it before it is saved. A signed report is never
        changed: there the line is offered as the text of an addendum."""
        win, line = self.win, L.sendout_report_line(o)
        earlier = L.earlier_report_lines(o)          # what the report may hold of a result corrected since
        if win.status != "final":
            self.edit_section(line, earlier)
            return
        if not win.can("finalize"):
            self.desk.warn(TO_PATHOLOGIST)
            return
        whole = win.report_text()
        if CS.holds(whole, line):
            if QMessageBox.question(win, "U nalaz", "Ovaj rezultat je već u nalazu. Dodati ga ponovo, kao dodatak?"
                                    ) != QMessageBox.Yes:
                return
        elif any(CS.holds(whole, old) for old in earlier):
            line = f"{CORRECTION}\n{line}"           # the signed text stays: the addendum says what it corrects
        win.add_addendum(text=line)
        self._fill_track()

    def edit_section(self, line: str = "", earlier=()):
        """The section „Rezultati spoljnih laboratorija” of the open report as text, with `line` added at its
        end (once: a line that is already there is not repeated). earlier: what that result read before it was
        corrected – such a line gives its place to `line`. Saved empty, the section leaves the report."""
        win = self.win
        if not win.report_editable():
            self.desk.warn(SIGNED if win.status == "final" else READ_ONLY)
            return
        before = CS.sendout_text(win.answers)
        replaced = bool(line) and any(CS.holds(before, old) for old in earlier)
        known = bool(line) and CS.holds(before, line) and not replaced
        d = ReportSectionDialog(CS.with_line(before, line, earlier), win, replaced=replaced, known=known,
                                added=bool(line) and not known and not replaced)
        if d.exec() and d.text() != before:
            win.set_case_section(CS.SENDOUT_KEY, d.text())
            self.desk.say("Odeljak „Rezultati spoljnih laboratorija” je u nalazu. Sačuvajte slučaj (Ctrl+S)."
                          if d.text() else "Odeljak „Rezultati spoljnih laboratorija” je uklonjen iz nalaza. "
                                           "Sačuvajte slučaj (Ctrl+S).")
        self._fill_track()                           # the button of the section and the marks of the rows

    # ------------------------------------------------------------------ immunohistochemistry in the report (v0.49)
    def _addenda(self) -> list[dict] | None:
        """The signed addenda of the case (which orders they reported); None while the database is away."""
        try:
            return self.win.case_addenda()
        except dbguard.errors():  # B1 (only the database): the share is away for a moment
            return None

    def _pending(self) -> list[dict] | None:
        """Finished immunohistochemistry of a signed case that neither the report nor an addendum has reported."""
        value = CS.ihc_value_of(self.win.answers)
        if not IHC.pending_orders(self.orders, value):
            return []                                # no need to read the addenda
        addenda = self._addenda()
        return None if addenda is None else IHC.pending_orders(self.orders, value, addenda)

    def take_ihc(self) -> bool:
        """The rows of the report form follow the orders of the case: an order sent gives its rows, a cancelled
        one takes them away (a v0.38 table of a draft becomes such rows). They show at once; by themselves they
        do not ask for a save. True when the rows changed."""
        win = self.win
        if win.status == "final" or not win.report_editable():
            return False
        old = CS.ihc_value_of(win.answers)
        if old is None and not any(o.get("kind") == "antibodies" for o in self.orders):
            return False
        start = old if IHC.is_v2(old) or old is None else IHC.from_v1(old, self.orders)
        amended = (getattr(win, "case_row", None) or {}).get("version") or 1
        addenda = self._addenda() if amended > 1 else []     # what earlier versions reported by addenda
        value = IHC.synced(start, self.orders, addenda or [])
        if value == old:
            return False
        win.set_case_section(CS.IHC_KEY, value, dirty=False)
        return True

    def _ihc_shown(self) -> bool:
        return self.win.status == "final" and bool(self._pending())

    def edit_ihc(self):
        """„Imunohistohemija – dodatak…” of a signed report: the orders that finished after signing."""
        if self.win.status == "final":
            self._ihc_addendum()

    def _ihc_addendum(self):
        win = self.win
        if not win.can("finalize"):
            self.desk.warn(TO_PATHOLOGIST)
            return
        pending = self._pending()
        if pending is None:
            self.desk.warn(DB_AWAY)
            return
        if not pending:
            self.desk.warn(IHC_NONE_NEW)
            return
        d = IhcAddendumDialog([r for o in pending for r in IHC.order_lines(o)], win)
        if not d.exec():
            return
        value = IHC.value(d.rows())
        text = IHC.addendum_text(value["rows"]) if value else ""
        if not text:
            self.desk.warn(IHC_EMPTY)
            return
        win.add_addendum(text=text, answers={CS.IHC_KEY: value})
        self._fill_track()

    def _after(self, done: bool):
        self.reload(force=True)

    def _confirm(self, o: dict):
        self._after(self.desk.confirm(o))

    def _reject(self, o: dict):
        self._after(self.desk.reject(o))

    def _cancel(self, o: dict):
        self._after(self.desk.cancel(o))


class ReportSectionDialog(QDialog):
    """The section „Rezultati spoljnih laboratorija” of a report that is not signed yet, as plain text. The
    pathologist changes it as he likes; saved empty, the section leaves the report. added: a result was just put
    at the end of the text; known: the result that was asked for is already in it; replaced: the result was
    corrected, and its earlier line in the text gave its place to the new one."""

    def __init__(self, text: str, parent=None, added: bool = False, known: bool = False, replaced: bool = False):
        super().__init__(parent)
        self.setWindowTitle("Rezultati spoljnih laboratorija u nalazu")
        self.resize(760, 380)
        lay = QVBoxLayout(self)
        hint = QLabel(("Raniji tekst ovog rezultata je zamenjen ispravljenim. " if replaced else
                       "Rezultat je dodat na kraj teksta. " if added else
                       "Ovaj rezultat je već u odeljku, pa nije dodat ponovo. " if known else "")
                      + "Tekst ide u nalaz kao odeljak „Rezultati spoljnih laboratorija”, posle odeljaka protokola. "
                        "Menjajte ga po potrebi; prazan tekst uklanja odeljak iz nalaza.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.edit = QPlainTextEdit(text)
        self.edit.setTabChangesFocus(True)
        lay.addWidget(self.edit, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.ok = QPushButton("Sačuvaj u nalaz")
        self.ok.setDefault(True)
        self.ok.clicked.connect(self.accept)
        back = QPushButton("Odustani")
        back.clicked.connect(self.reject)
        row.addWidget(self.ok)
        row.addWidget(back)
        lay.addLayout(row)

    def text(self) -> str:
        return CS.clean_text(self.edit.toPlainText())


def _antibody_tail(o: dict) -> str:
    abs_ = o.get("antibodies") or []
    if not abs_:
        return ""
    names = ", ".join(a["name"] for a in abs_[:6])
    return f": {names}" + (f" … ({len(abs_)})" if len(abs_) > 6 else "")


# ---------------------------------------------------------------- „Laboratorija” in the toolbar
class LabOverviewDialog(PlainDialog):
    """All orders of the signed-in doctor (the administrator: of everyone), the open ones first."""
    COLUMNS = ("PH broj", "ID pacijenta", "Laboratorija", "Analiza", "Kalup", "Stanje", "Naručio", "Hitno")
    HITNO_COLUMN = 7                         # schema 21: shown first (moved in the header), its index stays the last

    def __init__(self, win):
        super().__init__(win)
        self.win, self.db, self.user = win, win.db, win.user
        self.desk = LabDesk(win)
        self.open_case_id: int | None = None
        self._stamp = None
        self._all: list[dict] = []
        self._rows: list[dict] = []
        everyone = self.user is None or self.user.can("see_all")
        self.setWindowTitle("Laboratorija – " + ("sve narudžbenice" if everyone else "moje narudžbenice"))
        self.resize(1100, 520)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.open_only = QCheckBox("Samo otvorene (predlozi, naručeno, u radu)")
        self.open_only.setChecked(True)
        self.open_only.toggled.connect(lambda _v: self.reload(force=True))
        self.filter = QLineEdit(placeholderText="PH broj ili ID pacijenta…")
        self.filter.setClearButtonEnabled(True)
        self.filter.setMaximumWidth(260)
        self.filter.textChanged.connect(lambda _t: self._fill())
        self.count = QLabel()
        top.addWidget(self.open_only)
        top.addWidget(self.filter)
        top.addStretch(1)
        top.addWidget(self.count)
        lay.addLayout(top)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(list(self.COLUMNS))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        hh = self.table.horizontalHeader()
        for c in range(len(self.COLUMNS)):
            hh.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.Stretch)
        hh.moveSection(self.HITNO_COLUMN, 0)
        self.table.itemSelectionChanged.connect(self._selection)
        self.table.doubleClicked.connect(lambda _i: self.open_case())
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.b_open = QPushButton("Otvori slučaj")
        self.b_open.clicked.connect(self.open_case)
        self.b_confirm = QPushButton("Potvrdi i pošalji")
        self.b_confirm.clicked.connect(lambda: self._act(self.desk.confirm))
        self.b_reject = QPushButton("Odbij")
        self.b_reject.clicked.connect(lambda: self._act(self.desk.reject))
        self.b_cancel = QPushButton("Otkaži")
        self.b_cancel.clicked.connect(lambda: self._act(self.desk.cancel))
        self.b_hitno = QPushButton(H.SET_TEXT)      # schema 21: a pathologist or the administrator
        self.b_hitno.setToolTip(H.TIP)
        self.b_hitno.clicked.connect(lambda: self._act(self.desk.switch_hitno))
        for b in (self.b_open, self.b_confirm, self.b_reject, self.b_cancel, self.b_hitno):
            row.addWidget(b)
        for b in (self.b_confirm, self.b_reject):             # v0.45: a resident only proposes
            b.setVisible(ui_visible(self.user, "lab_confirm"))
        self.b_hitno.setVisible(hitno_ui.may_set(self.user))  # schema 21: a pathologist or the administrator
        row.addStretch(1)
        # „Stope pozitivnosti…” (positivity.py): the Administrator and pathologists – the button „Laboratorija” of a
        # pathologist stays one click to this window
        self.b_positivity = QPushButton("Stope pozitivnosti…")
        self.b_positivity.setToolTip("Stope pozitivnosti IHH markera u potpisanim slučajevima (pokazatelj kvaliteta)")
        self.b_positivity.clicked.connect(self._positivity)
        self.b_positivity.setVisible(ui_visible(self.user, "positivity"))
        row.addWidget(self.b_positivity)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.reject)
        row.addWidget(close)
        lay.addLayout(row)
        self._timer = QTimer(self, interval=_refresh_ms(self.db))
        self._timer.timeout.connect(dbguard.unless_away(self.reload))    # H1: not while the server is away
        self._timer.start()
        self.reload(force=True)

    def _positivity(self):
        """„Stope pozitivnosti…” over this window (it is modal, so the new one is too)."""
        from .positivity import PositivityDialog
        PositivityDialog(self.db, self.user, getattr(self.win, "protocols", None), self).exec()

    def reload(self, force: bool = False):
        try:
            stamp = self.db.lab.stamp()
            if not force and stamp == self._stamp:
                return
            self._all = self.db.lab.overview(self.user, self.db._own(self.user, "c."),
                                             open_only=self.open_only.isChecked())
            self._stamp = stamp
        except dbguard.errors():  # B1 (only the database): the share is away for a moment: the next tick reads again
            self.count.setText("Baza trenutno nije dostupna.")
            return
        self._fill()

    def _fill(self):
        """Shows the orders that pass the filter. The order that was selected stays selected; when it is no
        longer in the list nothing is selected – the buttons must never act on a row the user did not choose."""
        q = self.filter.text().strip().casefold()
        keep = (self._selected() or {}).get("id")
        self._rows = [o for o in self._all
                      if not q or q in (o["case_number"] or "").casefold() or q == (o["patient_id"] or "").casefold()]
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)
        self.table.setRowCount(len(self._rows))
        for i, o in enumerate(self._rows):
            cells = (o["case_number"], o["patient_id"] or "", L.LABS.get(o["lab"], o["lab"]),
                     L.analysis_text(o) + (f" · {L.expired_line(o)}" if o.get("expired") else ""),
                     L.block_cell(o), L.state_text(o), o["ordered_name"] or o["proposed_name"] or "", "")
            for j, v in enumerate(cells):
                it = QTableWidgetItem(v)
                if j == self.HITNO_COLUMN:
                    hitno_ui.mark_item(it, H.is_on(o))
                if j == 5:
                    theme.set_item_tone(it, STATE_TONE.get(o["status"], "text"))
                if j == 3:
                    it.setToolTip(v)
                    if o.get("expired"):
                        theme.set_item_tone(it, EXPIRED_TONE)
                if j == 5 and o.get("result"):       # a send-out whose answer is in: the result itself
                    it.setToolTip(o["result"])
                self.table.setItem(i, j, it)
            if o["id"] == keep:
                self.table.selectRow(i)
        self.table.blockSignals(False)
        waiting = sum(1 for o in self._rows if o["status"] == "proposed")
        self.count.setText(f"Narudžbenica: {len(self._rows)}" + (f" · čeka potvrdu: {waiting}" if waiting else ""))
        self._selection()

    def _selected(self) -> dict | None:
        r = self.table.currentRow()
        return self._rows[r] if 0 <= r < len(self._rows) else None

    def _selection(self):
        o = self._selected()
        u = self.user
        proposal = bool(o) and o["status"] == "proposed" and (u is None or u.can("lab_order"))
        self.b_open.setEnabled(bool(o) and o["case_id"] is not None)
        self.b_confirm.setEnabled(proposal)
        self.b_reject.setEnabled(proposal)
        self.b_cancel.setEnabled(bool(o) and L.may_cancel(u, o))
        self.b_hitno.setText(H.UNSET_TEXT if o and H.is_on(o) else H.SET_TEXT)
        self.b_hitno.setEnabled(bool(o) and hitno_ui.may_switch(self.db.lab, u, o))

    def _act(self, action):
        o = self._selected()
        if o is not None:
            action(o)
            self.reload(force=True)

    def open_case(self):
        o = self._selected()
        if o is None or o["case_id"] is None:
            return
        try:
            c = self.db.get(o["case_id"])
        except storage.Errors:
            QMessageBox.information(self, self.windowTitle(), "Baza trenutno nije dostupna. Pokušajte ponovo za "
                                                              "nekoliko trenutaka.")
            return
        if c is None:
            QMessageBox.information(self, self.windowTitle(), "Ovaj slučaj je obrisan.")
            return
        if not sees_case(self.user, c):
            QMessageBox.information(self, self.windowTitle(), "Ovaj slučaj je dodeljen drugom korisniku.")
            return
        self.open_case_id = o["case_id"]
        self.accept()


# ---------------------------------------------------------------- the register (administrator)
class LabRegistryDialog(PlainDialog):
    """The laboratory register for a period: one row per order, as it is exported to Excel."""

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.header: list[str] = []
        self.rows: list[list] = []
        self.antibody_header: list[str] = []         # the second sheet: one row per antibody of an order
        self.antibody_rows: list[list] = []
        self.setWindowTitle("Evidencija laboratorije")
        self.resize(1200, 600)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        today = QDate.currentDate()
        self.d_from = QDateEdit(QDate(today.year(), today.month(), 1))
        self.d_to = QDateEdit(today)
        for d in (self.d_from, self.d_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd.MM.yyyy.")
            d.dateChanged.connect(lambda _d: self.reload())
        self.count = QLabel()
        top.addWidget(QLabel("Naručeno od:"))
        top.addWidget(self.d_from)
        top.addWidget(QLabel("do:"))
        top.addWidget(self.d_to)
        top.addWidget(self.count, 1)
        lay.addLayout(top)
        self.table = QTableWidget(0, 0)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.b_export = QPushButton("Izvezi u Excel…")
        self.b_export.clicked.connect(self.export)
        row.addWidget(self.b_export)
        note = QLabel("Jedan red po narudžbenici. Kolone: slučaj, po jedna za svaku analizu, podaci sa kartica, "
                      "podaci o slanju u spoljnu laboratoriju (odredište, šta je poslato, tražena analiza, datumi i "
                      "rezultat) i na kraju po jedna za svako antitelo. U Excelu je i list „Antitela”: po jedan red "
                      "za svako antitelo narudžbenice, sa klonom i lotom kojim je urađeno.")
        note.setWordWrap(True)
        note.setObjectName("hint")
        row.addWidget(note, 1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.reload()

    def period(self) -> tuple[str, str]:
        return self.d_from.date().toString(Qt.ISODate), self.d_to.date().toString(Qt.ISODate)

    def reload(self):
        try:
            header, rows = self.db.lab.registry(*self.period())
            self.antibody_header, self.antibody_rows = self.db.lab.registry_antibodies(*self.period())
            self.header, self.rows = header, rows
        except dbguard.errors():  # B1 (only the database): the share is away for a moment
            self.count.setText("   Baza trenutno nije dostupna. Promenite period ili otvorite evidenciju ponovo.")
            return
        self.table.setColumnCount(len(self.header))
        self.table.setHorizontalHeaderLabels(self.header)
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            for j, v in enumerate(r):
                self.table.setItem(i, j, QTableWidgetItem(L.cell_text(v)))
        self.table.resizeColumnsToContents()
        self.count.setText(f"   Narudžbenica u periodu: {len(self.rows)}")
        self.b_export.setEnabled(bool(self.rows))

    def export(self, path: str | None = None):
        a, b = self.period()
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "Izvezi evidenciju laboratorije",
                                                  f"evidencija_laboratorije_{a}_{b}.xlsx", "Excel (*.xlsx)")
        if not path:
            return
        if not path.lower().endswith(".xlsx"):
            path += ".xlsx"
        try:
            L.registry_to_xlsx(path, self.header, self.rows,
                               [("Antitela", self.antibody_header, self.antibody_rows, "A2")])
        except Exception as e:  # noqa: BLE001 - e.g. the file is open in Excel
            QMessageBox.warning(self, self.windowTitle(), f"Fajl nije sačuvan: {e}\n\nAko je otvoren u Excelu, "
                                                          "zatvorite ga i pokušajte ponovo.")
            return
        QMessageBox.information(self, self.windowTitle(), f"Sačuvano: {path}\nRedova: {len(self.rows)}."
                                + (f"\nList „Antitela”: {len(self.antibody_rows)}." if self.antibody_rows else ""))


# ---------------------------------------------------------------- the laboratories' printers (administrator)
class LabPrintersDialog(QDialog):
    """Which printer stands in which laboratory. Either a Windows printer – the name Windows shows on the doctors'
    computers, and a computer that knows the printer under another name gets its own setting – or (v0.40.1) a
    network printer given by IP address (or name) and port, which needs nothing installed in Windows."""

    MODES = ("Windows štampač (po nazivu)", "Mrežni štampač (IP adresa i port)")

    @dbguard.opening()
    def __init__(self, db, settings, parent=None):
        super().__init__(parent)
        self.db, self.settings = db, settings
        self.setWindowTitle("Štampači laboratorija")
        lay = QVBoxLayout(self)
        info = QLabel("Kada lekar pri slanju izabere štampu, narudžbenica izlazi na štampaču laboratorije kojoj je "
                      "upućena. Windows štampač: upišite naziv onako kako ga Windows prikazuje na računarima lekara "
                      "(Podešavanja ▸ Štampači i skeneri); mora biti dodat na svakom računaru sa kog se naručuje. "
                      "Mrežni štampač: upišite IP adresu štampača i port (za HP LaserJet obično 9100); ništa ne "
                      "treba dodavati u Windows.")
        info.setWordWrap(True)
        lay.addWidget(info)
        names = installed_printers()
        self.mode: dict[str, QComboBox] = {}
        self.shared: dict[str, QComboBox] = {}
        self.local: dict[str, QComboBox] = {}
        self.host: dict[str, QLineEdit] = {}
        self.port: dict[str, QSpinBox] = {}
        self.problem: dict[str, QLabel] = {}
        self.forms: dict[str, QFormLayout] = {}
        for lab, title in L.LABS.items():
            box = QGroupBox(title)
            form = QFormLayout(box)
            stored = db.setting(PRINTER_KEYS[lab]) or ""
            net = NP.parse(stored)
            mode = QComboBox()
            mode.addItems(list(self.MODES))
            mode.setCurrentIndex(1 if NP.is_network(stored) else 0)
            s = self._combo(names, "" if NP.is_network(stored) else stored, "naziv štampača")
            loc = self._combo(names, settings.value(PRINTER_KEYS[lab], "") if settings is not None else "",
                              "isto kao za sve računare")
            host = QLineEdit(net[0] if net else "")
            host.setPlaceholderText("npr. 10.0.12.34")
            host.setMaxLength(253)
            port = QSpinBox()
            port.setRange(1, 65535)
            port.setValue(net[1] if net else NP.DEFAULT_PORT)
            port.setToolTip("Za HP LaserJet Pro (4003dn, M404dn) port 9100")
            problem = QLabel()
            problem.setObjectName("netProblem")
            theme.set_tone(problem, "alarm")
            problem.setWordWrap(True)
            test = QPushButton("Probna strana")
            test.setToolTip("Štampa probnu stranu na štampaču koji važi za ovaj računar")
            test.clicked.connect(lambda _=False, lab=lab: self.test(lab))
            form.addRow("Način:", mode)
            form.addRow("Za sve računare:", s)
            form.addRow("Samo ovaj računar:", loc)
            form.addRow("IP adresa ili naziv:", host)
            form.addRow("Port:", port)
            form.addRow("", problem)
            form.addRow("", test)
            self.mode[lab], self.shared[lab], self.local[lab] = mode, s, loc
            self.host[lab], self.port[lab], self.problem[lab], self.forms[lab] = host, port, problem, form
            mode.currentIndexChanged.connect(lambda _i, lab=lab: self._mode_changed(lab))
            host.textChanged.connect(lambda _t: self._check())
            lay.addWidget(box)
        hint = QLabel("„Samo ovaj računar” popunite jedino ako se Windows štampač ovde zove drugačije nego na ostalim "
                      "računarima. Podešavanje po računaru se čuva za Windows korisnika koji je sada prijavljen. "
                      "Mrežni štampač važi za sve računare.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        row = QHBoxLayout()
        row.addStretch(1)
        self.ok = QPushButton("Sačuvaj")
        self.ok.setDefault(True)
        self.ok.clicked.connect(self.save)
        cancel = QPushButton("Odustani")
        cancel.clicked.connect(self.reject)
        row.addWidget(self.ok)
        row.addWidget(cancel)
        lay.addLayout(row)
        for lab in L.LABS:
            self._mode_changed(lab)

    @staticmethod
    def _combo(names: list[str], current: str, placeholder: str) -> QComboBox:
        c = QComboBox()
        c.setEditable(True)
        c.setMinimumWidth(360)
        c.addItems(names)
        if current and current not in names:
            c.addItem(current)
        c.setCurrentIndex(c.findText(current) if current else -1)
        if not current:
            c.setEditText("")
        c.lineEdit().setPlaceholderText(placeholder)
        return c

    def network(self, lab: str) -> bool:
        return self.mode[lab].currentIndex() == 1

    def _mode_changed(self, lab: str) -> None:
        net = self.network(lab)
        form = self.forms[lab]
        for w, shown in ((self.shared[lab], not net), (self.local[lab], not net), (self.host[lab], net),
                         (self.port[lab], net)):
            form.setRowVisible(w, shown)
        self._check()

    def host_problem(self, lab: str) -> str:
        """What is wrong with the typed address; '' when it is right or the laboratory has a Windows printer.
        An empty address is allowed: the laboratory then has no printer."""
        if not self.network(lab):
            return ""
        host = self.host[lab].text().strip()
        return NP.host_problem(host) if host else ""

    def _check(self) -> bool:
        ok = True
        for lab in L.LABS:
            p = self.host_problem(lab)
            self.problem[lab].setText(p)
            self.forms[lab].setRowVisible(self.problem[lab], bool(p))
            ok = ok and not p
        self.ok.setEnabled(ok)
        return ok

    def stored(self, lab: str) -> str:
        """What is kept for all computers with what is typed in the dialog now."""
        if self.network(lab):
            host = self.host[lab].text().strip()
            return NP.target(host, self.port[lab].value()) if host and not NP.host_problem(host) else ""
        return self.shared[lab].currentText().strip()

    def name(self, lab: str) -> str:
        """The printer that this computer would use with what is typed in the dialog now."""
        if self.network(lab):
            return self.stored(lab)
        return self.local[lab].currentText().strip() or self.stored(lab)

    def test(self, lab: str):
        if self.host_problem(lab):
            QMessageBox.warning(self, self.windowTitle(), self.host_problem(lab))
            return
        name = self.name(lab)
        if not name:
            QMessageBox.information(self, self.windowTitle(), "Prvo upišite IP adresu štampača." if self.network(lab)
                                    else "Prvo upišite ili izaberite štampač.")
            return
        html = (f"<html><body style='font-family: Segoe UI, Arial; font-size:12pt'><h2>BRPIS – probna strana</h2>"
                f"<p>Laboratorija: <b>{esc(L.LABS[lab])}</b><br>Štampač: <b>{esc(NP.shown(name))}</b>"
                + (" (mrežni, IP adresa i port)" if NP.is_network(name) else "")
                + f"<br>Datum: {date.today():%d.%m.%Y.}</p><p>Na ovaj štampač stižu narudžbenice za dodatnu obradu "
                f"materijala upućene ovoj laboratoriji.</p></body></html>")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            print_html(html, name)
        except Exception as e:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, self.windowTitle(), f"Probna strana nije poslata: {e}")
            return
        QApplication.restoreOverrideCursor()
        QMessageBox.information(self, self.windowTitle(), f"Probna strana je poslata na „{NP.shown(name)}”.")

    @dbguard.guard(text=dbguard.AWAY_SAVE)
    def save(self):
        if not self._check():
            return
        for lab, key in PRINTER_KEYS.items():
            self.db.set_setting(key, self.stored(lab) or None)
            local = "" if self.network(lab) else self.local[lab].currentText().strip()
            if self.settings is not None:
                if local:
                    self.settings.setValue(key, local)
                else:
                    self.settings.remove(key)
        self.accept()
