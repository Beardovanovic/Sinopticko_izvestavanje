"""The window of the Centar za imidžing dijagnostiku: BI-RADS reports of the breast (design approved 29 Nov 2026).

The radiologist's whole program (standalone=True); the administrator opens it from the reporting window. On the left
the examinations of the centre (every report, newest first, searched by the patient ID); in the middle the report of
one breast – method, patient ID, date, radiologist, side – and its form in the order of the BI-RADS report, every field
with its own comment; on the right the breast diagram (mirrored by the side, linked to the findings both ways), the
report text and what is still missing. Signing asks the Sinoptik password, as for a pathology report.
"""
from __future__ import annotations

from datetime import date, datetime

from PySide6.QtCore import QDate, QEvent, QObject, QRegularExpression, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QFont, QGuiApplication, QKeySequence, QRegularExpressionValidator
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDateEdit, QDialog, QFileDialog,
                               QFrame, QGridLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QTabWidget,
                               QToolBar, QToolButton, QVBoxLayout, QWidget)

from .. import __version__, storage
from .. import imaging as I
from ..auth import AUTO_LOCK_MINUTES, User, ui_visible
from . import appfilter
from . import mm_field, theme
from . import lockguard
from .auth_dialogs import LOCK_CLOSE_REFUSED, ChangePasswordDialog, LoginDialog, confirm_password
from .breast_map import LEGEND, SHAPES, BreastMap
from . import dbguard

TITLE = "Centar za imidžing dijagnostiku"
CHOOSE = "— izaberite —"
LABEL_W, COMMENT_W = 200, 170
LIST_REFRESH_MS = 20_000
DB_AWAY = "Baza trenutno nije dostupna, pa izmena nije sačuvana. Pokušajte ponovo za nekoliko trenutaka."


def _cols(options) -> int:
    longest = max((len(o) for o in options), default=10)
    return 1 if longest > 34 else 2 if longest > 22 else 3 if longest > 13 else 5


# ------------------------------------------------------------------------------------------------ one field
class Choices(QWidget):
    """Radio buttons that can also be left empty (a second click on the chosen one clears it), or check boxes."""
    changed = Signal()

    def __init__(self, options, multi: bool, parent=None):
        super().__init__(parent)
        self.multi = multi
        g = QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(2)
        n = _cols(options)
        self.buttons = []
        self.group = QButtonGroup(self)
        self.group.setExclusive(False)
        for i, o in enumerate(options):
            b = QCheckBox(o) if multi else QRadioButton(o)
            self.group.addButton(b)
            self.buttons.append(b)
            g.addWidget(b, i // n, i % n)
            b.toggled.connect(lambda on, btn=b: self._toggled(btn, on))
        g.setColumnStretch(n, 1)

    def _toggled(self, btn, on):
        if on and not self.multi:
            for b in self.buttons:
                if b is not btn and b.isChecked():
                    b.blockSignals(True)
                    b.setChecked(False)
                    b.blockSignals(False)
        self.changed.emit()

    def value(self):
        chosen = [b.text() for b in self.buttons if b.isChecked()]
        return chosen if self.multi else (chosen[0] if chosen else "")

    def set_value(self, v):
        want = set(v or []) if self.multi else {v} if v else set()
        for b in self.buttons:
            b.blockSignals(True)
            b.setChecked(b.text() in want)
            b.blockSignals(False)


class FieldRow(QFrame):
    """Label | value | comment. The frame is marked when the field is missing (theme: QFrame#item[missing])."""
    changed = Signal()

    def __init__(self, field: I.Field, parent=None):
        super().__init__(parent)
        self.field = field
        self.setObjectName("item")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(10)
        lab = QLabel(field.label)
        lab.setObjectName("itemTitle")
        lab.setWordWrap(True)
        lab.setFixedWidth(LABEL_W)
        lay.addWidget(lab, 0, Qt.AlignTop)
        self.edits: list = []
        self.widget = self._make()
        lay.addWidget(self.widget, 1)
        self.comment = QLineEdit(placeholderText="komentar…")
        self.comment.setFixedWidth(COMMENT_W)
        self.comment.setToolTip(f"Komentar uz „{field.label}” (ide u izveštaj u zagradi)")
        self.comment.textEdited.connect(lambda _t: self.changed.emit())
        lay.addWidget(self.comment, 0, Qt.AlignTop)

    def _make(self) -> QWidget:
        f = self.field
        if f.kind in ("radio", "check"):
            w = Choices(f.options, f.kind == "check")
            w.changed.connect(self.changed)
            return w
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        if f.kind == "combo":
            c = QComboBox()
            c.addItem(CHOOSE, "")
            for o in f.options:
                c.addItem(o, o)
            c.setMinimumWidth(320)
            c.currentIndexChanged.connect(lambda _i: self.changed.emit())
            self.edits = [c]
            lay.addWidget(c)
            lay.addStretch(1)
        elif f.kind == "text":
            e = QLineEdit()
            e.textEdited.connect(lambda _t: self.changed.emit())
            self.edits = [e]
            lay.addWidget(e)
        elif f.kind in ("mm", "mm3"):
            for i in range(1 if f.kind == "mm" else 3):
                e = QLineEdit(placeholderText="mm")
                mm_field.size_box(e)                             # C44: a size above 0, digits only
                e.setFixedWidth(70 if f.kind == "mm" else 60)
                e.textEdited.connect(lambda _t: self.changed.emit())
                self.edits.append(e)
                lay.addWidget(e)
                if f.kind == "mm3" and i < 2:
                    lay.addWidget(QLabel("×"))
            lay.addWidget(QLabel("mm"))
            lay.addStretch(1)
        elif f.kind == "num":
            s = QSpinBox(minimum=0, maximum=50)
            s.setFixedWidth(70)
            s.valueChanged.connect(lambda _v: self.changed.emit())
            self.edits = [s]
            lay.addWidget(s)
            lay.addStretch(1)
        return w

    def value(self):
        k = self.field.kind
        if k in ("radio", "check"):
            return self.widget.value()
        if k == "combo":
            return self.edits[0].currentData() or ""
        if k == "num":
            return self.edits[0].value()
        if k == "mm3":
            vals = [e.text().strip() for e in self.edits]
            return vals if any(vals) else []
        return self.edits[0].text().strip()

    def set_value(self, v):
        k = self.field.kind
        for e in self.edits:
            e.blockSignals(True)
        try:
            if k in ("radio", "check"):
                self.widget.set_value(v)
            elif k == "combo":
                c = self.edits[0]
                i = c.findData(v or "")
                if i < 0 and v:                  # a value no longer offered stays visible
                    c.addItem(v, v)
                    i = c.count() - 1
                c.setCurrentIndex(max(0, i))
            elif k == "num":
                self.edits[0].setValue(int(v or 0))
            elif k == "mm3":
                vals = list(v or []) + ["", "", ""]
                for e, x in zip(self.edits, vals):
                    e.setText(str(x))
            else:
                self.edits[0].setText(str(v or ""))
        finally:
            for e in self.edits:
                e.blockSignals(False)

    def set_comment(self, text):
        self.comment.setText(text or "")

    def set_missing(self, on: bool):
        if bool(self.property("missing")) != on:
            self.setProperty("missing", on)
            self.style().unpolish(self)
            self.style().polish(self)


def _sub(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("subHeader")
    return lab


def set_badge(lab: QLabel, cat: str | None) -> None:
    lab.setText(f"BI-RADS {I.cat_short(cat)}" if cat else "BI-RADS –")
    group = I.cat_group(cat)
    if lab.property("cat") != group:
        lab.setProperty("cat", group)
        lab.style().unpolish(lab)
        lab.style().polish(lab)


# ------------------------------------------------------------------------------------------------ one finding
class FindingCard(QGroupBox):
    changed = Signal()
    remove = Signal(object)
    copy = Signal(object)
    show_on_map = Signal(object)

    def __init__(self, modality: str, finding: dict, parent=None):
        super().__init__(parent)
        self.modality = modality
        self.finding = finding
        self.rows: dict[str, FieldRow] = {}
        v = QVBoxLayout(self)
        head = QHBoxLayout()
        self.toggle = QToolButton(text="▾")
        self.toggle.setAutoRaise(True)
        self.toggle.setToolTip("Sklopi / otvori nalaz")
        self.toggle.clicked.connect(lambda: self.set_open(not self.body.isVisible()))
        head.addWidget(self.toggle)
        head.addWidget(QLabel("Vrsta nalaza:"))
        self.kind = QComboBox()
        self.kind.addItems(I.finding_kinds(modality))
        self.kind.setMinimumWidth(220)
        if finding.get("kind") in I.finding_kinds(modality):
            self.kind.setCurrentText(finding["kind"])
        else:
            finding["kind"] = self.kind.currentText()
        self.kind.currentTextChanged.connect(self._kind_changed)
        head.addWidget(self.kind)
        self.badge = QLabel()
        self.badge.setObjectName("biradsBadge")
        head.addWidget(self.badge)
        self.summary = QLabel()
        self.summary.setObjectName("hint")
        head.addWidget(self.summary, 1)
        for text, sig, tip in (("Prikaži na šemi", self.show_on_map, "Označi ovaj nalaz na šemi dojke"),
                               ("Kopiraj nalaz", self.copy, "Novi nalaz sa istim opisom (npr. druga cista)"),
                               ("Ukloni", self.remove, "Ukloni ovaj nalaz iz izveštaja")):
            b = QPushButton(text)
            b.setObjectName("labSmall")
            b.setToolTip(tip)
            b.clicked.connect(lambda _c=False, s=sig: s.emit(self))
            head.addWidget(b)
            if sig is self.show_on_map:
                self.map_btn = b
        v.addLayout(head)
        self.body = QWidget()
        self.body_lay = QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(0, 0, 0, 0)
        self.body_lay.setSpacing(2)
        v.addWidget(self.body)
        self._build_rows()
        self.retitle()

    def _build_rows(self):
        while self.body_lay.count():
            it = self.body_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.rows = {}
        loc, desc, common = I.finding_fields(self.modality, self.finding["kind"])
        vals, coms = self.finding.setdefault("values", {}), self.finding.setdefault("comments", {})
        for title, fields in (("Lokalizacija i veličina", loc), (f"Opis: {self.finding['kind'].lower()}", desc),
                              ("Pridruženo", common)):
            if not fields:
                continue
            self.body_lay.addWidget(_sub(title))
            for f in fields:
                row = FieldRow(f)
                row.set_value(vals.get(f.key))
                row.set_comment(coms.get(f.key))
                row.changed.connect(self._row_changed)
                self.rows[f.key] = row
                self.body_lay.addWidget(row)

    def _kind_changed(self, kind):
        self.collect()
        self.finding["kind"] = kind
        self._build_rows()
        self.retitle()
        self.changed.emit()

    def _row_changed(self):
        self.collect()
        self.retitle()
        self.changed.emit()

    def collect(self) -> dict:
        """The finding as the rows show it (the values of rows no longer shown are dropped)."""
        vals, coms = {}, {}
        for k, row in self.rows.items():
            val = row.value()
            if val not in ("", [], 0, None):
                vals[k] = val
            if row.comment.text().strip():
                coms[k] = row.comment.text().strip()
        self.finding["values"], self.finding["comments"] = vals, coms
        self.finding["kind"] = self.kind.currentText()
        return self.finding

    def retitle(self):
        v = self.finding.get("values") or {}
        self.setTitle(f"Nalaz {self.finding.get('n')}")
        set_badge(self.badge, I.cat_key(v.get("finding_cat")))
        where = v.get("ln_basin") if self.finding.get("kind") == I.LN_KIND else " ".join(
            x for x in (v.get("clock"), I._short_quadrant(v.get("quadrant") or "") if v.get("quadrant") else "",
                        f"{v['nipple_mm']} mm" if v.get("nipple_mm") else "") if x)
        self.summary.setText(where or "")

    def set_open(self, on: bool):
        self.body.setVisible(on)
        self.toggle.setText("▾" if on else "▸")

    def set_values(self, **values):
        self.finding.setdefault("values", {}).update({k: v for k, v in values.items() if v is not None})
        for k, v in values.items():
            if k in self.rows and v is not None:
                self.rows[k].set_value(v)
        self.collect()
        self.retitle()
        self.changed.emit()

    def set_missing(self, keys: set[str]):
        for k, row in self.rows.items():
            row.set_missing(k in keys)


# ------------------------------------------------------------------------------------------------ the form
class ReportForm(QWidget):
    """Sections 1-7 of one breast's report for a method."""
    changed = Signal()
    selected = Signal(int)
    place_new = Signal()

    def __init__(self, modality: str, parent=None):
        super().__init__(parent)
        self.modality = modality
        self.rows: dict[str, FieldRow] = {}
        self.cards: list[FindingCard] = []
        self.findings: list[dict] = []
        v = QVBoxLayout(self)
        v.setSpacing(10)
        groups = I.sections(modality)
        for key, title, fields in groups[:4]:
            v.addWidget(self._group(title, fields))
        nb = QGroupBox("5. Nalazi")
        nl = QVBoxLayout(nb)
        self.cards_box = QVBoxLayout()
        nl.addLayout(self.cards_box)
        row = QHBoxLayout()
        self.add_btn = QPushButton("+ Dodaj nalaz")
        self.add_btn.clicked.connect(lambda: self.add_finding())
        self.add_map_btn = QPushButton("+ Dodaj nalaz klikom na šemu")
        self.add_map_btn.setToolTip("Sledeći klik na šemu dojke dodaje nalaz na tom mestu")
        self.add_map_btn.clicked.connect(self.place_new)
        self.no_findings = QCheckBox("Bez značajnih nalaza (BI-RADS 1)")
        self.no_findings.toggled.connect(self._no_findings)
        for w in (self.add_btn, self.add_map_btn, self.no_findings):
            row.addWidget(w)
        row.addStretch(1)
        nl.addLayout(row)
        self.findings_group = nb
        v.addWidget(nb)
        for key, title, fields in groups[4:]:
            v.addWidget(self._group(title, fields))
        v.addStretch(1)

    def _group(self, title, fields) -> QGroupBox:
        g = QGroupBox(title)
        lay = QVBoxLayout(g)
        lay.setSpacing(2)
        for f in fields:
            row = FieldRow(f)
            row.changed.connect(self.changed)
            self.rows[f.key] = row
            lay.addWidget(row)
        return g

    def _no_findings(self, on: bool):
        if on and self.findings:
            self.no_findings.blockSignals(True)
            self.no_findings.setChecked(False)
            self.no_findings.blockSignals(False)
            QMessageBox.information(self, "Nalazi", "Izveštaj ima nalaze: prvo ih uklonite.")
            return
        if on and not self.rows["cat_final"].value():
            self.rows["cat_final"].set_value(I.CATEGORY_LABELS[2])
        self.changed.emit()

    # ---------------------------------------------------------------- findings
    def _card(self, finding: dict) -> FindingCard:
        card = FindingCard(self.modality, finding)
        card.changed.connect(self.changed)
        card.remove.connect(self.remove_finding)
        card.copy.connect(self.copy_finding)
        card.show_on_map.connect(lambda c: self.selected.emit(c.finding["n"]))
        self.cards.append(card)
        self.cards_box.addWidget(card)
        return card

    def add_finding(self, kind: str | None = None, values: dict | None = None) -> FindingCard:
        if self.no_findings.isChecked():
            self.no_findings.setChecked(False)
        f = I.new_finding(len(self.findings) + 1, kind or I.finding_kinds(self.modality)[0])
        f["values"] = dict(values or {})
        self.findings.append(f)
        for c in self.cards:
            c.set_open(False)
        card = self._card(f)
        self.changed.emit()
        self.selected.emit(f["n"])
        return card

    def copy_finding(self, card: FindingCard):
        f = card.collect()
        keep = {k: v for k, v in f["values"].items() if k not in ("clock", "quadrant", "nipple_mm", "depth")}
        new = self.add_finding(f["kind"], keep)
        new.finding["comments"] = dict(f.get("comments") or {})
        new._build_rows()
        new.retitle()

    def remove_finding(self, card: FindingCard):
        if QMessageBox.question(self, "Ukloni nalaz", f"Ukloniti nalaz {card.finding['n']} iz izveštaja?") \
                != QMessageBox.Yes:
            return
        self.findings.remove(card.finding)
        self.cards.remove(card)
        card.setParent(None)
        card.deleteLater()
        I.renumber(self.findings)
        for c in self.cards:
            c.retitle()
        self.changed.emit()

    def card(self, n: int) -> FindingCard | None:
        return next((c for c in self.cards if c.finding.get("n") == n), None)

    # ---------------------------------------------------------------- load / collect
    def load(self, report: dict):
        a, c = report.get("answers") or {}, report.get("comments") or {}
        for k, row in self.rows.items():
            row.set_value(a.get(k))
            row.set_comment(c.get(k))
        for card in self.cards:
            card.setParent(None)
            card.deleteLater()
        self.cards, self.findings = [], [dict(f) for f in report.get("findings") or []]
        I.renumber(self.findings)
        for f in self.findings:
            self._card(f).set_open(len(self.findings) <= 2)
        self.no_findings.blockSignals(True)
        self.no_findings.setChecked(bool(report.get("no_findings")) and not self.findings)
        self.no_findings.blockSignals(False)

    def collect(self, report: dict) -> dict:
        answers, comments = {}, {}
        for k, row in self.rows.items():
            val = row.value()
            if val not in ("", [], 0, None):
                answers[k] = val
            if row.comment.text().strip():
                comments[k] = row.comment.text().strip()
        report["answers"], report["comments"] = answers, comments
        report["findings"] = [c.collect() for c in self.cards]
        report["no_findings"] = self.no_findings.isChecked() and not self.cards
        return report

    def set_read_only(self, ro: bool):
        for w in self.findChildren(QWidget):
            if isinstance(w, (QLineEdit, QComboBox, QSpinBox, QCheckBox, QRadioButton, QPushButton)):
                w.setEnabled(not ro)
        for c in self.cards:
            c.toggle.setEnabled(True)
            c.map_btn.setEnabled(True)            # a signed report's finding can still be shown on the diagram

    def mark_missing(self, keys: set[str]):
        for k, row in self.rows.items():
            row.set_missing(k in keys)
        for c in self.cards:
            n = c.finding.get("n")
            c.set_missing({k.split(".", 1)[1] for k in keys if k.startswith(f"f{n}.")})


# ------------------------------------------------------------------------------------------------ the window
class _Activity(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.Wheel):
            self.window.last_activity = datetime.now()
        return False


class ImagingWindow(QMainWindow):
    RESCUE_KIND = "imaging"           # U2: a draft that cannot be saved quietly is kept on this PC (update_ui.rescue)

    def __init__(self, db, user: User | None, standalone: bool = True, parent=None, backups=None):
        super().__init__(parent)
        if parent is not None:
            self.setWindowFlag(Qt.Window, True)
        self.db, self.user, self.standalone, self.backups = db, user, standalone, backups
        self.store = I.ImagingStore(db.conn)
        self.report: dict = I.blank()
        self.form: ReportForm | None = None
        self.dirty = False
        self.selected: int | None = None
        self.place_new = False
        self._loading = False
        self._locked = False
        self._stamp = None
        self.last_activity = datetime.now()
        self.setWindowTitle(f"BRPIS – {TITLE}")
        self.resize(1700, 980)
        self._build_toolbar()
        self._build_ui()
        self.refresh_list()
        self.new_exam(ask=False)
        self._list_timer = QTimer(self, interval=LIST_REFRESH_MS)
        self._list_timer.timeout.connect(self._tick)
        self._list_timer.start()
        if standalone:
            from . import live as live_ui                # this PC counts as running (Radna mesta, forced update)
            self._live = live_ui.shared(db)
            self._live.set_user(user)
        if standalone and user is not None:
            self._activity = _Activity(self)
            appfilter.install(self._activity, appfilter.ACTIVITY)   # one filter for the program (finding 5)
            self._idle = QTimer(self, interval=30_000)
            self._idle.timeout.connect(self._check_idle)
            self._idle.start()

    # ---------------------------------------------------------------- building
    def _build_toolbar(self):
        tb = QToolBar(TITLE)
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.addToolBar(tb)
        title = QLabel(f" {TITLE} ")
        title.setObjectName("itemTitle")
        tb.addWidget(title)
        tb.addSeparator()

        def act(text, slot, shortcut=None, tip=""):
            a = QAction(text, self)
            a.triggered.connect(slot)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.setToolTip(tip or (f"{text} ({shortcut})" if shortcut else text))
            tb.addAction(a)
            return a
        self.a_new = act("Novi pregled", lambda: self.new_exam(), "Ctrl+N")
        self.a_pair = act("Izveštaj za drugu dojku", self.other_breast,
                          tip="Jedan izveštaj je jedna dojka: izveštaj za drugu dojku istog pregleda (isti pacijent, "
                              "metoda, datum; indikacija, poređenje i tehnika se prepisuju)")
        self.a_save = act("Sačuvaj", lambda: self.save(), "Ctrl+S")
        self.a_final = act("Finalizuj", self.finalize, "Ctrl+Shift+F",
                           tip="Potpisuje izveštaj (traži se vaša BRPIS lozinka)")
        self.a_reopen = act("Izmeni izveštaj", self.reopen,
                            tip=f"Potpisan izveštaj menja radiolog koji ga je potpisao (do {I.REOPEN_DAYS} dana) ili "
                                "administrator, uz razlog")
        tb.addSeparator()
        self.a_orads = act("O-RADS ultrazvuk…", self.show_orads,
                           tip="Ultrazvuk jajnika i adneksa sa O-RADS kategorijom (O-RADS US v2022), poseban prozor")
        self.a_orads.setVisible(ui_visible(self.user, "orads"))
        self.a_order = act("Uputnica za biopsiju…", lambda: self.new_order(), "Ctrl+B",
                           tip="Uputnica patologiji za biopsiju ili citologiju izabranog nalaza (IMG-broj, bar kod "
                               "ID pacijenta na uputnici i nalepnici za posudu)")
        pmenu = QMenu(self)
        pmenu.addAction("Štampaj izveštaj…", self.print_report)
        pmenu.addAction("Sačuvaj izveštaj kao PDF…", self.save_pdf)
        pbtn = QToolButton(text="Štampa ▾")
        pbtn.setMenu(pmenu)
        pbtn.setPopupMode(QToolButton.InstantPopup)
        self.a_print = tb.addWidget(pbtn)
        self.a_copy = act("Kopiraj izveštaj", self.copy_report, "Ctrl+Shift+C")
        # LI-RADS CT/MR jetre (plan step 4, 10 Dec 2026): its own window, radiologist and Administrator only
        tb.addSeparator()
        self.a_lirads = act("LI-RADS…", self.open_lirads,
                            tip="LI-RADS izveštaji jetre (CT/MR v2018, ultrazvučno praćenje v2024, odgovor na lečenje v2024) "
                                "u posebnom prozoru")
        self.a_lirads.setVisible(ui_visible(self.user, "lirads"))
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        if self.user is not None and self.standalone:
            umenu = QMenu(self)
            umenu.addAction("Promeni lozinku…", self.change_password)
            umenu.addAction("Zaključaj (Ctrl+L)", self.lock, QKeySequence("Ctrl+L"))
            theme.add_menu(umenu, lambda: self.user)            # Svetla / Tamna / Kao sistem
            umenu.addSeparator()
            umenu.addAction(f"BRPIS {__version__} – Patološki informacioni sistem").setEnabled(False)
            ubtn = QToolButton(text=f"{self.user.display} · {self.user.role_label} ▾")
            ubtn.setMenu(umenu)
            ubtn.setPopupMode(QToolButton.InstantPopup)
            tb.addWidget(ubtn)
        self.toolbar = tb

    def _build_ui(self):
        split = QSplitter()
        # the examinations
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lt = QLabel("Pregledi")
        lt.setObjectName("itemTitle")
        lv.addWidget(lt)
        self.search = QLineEdit(placeholderText="Traži: ID pacijenta…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.refresh_list())
        lv.addWidget(self.search)
        self.list = QListWidget()
        self.list.itemActivated.connect(self._list_open)
        self.list.itemClicked.connect(self._list_open)
        lv.addWidget(self.list, 1)
        left.setMaximumWidth(260)
        split.addWidget(left)
        # the report
        mid = QWidget()
        mv = QVBoxLayout(mid)
        mv.setContentsMargins(0, 0, 0, 0)
        mv.addWidget(self._build_header())
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        mv.addWidget(self.scroll, 1)
        split.addWidget(mid)
        # the diagram, the text, what is missing
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_map_panel(), "Šema")
        self.text = QPlainTextEdit(readOnly=True)
        self.text.setFont(QFont("Consolas", 9))
        self.tabs.addTab(self.text, "Izveštaj")
        self.missing_list = QListWidget()
        self.missing_list.itemActivated.connect(self._missing_clicked)
        self.missing_list.itemClicked.connect(self._missing_clicked)
        self.tabs.addTab(self.missing_list, "Nedostaje")
        self.tabs.addTab(self._build_orders_panel(), "Uputnice")
        self.tabs.setMaximumWidth(560)
        split.addWidget(self.tabs)
        split.setSizes([220, 1060, 500])
        split.setStretchFactor(1, 1)
        self.setCentralWidget(split)
        self.status_label = QLabel()
        self.statusBar().addWidget(self.status_label, 1)

    def _build_orders_panel(self) -> QWidget:
        """The biopsy orders of this report (imaging_orders): open one, print the order or the container sticker."""
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 4, 4, 4)
        self.orders_list = QListWidget()
        self.orders_list.setWordWrap(True)
        self.orders_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # a double click sends itemActivated too: connected once, the order no longer opens a second time (v0.66.3)
        self.orders_list.itemActivated.connect(lambda it: self.open_order(it.data(Qt.UserRole)))
        v.addWidget(self.orders_list, 1)
        row = QHBoxLayout()
        self.order_new_btn = QPushButton("Nova uputnica…")
        self.order_new_btn.clicked.connect(lambda: self.new_order())
        self.order_open_btn = QPushButton("Otvori")
        self.order_open_btn.clicked.connect(lambda: self.open_order(self._current_order()))
        omenu = QMenu(self)
        omenu.addAction("Štampaj uputnicu…", lambda: self._print_order("order"))
        omenu.addAction("Štampaj nalepnicu za posudu…", lambda: self._print_order("label"))
        self.order_print_btn = QToolButton(text="Štampa ▾")
        self.order_print_btn.setMenu(omenu)
        self.order_print_btn.setPopupMode(QToolButton.InstantPopup)
        for b in (self.order_new_btn, self.order_open_btn, self.order_print_btn):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        hint = QLabel("Jedna uputnica je jedan nalaz. Praćenje (biopsirano, primljeno u laboratoriji) vidi "
                      "administrator.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        # B2: the signed pathology report of the case linked to the order chosen (read only, never a draft)
        from ..auth import ui_visible
        from .pathology_panel import PathologyPanel
        self.pathology = PathologyPanel(self.db, names=self._names())
        self.show_pathology = ui_visible(self.user, "imaging_pathology")
        self.pathology.setVisible(self.show_pathology)
        self.orders_list.currentItemChanged.connect(lambda *_a: self._order_picked())
        v.addWidget(self.pathology, 2)
        return w

    def _order_picked(self):
        if self.show_pathology:
            self.pathology.set_order(self._current_order())

    def _build_header(self) -> QWidget:
        w = QWidget()
        g = QGridLayout(w)
        g.setContentsMargins(4, 4, 4, 4)
        g.addWidget(QLabel("Metoda:"), 0, 0)
        mrow = QHBoxLayout()
        self.mod_buttons: dict[str, QRadioButton] = {}
        self.mod_group = QButtonGroup(self)
        for key, m in I.MODALITIES.items():
            b = QRadioButton(m.label)
            self.mod_group.addButton(b)
            self.mod_buttons[key] = b
            b.toggled.connect(lambda on, k=key: on and self._modality_picked(k))
            mrow.addWidget(b)
        for label in I.LATER_MODALITIES.values():
            b = QRadioButton(label)
            b.setEnabled(False)
            b.setToolTip("Kontrastna mamografija (CEM) – dodaje se kasnije")
            mrow.addWidget(b)
        mrow.addStretch(1)
        g.addLayout(mrow, 0, 1, 1, 3)
        g.addWidget(QLabel("ID pacijenta:"), 1, 0)
        self.f_patient = QLineEdit(placeholderText="1–999999")
        self.f_patient.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,6}")))
        self.f_patient.setToolTip(I.PATIENT_ID_RULE)
        self.f_patient.textEdited.connect(lambda _t: self._changed())
        g.addWidget(self.f_patient, 1, 1)
        g.addWidget(QLabel("Datum pregleda:"), 1, 2)
        self.f_date = QDateEdit(QDate.currentDate())
        self.f_date.setCalendarPopup(True)
        self.f_date.setDisplayFormat("dd.MM.yyyy.")
        self.f_date.dateChanged.connect(lambda _d: self._changed())
        g.addWidget(self.f_date, 1, 3)
        g.addWidget(QLabel("Radiolog:"), 2, 0)
        self.f_rad = QComboBox()
        self.f_rad.currentIndexChanged.connect(lambda _i: self._changed())
        g.addWidget(self.f_rad, 2, 1)
        g.addWidget(QLabel("Strana (jedan izveštaj = jedna dojka):"), 2, 2)
        srow = QHBoxLayout()
        self.side_group = QButtonGroup(self)
        self.side_buttons: dict[str, QRadioButton] = {}
        for key, label in I.SIDES.items():
            b = QRadioButton(label)
            self.side_group.addButton(b)
            self.side_buttons[key] = b
            b.toggled.connect(lambda on, k=key: on and self._side_picked(k))
            srow.addWidget(b)
        self.f_axilla = QCheckBox("sa aksilom")
        self.f_axilla.toggled.connect(lambda _on: self._changed())
        srow.addWidget(self.f_axilla)
        srow.addStretch(1)
        g.addLayout(srow, 2, 3)
        g.setColumnStretch(1, 1)
        g.setColumnStretch(3, 1)
        self.state_banner = QLabel()
        self.state_banner.setObjectName("banner")
        self.state_banner.setWordWrap(True)
        self.state_banner.hide()
        g.addWidget(self.state_banner, 3, 0, 1, 4)
        return w

    def _build_map_panel(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        self.place_btn = QPushButton("Postavi nalaz klikom")
        self.place_btn.setCheckable(True)
        self.place_btn.setToolTip("Klik na šemu upisuje sat, kvadrant i udaljenost izabranog nalaza (za limfni čvor "
                                  "regiju); klik na oznaku bira nalaz")
        self.place_btn.toggled.connect(self._placing)
        top.addWidget(self.place_btn)
        top.addStretch(1)
        v.addLayout(top)
        self.map = BreastMap("R")
        self.map.placed.connect(self._map_placed)
        self.map.picked.connect(self.select_finding)
        v.addWidget(self.map, 1)
        leg = QHBoxLayout()
        for group, text in LEGEND:
            sw = QLabel(text)
            sw.setObjectName("biradsBadge")
            sw.setProperty("cat", group)
            leg.addWidget(sw)
        leg.addStretch(1)
        v.addLayout(leg)
        shapes = QLabel(SHAPES)
        shapes.setObjectName("hint")
        shapes.setWordWrap(True)
        v.addWidget(shapes)
        hint = QLabel("Klik na šemu upisuje sat, kvadrant i udaljenost; upisane vrednosti pomeraju oznaku.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        return w

    # ---------------------------------------------------------------- the list
    def _names(self) -> dict:
        """Display names of all users (IW3: read once a minute per window, not at every key press)."""
        return dbguard.user_names(self)

    def refresh_list(self):
        try:
            rows = self.store.list(self.search.text())
            self._stamp = self.store.stamp()
        except storage.Errors:
            self.status_label.setText("Baza trenutno nije dostupna – spisak pregleda se ne osvežava.")
            return
        current = self.report.get("id")
        self.list.blockSignals(True)
        self.list.clear()
        for r in rows:
            m = I.MODALITIES.get(r["modality"])
            cat = f"BI-RADS {I.cat_short(r['category'])}" if r.get("category") else "BI-RADS –"
            it = QListWidgetItem(f"{r['patient_id']} · {m.label if m else r['modality']} · "
                                 f"{I.SIDES.get(r['side'], '').lower()}\n{I.date_label(r['exam_date'])} · {cat} · "
                                 f"{I.STATUS_LABELS.get(r['status'], r['status'])}")
            it.setData(Qt.UserRole, r["id"])
            if r["status"] != "final":
                theme.set_item_tone(it, "info")
            self.list.addItem(it)
            if r["id"] == current:
                self.list.setCurrentItem(it)
        if not rows:
            it = QListWidgetItem("Nema pregleda." if not self.search.text() else "Nema pregleda za ovaj ID.")
            it.setFlags(Qt.NoItemFlags)
            self.list.addItem(it)
        self.list.blockSignals(False)

    def _tick(self):
        if QApplication.activeModalWidget() is not None or dbguard.server_away() or dbguard.resting():
            return                                      # H1S: no read while the server is away or the program rests
        self._check_account()
        try:
            stamp = self.store.stamp()
        except storage.Errors as e:                     # RCN1: told in the status line and logged, not swallowed
            dbguard.note(e, f"{self.windowTitle()}: spisak", self.status_label.setText,
                         "Baza trenutno nije dostupna – spisak pregleda se ne osvežava.")
            return
        if stamp != self._stamp:
            self.refresh_list()
        if self.show_pathology:
            self.pathology.refresh()                    # B2: a report signed meanwhile appears within 20 s

    def _list_open(self, item):
        rid = item.data(Qt.UserRole)
        if rid is None or rid == self.report.get("id"):
            return
        if self._confirm_discard():
            self.open_report(rid)
        else:
            self.refresh_list()

    # ---------------------------------------------------------------- one report
    def _radiologists(self) -> list[User]:
        try:
            return [u for u in self.db.users.all() if u.active and u.role == "radiologist"]
        except storage.Errors:
            return []

    def _fill_radiologists(self, username: str | None):
        self.f_rad.blockSignals(True)
        self.f_rad.clear()
        users = self._radiologists()
        for u in users:
            self.f_rad.addItem(u.display, u.username)
        if username and self.f_rad.findData(username) < 0:
            self.f_rad.addItem(self._names().get(username, username), username)
        if self.f_rad.count() == 0:
            self.f_rad.addItem("—", "")
        self.f_rad.setCurrentIndex(max(0, self.f_rad.findData(username or "")))
        self.f_rad.blockSignals(False)

    def new_exam(self, ask: bool = True):
        if ask and not self._confirm_discard():
            return
        me = self.user.username if self.user is not None and self.user.role == "radiologist" else ""
        last = self.report.get("modality") if self.report else "us"
        self.load(I.blank("", last or "us", "R", date.today().isoformat(), me))
        self.f_patient.setFocus()

    def open_report(self, report_id: int):
        try:
            r = self.store.get(report_id)
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return
        if r is None:
            QMessageBox.information(self, TITLE, "Izveštaj više ne postoji.")
            self.refresh_list()
            return
        self.load(r)

    def load(self, report: dict):
        self._loading = True
        try:
            self.report = report
            self.f_patient.setText(report.get("patient_id") or "")
            try:
                d = date.fromisoformat(report.get("exam_date") or "")
                self.f_date.setDate(QDate(d.year, d.month, d.day))
            except ValueError:
                self.f_date.setDate(QDate.currentDate())
            self._fill_radiologists(report.get("radiologist"))
            self.mod_buttons[report["modality"]].setChecked(True)
            self.side_buttons[report["side"]].setChecked(True)
            self.f_axilla.setChecked(bool(report.get("axilla")))
            self._build_form(report["modality"])
            self.form.load(report)
            self.map.set_side(report["side"])
            self.selected = (report.get("findings") or [{}])[0].get("n")
        finally:
            self._loading = False
        self.dirty = False
        self._apply_status()
        self._refresh()
        self.refresh_list()
        self.refresh_orders()

    def _build_form(self, modality: str):
        form = ReportForm(modality)
        form.changed.connect(self._changed)
        form.selected.connect(self.select_finding)
        form.place_new.connect(self._place_new)
        old = self.scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        self.scroll.setWidget(form)
        self.form = form

    def collect(self) -> dict:
        r = self.report
        r["patient_id"] = self.f_patient.text().strip()
        d = self.f_date.date()
        r["exam_date"] = date(d.year(), d.month(), d.day()).isoformat()
        r["radiologist"] = self.f_rad.currentData() or ""
        r["modality"] = next((k for k, b in self.mod_buttons.items() if b.isChecked()), r.get("modality"))
        r["side"] = next((k for k, b in self.side_buttons.items() if b.isChecked()), r.get("side"))
        r["axilla"] = self.f_axilla.isChecked()
        if self.form is not None:
            self.form.collect(r)
        return r

    def _modality_picked(self, key: str):
        if self._loading or self.form is None or key == self.form.modality:
            return
        r = self.collect()
        m_old = I.MODALITIES[self.form.modality]
        own = {f.key for f in m_old.technique + m_old.composition}
        if (r["findings"] or any(k in own for k in r["answers"])) and QMessageBox.question(
                self, "Metoda pregleda",
                f"Promeniti metodu u „{I.MODALITIES[key].label}”? Polja tehnike i sastava i opisi nalaza koji ne "
                "postoje u novoj metodi se brišu.") != QMessageBox.Yes:
            self._loading = True
            self.mod_buttons[self.form.modality].setChecked(True)
            self._loading = False
            return
        r["modality"] = key
        r["answers"] = {k: v for k, v in r["answers"].items() if k not in own}
        r["comments"] = {k: v for k, v in r["comments"].items() if k not in own}
        kinds = I.finding_kinds(key)
        for f in r["findings"]:
            if f.get("kind") not in kinds:
                f["kind"] = kinds[0]
        self._loading = True
        try:
            self._build_form(key)
            self.form.load(r)
        finally:
            self._loading = False
        self._changed()

    def _side_picked(self, side: str):
        if self._loading:
            return
        old = "L" if side == "R" else "R"
        for card in self.form.cards if self.form is not None else []:      # the quadrant follows the clock face
            v = card.collect()["values"]
            h, mm = I.clock_hours(v.get("clock")), I.number(v.get("nipple_mm"))
            if h is not None and v.get("quadrant") == I.quadrant_for(old, h, mm):
                card.set_values(quadrant=I.quadrant_for(side, h, mm))
        self.map.set_side(side)
        self._changed()

    def _changed(self):
        if self._loading:
            return
        self.dirty = True
        self._refresh()

    def _refresh(self):
        """The text, what is missing, the diagram and the status line – after every change."""
        r = self.collect()
        names = self._names()
        shown = r.get("report_text") if r.get("status") == "final" and r.get("report_text") else I.report_text(r, names)
        if self.text.toPlainText() != shown:
            self.text.setPlainText(shown)
        gaps = I.missing(r) if r.get("status") != "final" else []
        self.missing_list.clear()
        for key, text in gaps:
            it = QListWidgetItem(text)
            it.setData(Qt.UserRole, key)
            self.missing_list.addItem(it)
        if not gaps:
            it = QListWidgetItem("Sve obavezno je popunjeno." if r.get("status") != "final" else "Izveštaj je potpisan.")
            it.setFlags(Qt.NoItemFlags)
            self.missing_list.addItem(it)
        # warnings worth a look, which never stop the signature (Bojan 12 Dec 2026: "Warn, but allow signing")
        for key, text in (I.warnings(r) if r.get("status") != "final" else []):
            it = QListWidgetItem(text)
            it.setData(Qt.UserRole, key)
            self.missing_list.addItem(it)
        self.tabs.setTabText(2, f"Nedostaje ({len(gaps)})" if gaps else "Nedostaje")
        if self.form is not None:
            self.form.mark_missing({k for k, _t in gaps})
        self.map.set_points([I.map_point(r, f) for f in r.get("findings") or []], self.selected)
        status = I.STATUS_LABELS.get(r.get("status"), "")
        self.status_label.setText(f"Nedostaje obaveznih elemenata: {len(gaps)}   Status: {status}"
                                  + ("   (izmene nisu sačuvane)" if self.dirty else ""))

    def _apply_status(self):
        r = self.report
        final = r.get("status") == "final"
        edit = I.may_edit(self.user) and not self._locked
        for w in (self.f_patient, self.f_date, self.f_rad, self.f_axilla, *self.mod_buttons.values(),
                  *self.side_buttons.values()):
            w.setEnabled(edit and not final)
        if self.form is not None:
            self.form.set_read_only(final or not edit)
        self.a_new.setEnabled(edit)
        self.a_save.setEnabled(edit and not final)
        self.a_final.setEnabled(edit and not final)
        self.a_reopen.setVisible(final)
        self.a_reopen.setEnabled(final and I.may_reopen(self.user, r))
        self.a_pair.setEnabled(edit or bool(r.get("pair_id")))
        self.a_order.setEnabled(edit)
        self.order_new_btn.setEnabled(edit)
        self.place_btn.setEnabled(edit and not final)
        if final:
            when = r.get("finalized_at") or ""
            try:
                when = f"{datetime.fromisoformat(when):%d.%m.%Y. %H:%M}"
            except ValueError:
                pass
            self.state_banner.setText(f"Potpisan izveštaj ({self._names().get(r.get('finalized_by'), r.get('finalized_by'))},"
                                      f" {when}) – samo za čitanje.")
            self.state_banner.show()
        elif r.get("pair_id"):
            other = "leve" if r.get("side") == "R" else "desne"
            self.state_banner.setText(f"Izveštaj za {other} dojku istog pregleda je zaseban (spisak levo).")
            self.state_banner.show()
        else:
            self.state_banner.hide()
        if final and self.place_btn.isChecked():
            self.place_btn.setChecked(False)

    # ---------------------------------------------------------------- the diagram
    def select_finding(self, n: int | None):
        self.selected = n
        card = self.form.card(n) if self.form is not None and n is not None else None
        if card is not None:
            card.set_open(True)
            self.scroll.ensureWidgetVisible(card, 0, 40)
        self.tabs.setCurrentIndex(0)
        self._refresh()

    def _placing(self, on: bool):
        self.map.set_placing(on)
        if not on:
            self.place_new = False

    def _place_new(self):
        self.place_new = True
        self.tabs.setCurrentIndex(0)
        self.place_btn.setChecked(True)
        self.statusBar().showMessage("Kliknite na šemu dojke na mesto novog nalaza.", 8000)

    def _map_placed(self, hours: float, mm: float, basin: str):
        if self.form is None or self.report.get("status") == "final":
            return
        side = next((k for k, b in self.side_buttons.items() if b.isChecked()), "R")
        card = None if self.place_new else (self.form.card(self.selected) if self.selected else None)
        if basin:
            if card is None:
                kinds = I.finding_kinds(self.form.modality)
                card = self.form.add_finding(I.LN_KIND if I.LN_KIND in kinds else kinds[0])
            if card.finding.get("kind") != I.LN_KIND:
                self.statusBar().showMessage("Regija limfnih čvorova se upisuje samo nalazu „Limfni čvor”.", 6000)
                return
            card.set_values(ln_basin=basin)
        else:
            if card is None:
                card = self.form.add_finding()
            if card.finding.get("kind") == I.LN_KIND:
                self.statusBar().showMessage("Limfni čvor se postavlja na regiju (aksila, supraklavikularno, "
                                             "unutrašnji mamarni).", 6000)
                return
            mm5 = int(round(mm / 5.0) * 5)
            card.set_values(clock=I.clock_label(hours), nipple_mm=str(mm5),
                            quadrant=I.quadrant_for(side, round(hours * 2) / 2, mm5))
        self.selected = card.finding["n"]
        if self.place_new:
            self.place_new = False
            self.place_btn.setChecked(False)
        self.scroll.ensureWidgetVisible(card, 0, 40)
        self._refresh()

    def _missing_clicked(self, item):
        key = item.data(Qt.UserRole)
        if not key or self.form is None:
            return
        if key.startswith("f") and "." in key:
            try:
                n = int(key[1:].split(".", 1)[0])
            except ValueError:
                return
            card = self.form.card(n)
            if card is not None:
                card.set_open(True)
                row = card.rows.get(key.split(".", 1)[1])
                self.scroll.ensureWidgetVisible(row or card, 0, 60)
            return
        row = self.form.rows.get(key)
        target = row or {"findings": self.form.findings_group, "patient_id": self.f_patient}.get(key)
        if target is not None and target is not self.f_patient:
            self.scroll.ensureWidgetVisible(target, 0, 60)
        if key == "patient_id":
            self.f_patient.setFocus()

    # ---------------------------------------------------------------- actions
    def _confirm_discard(self) -> bool:
        if not self.dirty or self.report.get("status") == "final":
            return True
        b = QMessageBox.question(self, TITLE, "Izveštaj ima nesačuvane izmene. Sačuvati ih?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if b == QMessageBox.Save:
            return self.save()
        return b == QMessageBox.Discard

    def save(self, quiet: bool = False) -> bool:
        if not I.may_edit(self.user) or self._locked or self.report.get("status") == "final":
            return False
        r = self.collect()
        try:
            stored = self.store.save(r, self.user)
        except I.ConflictError as e:
            if not (quiet and lockguard.quiet_mode(self)):    # no box to whoever is at a locked PC (LOCK1)
                self._conflict(str(e))
            return False
        except I.ImagingError as e:
            if not quiet:
                QMessageBox.warning(self, "Sačuvaj", str(e))
            return False
        except storage.Errors:
            if not quiet:
                QMessageBox.information(self, "Sačuvaj", DB_AWAY)
            return False
        sel = self.selected
        self.load(stored)
        if sel:
            self.select_finding(sel)
        self.statusBar().showMessage("Izveštaj je sačuvan.", 4000)
        return True

    def _conflict(self, reason: str):
        box = QMessageBox(QMessageBox.Warning, "Izmene nisu sačuvane", reason, parent=self)
        box.setInformativeText("Vaš tekst izveštaja možete kopirati i otvoriti aktuelnu verziju.")
        copy = box.addButton("Kopiraj moj izveštaj", QMessageBox.AcceptRole)
        reload_ = box.addButton("Otvori aktuelnu verziju", QMessageBox.DestructiveRole)
        box.addButton("Zatvori", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is copy:
            QGuiApplication.clipboard().setText(self.text.toPlainText())
        elif box.clickedButton() is reload_ and self.report.get("id") is not None:
            self.dirty = False
            self.open_report(self.report["id"])

    def finalize(self):
        if not I.may_edit(self.user) or self.report.get("status") == "final":
            return
        r = self.collect()
        gaps = I.missing(r)
        if gaps:
            self.tabs.setCurrentIndex(2)
            QMessageBox.warning(self, "Finalizuj", "Izveštaj nije potpun. Nedostaje:\n• "
                                + "\n• ".join(t for _k, t in gaps[:12]))
            return
        if self.user is not None and not confirm_password(self, self.db.users, self.user,
                                                          "Potpisivanje BI-RADS izveštaja"):
            return
        try:
            stored = self.store.finalize(r, self.user, self._names())
        except I.ConflictError as e:
            self._conflict(str(e))
            return
        except I.ImagingError as e:
            QMessageBox.warning(self, "Finalizuj", str(e))
            return
        except storage.Errors:
            QMessageBox.information(self, "Finalizuj", DB_AWAY)
            return
        self.load(stored)
        self.statusBar().showMessage("Izveštaj je potpisan.", 5000)
        if stored.get("pair_id") is None and QMessageBox.question(
                self, "Druga dojka", "Napisati izveštaj za drugu dojku istog pregleda?") == QMessageBox.Yes:
            self.other_breast()

    def reopen(self):
        r = self.report
        if r.get("id") is None or not I.may_reopen(self.user, r):
            return
        reason, ok = QInputDialog.getText(self, "Izmeni izveštaj", "Razlog izmene potpisanog izveštaja:")
        if not ok:
            return
        try:
            self.load(self.store.reopen(r["id"], self.user, reason))
        except I.ImagingError as e:
            QMessageBox.warning(self, "Izmeni izveštaj", str(e))
        except storage.Errors:
            QMessageBox.information(self, "Izmeni izveštaj", DB_AWAY)

    def other_breast(self):
        r = self.report
        if r.get("pair_id"):
            if self._confirm_discard():
                self.open_report(r["pair_id"])
            return
        if self.dirty or r.get("id") is None:
            if r.get("status") != "final" and not self.save():
                return
        try:
            other = self.store.pair(self.report["id"], self.user)
        except I.ImagingError as e:
            QMessageBox.warning(self, "Izveštaj za drugu dojku", str(e))
            return
        except storage.Errors:
            QMessageBox.information(self, "Izveštaj za drugu dojku", DB_AWAY)
            return
        self.load(other)

    # ---------------------------------------------------------------- biopsy orders
    def _order_store(self):
        from .. import imaging_orders as O
        return O.OrderStore(self.db.conn)

    def refresh_orders(self):
        from .. import imaging_orders as O
        self.orders_list.clear()
        rid = self.report.get("id")
        try:
            orders = self._order_store().of_report(rid) if rid is not None else []
        except storage.Errors:
            orders = []
        from .. import order_links as L
        show_path = self.show_pathology
        for o in orders:
            text = f"{o['number']} · {o.get('finding') or ''} · {O.STAGES[o['stage']]}"
            if show_path and o["stage"] != "cancelled":
                try:
                    text += "\n" + L.signed_report(self.db.conn, L.IMG, o["id"])["line"]
                except storage.Errors:
                    pass
            it = QListWidgetItem(text)
            it.setData(Qt.UserRole, o)
            if o["stage"] == "cancelled":
                theme.set_item_tone(it, "muted")
            self.orders_list.addItem(it)
        if orders:
            self.orders_list.setCurrentRow(len(orders) - 1)
        if not orders:
            it = QListWidgetItem("Nema uputnica za ovaj izveštaj." if rid is not None else
                                 "Uputnica se pravi iz sačuvanog izveštaja.")
            it.setFlags(Qt.NoItemFlags)
            self.orders_list.addItem(it)
        self._order_picked()
        live = [o for o in orders if o["stage"] != "cancelled"]
        self.tabs.setTabText(3, f"Uputnice ({len(live)})" if live else "Uputnice")
        self.order_open_btn.setEnabled(bool(orders))
        self.order_print_btn.setEnabled(bool(orders))

    def _current_order(self) -> dict | None:
        it = self.orders_list.currentItem()
        return it.data(Qt.UserRole) if it is not None else None

    def new_order(self) -> bool:
        """„Uputnica za biopsiju…” of the selected finding (the report is saved first)."""
        from .imaging_orders import OrderDialog
        if not I.may_edit(self.user) or self._locked:
            return False
        if not (self.collect().get("findings") or []):
            QMessageBox.information(self, "Uputnica za biopsiju", "Uputnica se pravi za nalaz iz izveštaja: prvo "
                                    "dodajte nalaz (5. Nalazi).")
            return False
        if (self.dirty or self.report.get("id") is None) and self.report.get("status") != "final":
            if not self.save():
                return False
        d = OrderDialog(self.db, self.user, self.report, None, self.selected, parent=self)
        d.exec()
        self.refresh_orders()
        if d.saved:
            self.tabs.setCurrentIndex(3)
            self.statusBar().showMessage(f"Uputnica {d.order.get('number')} je sačuvana.", 5000)
        return d.saved

    def open_order(self, order: dict | None):
        from .imaging_orders import OrderDialog
        if not order:
            return
        fresh = self._order_store().get(order["id"]) or order
        report = self.store.get(fresh["report_id"]) or self.report
        OrderDialog(self.db, self.user, report, fresh, parent=self).exec()
        self.refresh_orders()

    def _print_order(self, what: str):
        from . import imaging_orders as OU
        o = self._current_order()
        if not o:
            return
        o = self._order_store().get(o["id"]) or o
        names = self._names()
        {"order": lambda: OU.print_order(self, o, names), "label": lambda: OU.print_label(self, o)}[what]()

    def _html(self) -> str:
        return I.report_html(self.collect(), self._names())

    def print_report(self):
        from PySide6.QtGui import QPageSize
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        from .lab_orders import _document
        printer = QPrinter(QPrinter.HighResolution)
        printer.setPageSize(QPageSize(QPageSize.A4))
        dlg = QPrintDialog(printer, self)
        dlg.setWindowTitle("Štampaj BI-RADS izveštaj")
        if dlg.exec() == QDialog.Accepted:
            _document(self._html()).print_(printer)

    def save_pdf(self):
        from .lab_orders import html_to_pdf
        r = self.collect()
        name = f"BI-RADS {r.get('patient_id') or 'izvestaj'} {r.get('side')} {r.get('exam_date')}.pdf"
        path, _ = QFileDialog.getSaveFileName(self, "Sačuvaj izveštaj kao PDF", name, "PDF (*.pdf)")
        if not path:
            return
        try:
            with open(path, "wb") as f:
                f.write(html_to_pdf(self._html()))
        except Exception as e:  # noqa: BLE001 - say what went wrong with the file
            QMessageBox.warning(self, "PDF", f"PDF nije sačuvan: {e}")
            return
        self.statusBar().showMessage(f"Sačuvano: {path}", 6000)

    def copy_report(self):
        QGuiApplication.clipboard().setText(self.text.toPlainText())
        self.statusBar().showMessage("Izveštaj je kopiran u clipboard.", 4000)

    def open_lirads(self):
        """„LI-RADS…”: the LI-RADS CT/MR window (sinoptik/ui/lirads_window.py), one per imaging window."""
        from . import lirads_window
        return lirads_window.open_window(self.db, self.user, self)

    # ---------------------------------------------------------------- who works here
    def show_orads(self):
        """O-RADS ultrazvuk (orads.py) in its own window, next to the BI-RADS reports of the centre."""
        if not ui_visible(self.user, "orads"):
            return
        from .orads_window import OradsWindow
        win = getattr(self, "_orads_win", None)
        if win is None:
            win = self._orads_win = OradsWindow(self.db, self.user, standalone=False, parent=self)
        win.show()
        win.raise_()
        win.activateWindow()

    def change_password(self):
        if self.user is not None and ChangePasswordDialog(self.db.users, self.user, self).exec():
            self.statusBar().showMessage("Lozinka je promenjena.", 4000)

    def _check_idle(self):
        if not self._locked and (datetime.now() - self.last_activity).total_seconds() > AUTO_LOCK_MINUTES * 60:
            self.lock()

    def _check_account(self):
        """The account may have been switched off or given another level meanwhile."""
        if not self.standalone or self.user is None or self._locked:
            return
        try:
            now = self.db.users.by_id(self.user.id)
        except storage.Errors:
            return
        if now is None or not now.active or now.role != self.user.role:
            if self.dirty and not self.save(quiet=True):
                from . import update_ui              # U2: kept on this PC, offered back at the next start
                update_ui.rescue(self)
            QMessageBox.information(self, TITLE, "Nalog pod kojim je prozor otvoren je isključen ili izmenjen. "
                                                 "Program se zatvara.")
            self.dirty = False
            self.close()

    def lock(self):
        """Auto-lock / Ctrl+L: the open report stays as it was and unlocks with the password."""
        if self._locked or self.user is None or not self.standalone:
            return
        self._locked = True
        note = ""
        while True:
            d = LoginDialog(self.db.users, self, "Zaključano", locked_user=self.user, note=note)
            ok = d.exec()
            self.last_activity = datetime.now()
            if ok:
                self._locked = False
                return
            # „Zatvori program”: this window and its LI-RADS and O-RADS windows close without questions, every
            # draft saved; a draft that cannot be saved keeps its window – and the lock comes back (LOCK1)
            self.close()
            if not self.isVisible():
                return
            note = LOCK_CLOSE_REFUSED

    def _save_for_close(self) -> bool:
        """The draft goes to the database without a question (lock, forced update); True when nothing is lost."""
        was, self._locked = self._locked, False          # save() refuses while locked – this is the program's own
        try:
            return self.save(quiet=True)
        finally:
            self._locked = was

    def closeEvent(self, e):
        watcher = getattr(self, "_update_watcher", None)
        mode = lockguard.quiet_mode(self)                    # locked, restarting, or closed by a locked parent
        lw = getattr(self, "_lirads_window", None)            # the LI-RADS window closes with this one
        if not lockguard.close_child(lw, mode):
            e.ignore()
            return
        orads = getattr(self, "_orads_win", None)          # an unsaved O-RADS report: asked (or saved) first
        if orads is not None and lockguard._alive(orads):
            orads._update_watcher = watcher
        if not lockguard.close_child(orads, mode):
            e.ignore()
            return
        if self.dirty and self.report.get("status") != "final":
            if mode:                        # the forced update or the lock: no questions, the draft is saved
                if not self._save_for_close():
                    if mode == lockguard.QUIET_LOCK:      # nothing is thrown away: the window stays, locked
                        e.ignore()
                        return
                    from . import update_ui          # U2: the forced update – kept on this PC, never dropped
                    update_ui.rescue(self)
                    self.dirty = False
            elif not self._confirm_discard():
                e.ignore()
                return
        self._list_timer.stop()
        if getattr(self, "_activity", None) is not None:
            QApplication.instance().removeEventFilter(self._activity)
        b = self.backups
        if self.standalone and b is not None and b.active and b.folder and b.needed():
            try:
                b.run("auto")
            except Exception:  # noqa: BLE001 - the copy is retried at the next exit; closing must not fail
                pass
        e.accept()
