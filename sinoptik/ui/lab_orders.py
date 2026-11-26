"""The doctor's side of the laboratory orders (v0.34).

LabOrderPanel is the strip „Dodatna obrada materijala” right under the toolbar of the reporting window: the menu
of analyses, what the chosen analysis needs (block, number of levels, the case whose reserve is asked for, the
antibodies numbered 1 to 100) and, on the right, the orders of the open case with their state and predicted time.
A pathologist sends an order; a resident proposes one, and the laboratory gets it when the pathologist confirms.

LabOverviewDialog lists all of one's orders („Laboratorija” in the toolbar), LabRegistryDialog shows the
laboratory register and exports it to Excel, LabPrintersDialog holds the network printers of the laboratories.
"""
from __future__ import annotations

from datetime import date
from html import escape as esc

from PySide6.QtCore import QDate, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QStandardItem, QStandardItemModel, QTextDocument
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QCompleter, QDateEdit, QDialog, QFileDialog,
                               QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpinBox,
                               QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from .. import lab as L
from .. import storage
from ..auth import sees_case
from .lab_window import DB_AWAY, PlainDialog

REFRESH_MS = 20_000
PRINTER_KEYS = {"imuno": "lab_printer_imuno", "histo": "lab_printer_histo"}    # db.setting and QSettings
IN_LAB = {"imuno": "u Imunolabu", "histo": "u Histolabu"}
STATE_COLOR = {"proposed": "#8a4b00", "ordered": "#5c5200", "working": "#1f5fbf", "done": "#1e7b34",
               "impossible": "#b3261e", "rejected": "#b3261e", "cancelled": "#6b7785"}
STATE_SHORT = (("proposed", "čeka potvrdu patologa"), ("ordered", "naručeno"), ("working", "u radu"),
               ("done", "završeno"), ("impossible", "nije moguće"))
STRIP_STYLE = """
QFrame#labStrip { background: #f3f7fd; border: 1px solid #9db7dd; border-radius: 6px; }
QFrame#labTrack { background: #ffffff; border: 1px solid #c8d3e0; border-radius: 4px; }
QToolButton#labToggle { font-weight: 600; color: #1f3a5f; border: none; padding: 1px 2px; }
QPushButton#labSend { font-weight: 600; padding: 3px 14px; }
QPushButton#labSmall { padding: 1px 8px; }
QLabel#labNumberTag { font-weight: 600; color: #1f3a5f; }
"""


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
    """The laboratory's printer as this computer knows it: its own name (if set) wins over the common one."""
    key = PRINTER_KEYS[lab]
    return (settings.value(key, "") if settings is not None else "") or db.setting(key) or ""


def printer_ready(name: str) -> bool:
    if not name:
        return False
    try:
        return not _print_support()[1].printerInfo(name).isNull()
    except L.LabError:
        return False


def print_html(html: str, name: str = "", printer=None) -> None:
    """Prints on the printer `name`; tests pass a prepared QPrinter that writes a PDF file."""
    QPrinter, QPrinterInfo = _print_support()
    if printer is None:
        info = QPrinterInfo.printerInfo(name)
        if info.isNull():
            raise L.LabError(f"Štampač „{name}” nije dodat na ovom računaru.")
        printer = QPrinter(info, QPrinter.HighResolution)
    doc = QTextDocument()
    doc.setDefaultFont(QFont("Segoe UI", 11))
    doc.setHtml(html)
    doc.print_(printer)


def print_order(order: dict, name: str = "", printer=None) -> None:
    print_html(L.order_html(order), name, printer)


def order_summary(case_number: str, analysis: str, block: str = "") -> str:
    """What is about to be sent, confirmed or cancelled – in the question the doctor answers."""
    if len(analysis) > 320:                          # 100 antibodies do not fit a question
        analysis = analysis[:320].rsplit(",", 1)[0] + " …"
    return f"Slučaj {case_number or '?'} · {analysis}" + (f" · kalup {block}" if block else "")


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
            ("Štampač ove laboratorije još nije podešen" if not name else f"Štampač „{name}” nije dodat na ovom računaru")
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

    def print(self, order_id: int) -> bool:
        """The paper order on the printer of the laboratory the order is addressed to."""
        o = self.db.lab.get(order_id)
        if o is None:
            return False
        try:
            print_order(o, printer_name(self.db, self.settings, o["lab"]))
            self.db.lab.mark_printed(order_id, self.user)
            return True
        except Exception as e:  # noqa: BLE001 - the order is already with the laboratory; only the paper is missing
            self.warn(f"Štampa nije uspela: {e}\n\nNarudžbenica je poslata elektronski i laboratorija je vidi na "
                      "tabli.", "Štampa narudžbenice")
            return False

    def confirm(self, order: dict) -> bool:
        """A pathologist confirms a resident's proposal – from then on it is with the laboratory."""
        choice = self.choice(order["lab"], order_summary(order["case_number"], L.analysis_text(order),
                                                         order.get("block") or ""))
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
        what = order_summary(order["case_number"], L.analysis_text(order), order.get("block") or "")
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
        text = order_summary(order["case_number"], L.analysis_text(order), order.get("block") or "")
        if QMessageBox.question(self.win, "Otkaži", f"Otkazati {what}?\n\n{text}") != QMessageBox.Yes:
            return False
        if not self.run(self.db.lab.cancel, order["id"], self.user)[0]:
            return False
        self.say("Otkazano.")
        return True


# ---------------------------------------------------------------- antibodies 1 … 100
class AntibodyGrid(QWidget):
    """Menus numbered 1, 2, 3 … – one antibody each. „+” under the last one adds the next, up to
    MAX_ANTIBODIES. They fill a column of ROWS menus and go on in the next column to the right."""
    ROWS = 4
    # the mark behind a name: „Ki-67 (pri kraju)” can be ordered; the other two are grey and cannot
    SUFFIXES = {"low": " (pri kraju)", "out": " (nije dostupno)", "expired": " (istekao rok)"}
    added = Signal(QWidget)            # a new menu: whoever scrolls the grid shows it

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
            it = QStandardItem(a["name"] + self.SUFFIXES.get(state, ""))
            it.setData(a["id"], Qt.UserRole)
            if state in ("out", "expired"):          # reagents used up or past their date: grey, cannot be chosen
                it.setFlags(Qt.NoItemFlags)
                it.setForeground(QBrush(QColor("#9aa3ad")))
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
        for suffix in self.SUFFIXES.values():
            if text.endswith(suffix):
                return text[:-len(suffix)].rstrip()
        return text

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
        self.lay.addWidget(number, n % self.ROWS, 2 * (n // self.ROWS))
        self.lay.addWidget(c, n % self.ROWS, 2 * (n // self.ROWS) + 1)
        self.rows.append((number, c))
        self._place_tail()
        if focus:
            c.setFocus()
        self.added.emit(self.tail)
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
        self.editing: dict | None = None             # the proposal that is being changed
        self._stamp = None
        self._day = None                             # the day the menus were last read for
        self.proposes = not (self.user is None or self.user.can("lab_order"))
        self.setObjectName("labStrip")
        self.setStyleSheet(STRIP_STYLE)
        self._build()
        self._load_services()
        self._service_changed()
        self._timer = QTimer(self, interval=REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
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
        self.send_btn = QPushButton()
        self.send_btn.setObjectName("labSend")
        self.send_btn.clicked.connect(self.send)
        self.back_btn = QPushButton("Odustani")
        self.back_btn.clicked.connect(self.stop_editing)
        self.back_btn.hide()
        for w in (self.service, self.block_label, self.block, self.levels_label, self.levels, self.reserve_label,
                  self.reserve, self.send_btn, self.back_btn):
            row.addWidget(w)
        row.addStretch(1)
        left.addLayout(row)
        self.grid = AntibodyGrid()
        self.grid_area = QScrollArea()
        self.grid_area.setWidgetResizable(True)
        self.grid_area.setFrameShape(QFrame.NoFrame)
        self.grid_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.grid_area.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self.grid_area.setWidget(self.grid)
        self.grid.added.connect(self._show_new_menu)
        left.addWidget(self.grid_area)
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
        tl.addWidget(QLabel("<b>Narudžbenice ovog slučaja</b>"))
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
        QTimer.singleShot(0, lambda: self.grid_area.ensureWidgetVisible(widget, 12, 0))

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
        except Exception:  # noqa: BLE001 - the share is away for a moment: the old menu stays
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
            self.grid.set_antibodies(self.db.lab.antibodies())
        except Exception:  # noqa: BLE001
            pass

    def _service_changed(self, _i=None):
        s = self.service.currentData()
        kind = s["kind"] if s else None
        block = kind in ("plain", "antibodies", "levels")
        for w in (self.block_label, self.block):
            w.setVisible(block)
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
            "Antitelo koje nije dostupno ili mu je istekao rok je sivo u spisku, a „(pri kraju)” znači da reagensa "
            "ima još malo. Kucanjem se spisak sužava, a „+” dodaje sledeće antitelo." if kind == "antibodies" else
            "Dubine su na po 50 µm." if kind == "levels" else "")
        self.note.setVisible(bool(self.note.text()))

    def _fields(self, s: dict) -> dict:
        kind = s["kind"]
        return {"block": self.block.text() if kind != "reserve" else "",
                "antibodies": self.grid.picked() if kind == "antibodies" else (),
                "levels": self.levels.value() if kind == "levels" else None,
                "reserve": self.reserve.text() if kind == "reserve" else ""}

    def reset_form(self):
        was_editing, self.editing = self.editing is not None, None
        self.back_btn.hide()
        self.service.setEnabled(True)
        self.block.clear()
        self.reserve.clear()
        self.levels.setValue(3)
        self.grid.reset()
        self.service.setCurrentIndex(0)
        self._service_changed()
        if was_editing:
            self._fill_track()                       # the proposal's row gets its buttons back

    def _summary(self, s: dict, fields: dict, case_number: str) -> str:
        """The order as it is about to go, for the question at sending."""
        names = {a["id"]: a["name"] for a in self.grid.items}
        order = {"service": s["name"], "kind": s["kind"], "levels": fields["levels"], "reserve": fields["reserve"],
                 "antibodies": [{"n": i, "name": names.get(a, "?")} for i, a in enumerate(fields["antibodies"], 1)]}
        return order_summary(case_number, L.analysis_text(order), " ".join((fields["block"] or "").split()))

    # ------------------------------------------------------------------ sending
    def send(self):
        s = self.service.currentData()
        if not s:
            return
        try:
            fields = self._fields(s)
        except L.LabError as e:                      # e.g. text in a menu that is not an antibody of the list
            self.desk.warn(str(e))
            return
        if not self.desk.run(self.db.lab.check, s["id"], **fields)[0]:
            self._reload_lists()                     # an antibody ran out or left the list a moment ago
            return
        if self.editing is not None:
            done = self.desk.run(self.db.lab.update_proposal, self.editing["id"], self.user,
                                 expected_rev=self.editing.get("rev"), **fields)[0]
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
            **fields)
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

    def edit(self, order: dict):
        """A proposal back in the form: its maker or the pathologist changes it before it is confirmed."""
        i = next((i for i in range(self.service.count())
                  if (self.service.itemData(i) or {}).get("id") == order["service_id"]), -1)
        if i < 0:
            self.desk.warn("Ova analiza više nije u ponudi laboratorije. Predlog odbijte ili povucite.")
            return
        if not self.toggle.isChecked():
            self.toggle.setChecked(True)
        self.editing = order
        self.service.setCurrentIndex(i)
        self.service.setEnabled(False)
        self.block.setText(order.get("block") or "")
        self.levels.setValue(order.get("levels") or 3)
        self.reserve.setText(order.get("reserve") or "")
        self._service_changed()
        if order["kind"] == "antibodies":
            self.grid.set_picked(order.get("antibodies") or [])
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

    def reload(self, force: bool = False):
        try:
            stamp, day = self.db.lab.stamp(), L.today()
            if not force and stamp == self._stamp and day == self._day:
                return
            self.orders = self.db.lab.for_case(self.case_id)
            # the laboratory may have changed its analyses or antibodies – or a lot expired at midnight
            lists_changed = stamp != self._stamp or day != self._day
            self._stamp, self._day = stamp, day
        except Exception:  # noqa: BLE001 - the share is away for a moment: try at the next tick
            return
        if lists_changed:
            self._reload_lists()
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

    def _fill_track(self):
        while self.track_lay.count():
            w = self.track_lay.takeAt(0).widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        count = {k: sum(1 for o in self.orders if o["status"] == k) for k, _t in STATE_SHORT}
        parts = [f"{count[k]} {t}" for k, t in STATE_SHORT if count[k]]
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
        # the strip stays low: room for two orders, the rest scrolls (more show while antibodies are chosen)
        self.track_area.setMinimumHeight(min(len(self.orders), 2) * 38 if self.orders else 22)

    def _order_row(self, o: dict) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        block = f" · kalup {esc(o['block'])}" if o.get("block") else ""
        text = QLabel(f"{esc(L.LABS.get(o['lab'], o['lab']))} · <b>{esc(L.analysis_text(o, antibodies=False))}</b>"
                      f"{block}{esc(_antibody_tail(o))}<br><span style='color:{STATE_COLOR.get(o['status'], '#333')}'>"
                      f"{esc(L.state_text(o))}</span>")
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        text.setToolTip(L.analysis_text(o))
        h.addWidget(text, 1)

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
        return w

    def _after(self, done: bool):
        self.reload(force=True)

    def _confirm(self, o: dict):
        self._after(self.desk.confirm(o))

    def _reject(self, o: dict):
        self._after(self.desk.reject(o))

    def _cancel(self, o: dict):
        self._after(self.desk.cancel(o))


def _antibody_tail(o: dict) -> str:
    abs_ = o.get("antibodies") or []
    if not abs_:
        return ""
    names = ", ".join(a["name"] for a in abs_[:6])
    return f": {names}" + (f" … ({len(abs_)})" if len(abs_) > 6 else "")


# ---------------------------------------------------------------- „Laboratorija” in the toolbar
class LabOverviewDialog(PlainDialog):
    """All orders of the signed-in doctor (the administrator: of everyone), the open ones first."""
    COLUMNS = ("PH broj", "ID pacijenta", "Laboratorija", "Analiza", "Kalup", "Stanje", "Naručio")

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
        for b in (self.b_open, self.b_confirm, self.b_reject, self.b_cancel):
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.reject)
        row.addWidget(close)
        lay.addLayout(row)
        self._timer = QTimer(self, interval=REFRESH_MS)
        self._timer.timeout.connect(self.reload)
        self._timer.start()
        self.reload(force=True)

    def reload(self, force: bool = False):
        try:
            stamp = self.db.lab.stamp()
            if not force and stamp == self._stamp:
                return
            self._all = self.db.lab.overview(self.user, self.db._own(self.user, "c."),
                                             open_only=self.open_only.isChecked())
            self._stamp = stamp
        except Exception:  # noqa: BLE001 - the share is away for a moment: the next tick reads again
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
            cells = (o["case_number"], o["patient_id"] or "", L.LABS.get(o["lab"], o["lab"]), L.analysis_text(o),
                     o["block"] or "", L.state_text(o), o["ordered_name"] or o["proposed_name"] or "")
            for j, v in enumerate(cells):
                it = QTableWidgetItem(v)
                if j == 5:
                    it.setForeground(QBrush(QColor(STATE_COLOR.get(o["status"], "#333333"))))
                if j == 3:
                    it.setToolTip(v)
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
                      "i na kraju po jedna za svako antitelo. U Excelu je i list „Antitela”: po jedan red za svako "
                      "antitelo narudžbenice, sa klonom i lotom kojim je urađeno.")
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
        except Exception:  # noqa: BLE001 - the share is away for a moment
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
    """Which network printer stands in which laboratory. The name is the one Windows shows on the doctors'
    computers; a computer that knows the printer under another name gets its own setting."""

    def __init__(self, db, settings, parent=None):
        super().__init__(parent)
        self.db, self.settings = db, settings
        self.setWindowTitle("Štampači laboratorija")
        lay = QVBoxLayout(self)
        info = QLabel("Kada lekar pri slanju izabere štampu, narudžbenica izlazi na štampaču laboratorije kojoj je "
                      "upućena. Upišite naziv štampača onako kako ga Windows prikazuje na računarima lekara "
                      "(Podešavanja ▸ Štampači i skeneri). Štampač mora biti dodat na svakom računaru sa kog se "
                      "naručuje.")
        info.setWordWrap(True)
        lay.addWidget(info)
        names = installed_printers()
        self.shared: dict[str, QComboBox] = {}
        self.local: dict[str, QComboBox] = {}
        for lab, title in L.LABS.items():
            box = QGroupBox(title)
            form = QFormLayout(box)
            s = self._combo(names, db.setting(PRINTER_KEYS[lab]) or "", "naziv štampača")
            loc = self._combo(names, settings.value(PRINTER_KEYS[lab], "") if settings is not None else "",
                              "isto kao za sve računare")
            test = QPushButton("Probna strana")
            test.setToolTip("Štampa probnu stranu na štampaču koji važi za ovaj računar")
            test.clicked.connect(lambda _=False, lab=lab: self.test(lab))
            form.addRow("Za sve računare:", s)
            form.addRow("Samo ovaj računar:", loc)
            form.addRow("", test)
            self.shared[lab], self.local[lab] = s, loc
            lay.addWidget(box)
        hint = QLabel("„Samo ovaj računar” popunite jedino ako se štampač ovde zove drugačije nego na ostalim "
                      "računarima. Podešavanje po računaru se čuva za Windows korisnika koji je sada prijavljen.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        row = QHBoxLayout()
        row.addStretch(1)
        ok = QPushButton("Sačuvaj")
        ok.setDefault(True)
        ok.clicked.connect(self.save)
        cancel = QPushButton("Odustani")
        cancel.clicked.connect(self.reject)
        row.addWidget(ok)
        row.addWidget(cancel)
        lay.addLayout(row)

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

    def name(self, lab: str) -> str:
        """The printer that this computer would use with what is typed in the dialog now."""
        return self.local[lab].currentText().strip() or self.shared[lab].currentText().strip()

    def test(self, lab: str):
        name = self.name(lab)
        if not name:
            QMessageBox.information(self, self.windowTitle(), "Prvo upišite ili izaberite štampač.")
            return
        html = (f"<html><body style='font-family: Segoe UI, Arial; font-size:12pt'><h2>Sinoptik – probna strana</h2>"
                f"<p>Laboratorija: <b>{esc(L.LABS[lab])}</b><br>Štampač: <b>{esc(name)}</b><br>"
                f"Datum: {date.today():%d.%m.%Y.}</p><p>Na ovaj štampač stižu narudžbenice za dodatnu obradu "
                f"materijala upućene ovoj laboratoriji.</p></body></html>")
        try:
            print_html(html, name)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, self.windowTitle(), f"Probna strana nije poslata: {e}")
            return
        QMessageBox.information(self, self.windowTitle(), f"Probna strana je poslata na „{name}”.")

    def save(self):
        for lab, key in PRINTER_KEYS.items():
            self.db.set_setting(key, self.shared[lab].currentText().strip() or None)
            local = self.local[lab].currentText().strip()
            if self.settings is not None:
                if local:
                    self.settings.setValue(key, local)
                else:
                    self.settings.remove(key)
        self.accept()
