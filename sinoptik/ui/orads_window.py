"""The O-RADS ultrasound window: ovaries and adnexa, O-RADS US v2022 (rules and store in sinoptik/orads.py).

Bojan, 10 Dec 2026: the reports are written by radiologists and gynaecologists. The gynaecologist's whole program
(standalone=True; level „Ginekolog”); the radiologist (and
the administrator) open it from the imaging centre window („O-RADS ultrazvuk…”), next to BI-RADS. Same frame as the
BI-RADS and TI-RADS windows: on the left the examinations (searched by the patient ID), in the middle the report –
patient ID, date, doctor – and its form, every field with its own comment; on the right the report text and what is
still missing, and the diagram („Šema”, v0.140.0): the uterus with both adnexa, where a click places the selected
lesion and sets its side (on screen only, never printed; sinoptik/ui/orads_map.py).

The program calculates each lesion's category; the doctor may change it only with a written reason. Advice lines are
ticked to print (all ticked when first offered). No risk percentage is shown unless the Administrator turned it on
(„Podešavanja ▾”, on screen only, never printed); no MKB-10 code; under 18 no category. Specialists only (Bojan,
10 Dec 2026): residents have no access.
"""
from __future__ import annotations

from datetime import date, datetime

from PySide6.QtCore import QDate, QEvent, QObject, QRegularExpression, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QCursor, QFont, QGuiApplication, QKeySequence, QRegularExpressionValidator
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDateEdit, QDialog, QFileDialog, QGridLayout,
                               QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy,
                               QSplitter, QTabWidget, QToolBar, QToolButton, QVBoxLayout, QWidget)

from .. import __version__, storage
from .. import orads as O
from .. import orads_orders as R
from ..auth import AUTO_LOCK_MINUTES, User, ui_visible
from . import appfilter
from . import theme
from . import lockguard
from .auth_dialogs import LOCK_CLOSE_REFUSED, ChangePasswordDialog, LoginDialog, confirm_password
from .orads_map import OradsMap, lesion_point
from .. import thyroid_lab as TL
from .thyroid_lab import LabSection, open_ranges
from .thyroid_window import FieldRow, _collect_rows, _sub, rec_line
from . import dbguard

TITLE = O.TITLE
LIST_REFRESH_MS = 20_000
DB_AWAY = "Baza trenutno nije dostupna, pa izmena nije sačuvana. Pokušajte ponovo za nekoliko trenutaka."
STATUS = {"draft": "Nacrt", "final": "Potpisan"}
DOCTOR_ROLES = ("radiologist", "gynecologist")


def set_badge(lab: QLabel, cat: int | None, report: dict | None = None) -> None:
    lab.setText(O.badge_text(cat, report))
    g = O.group(cat)
    if lab.property("cat") != g:
        lab.setProperty("cat", g)
        lab.style().unpolish(lab)
        lab.style().polish(lab)


def _badge() -> QLabel:
    lab = QLabel("O-RADS –")
    lab.setObjectName("biradsBadge")
    lab.setProperty("cat", "none")
    return lab


def _clear(layout) -> None:
    while layout.count():
        old = layout.takeAt(0).widget()
        if old is not None:
            old.hide()
            old.setParent(None)
            old.deleteLater()



def signed_note(now: str) -> str:
    """OW5: the note on the card of a signed report whose category would be calculated differently today."""
    return (f"Po današnjim pravilima bi bilo izračunato: {now}. Potpisan nalaz se ne menja – važi kategorija iz "
            "potpisanog teksta.")

class RecLines(QWidget):
    """Advice lines to tick (all ticked when first offered); the ticked texts are what prints."""
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(1)
        self.boxes: list[QCheckBox] = []
        self._key = None
        self._filling = False

    def fill(self, offered: list[tuple[str, str]], chosen: list[str]) -> None:
        key = (tuple(t for _c, t in offered), tuple(chosen))
        if key == self._key:
            return
        self._key = key
        self._filling = True
        try:
            _clear(self.box)
            self.boxes = []
            for _code, text in offered:
                row, b = rec_line(text)
                b.setProperty("line", text)
                b.setChecked(text in chosen)
                b.toggled.connect(lambda _on: None if self._filling else self.changed.emit())
                self.boxes.append(b)
                self.box.addWidget(row)
        finally:
            self._filling = False

    def chosen(self) -> list[str]:
        return [b.property("line") for b in self.boxes if b.isChecked()]

    def set_read_only(self, ro: bool):
        for b in self.boxes:
            b.setEnabled(not ro)


# ------------------------------------------------------------------------------------------------ one lesion
class LesionCard(QGroupBox):
    """One lesion: side, kind, size and the descriptors its kind needs (the others hidden); the calculated category
    and why; the doctor's category (changed only with a reason); the advice lines to tick."""
    changed = Signal()
    remove = Signal(object)
    show_on_map = Signal(object)               # v0.140.0: „Na šemi” – select this lesion on the diagram
    order = Signal(object)                     # v0.143.0: „Uputnica za patologiju…” of this lesion

    def __init__(self, lesion: dict, parent=None, kind: str = "us"):
        super().__init__(parent)
        self.lesion = lesion
        self.kind = kind                          # "us" or O.MR: which fields, rules and texts
        self.picked = False                       # the lesion selected on the diagram
        self.rows: dict[str, FieldRow] = {}
        self._risk = False
        v = QVBoxLayout(self)
        head = QHBoxLayout()
        self.badge = _badge()
        head.addWidget(self.badge)
        self.summary = QLabel()
        self.summary.setObjectName("hint")
        head.addWidget(self.summary, 1)
        self.map_btn = QPushButton("Na šemi")
        self.map_btn.setObjectName("labSmall")
        self.map_btn.setToolTip("Izaberi ovu promenu na šemi; klik na šemu upisuje njeno mesto i stranu")
        self.map_btn.clicked.connect(lambda: self.show_on_map.emit(self))
        head.addWidget(self.map_btn)
        self.order_btn = QPushButton("Uputnica za patologiju…")
        self.order_btn.setObjectName("labSmall")
        self.order_btn.setToolTip("Biopsija ove promene (Histolab) ili sadržaj ciste (Citologija); nalaz se prvo čuva")
        self.order_btn.clicked.connect(lambda: self.order.emit(self))
        self.order_btn.hide()
        head.addWidget(self.order_btn)
        self.remove_btn = QPushButton("Ukloni")
        self.remove_btn.setObjectName("labSmall")
        self.remove_btn.setToolTip("Ukloni ovu promenu iz nalaza")
        self.remove_btn.clicked.connect(lambda: self.remove.emit(self))
        head.addWidget(self.remove_btn)
        v.addLayout(head)
        self.orders_line = QLabel()               # v0.143.0: the orders of this lesion and their stage
        self.orders_line.setObjectName("hint")
        self.orders_line.setWordWrap(True)
        self.orders_line.hide()
        v.addWidget(self.orders_line)
        self.result_line = QLabel()               # v0.143.0: the diagnosis line of each signed case (no interpretation)
        self.result_line.setObjectName("labTag")
        self.result_line.setWordWrap(True)
        self.result_line.setToolTip("Potpisan izveštaj patologije slučaja povezanog sa uputnicom ove promene – "
                                    "dijagnoza kako je napisana; ceo izveštaj je na kartici „Patologija”")
        self.result_line.hide()
        v.addWidget(self.result_line)
        vals, coms = lesion.setdefault("values", {}), lesion.setdefault("comments", {})
        for f in O.lesion_fields({"modality": kind}):
            row = FieldRow(f)
            row.set_value(vals.get(f.key))
            row.set_comment(coms.get(f.key))
            row.changed.connect(self._row_changed)
            self.rows[f.key] = row
            v.addWidget(row)
        self.prior_line = QLabel()               # taken over from an earlier report: size then and now (screen only)
        self.prior_line.setObjectName("hint")
        self.prior_line.setWordWrap(True)
        self.prior_line.hide()
        v.addWidget(self.prior_line)
        v.addWidget(_sub("Skor" if kind == O.MR else "Kategorija"))
        self.calc_line = QLabel()
        self.calc_line.setWordWrap(True)
        v.addWidget(self.calc_line)
        g = QGridLayout()
        g.addWidget(QLabel("O-RADS MRI (lekar):" if kind == O.MR else "O-RADS (lekar):"), 0, 0)
        self.pick = QComboBox()
        self.pick.addItem("kao izračunato", None)
        for k in range(6):
            self.pick.addItem(f"O-RADS {k} – {O.LABELS[k]}", k)
        self.pick.setCurrentIndex(max(0, self.pick.findData(lesion.get("final"))))
        self.pick.currentIndexChanged.connect(self._pick_changed)
        g.addWidget(self.pick, 0, 1)
        self.reason = QLineEdit(lesion.get("reason") or "", placeholderText="razlog promene izračunate kategorije")
        self.reason.textEdited.connect(lambda _t: self._pick_changed())
        g.addWidget(self.reason, 0, 2)
        g.setColumnStretch(2, 1)
        v.addLayout(g)
        self.rec_head = _sub("Preporuka (štiklirane rečenice idu u nalaz)")
        v.addWidget(self.rec_head)
        self.recs = RecLines()
        self.recs.changed.connect(self._rec_changed)
        v.addWidget(self.recs)
        self.rec_row = QWidget()                  # O-RADS MRI: no advice lines (one free-text field per report)
        orow = QHBoxLayout(self.rec_row)
        orow.setContentsMargins(0, 0, 0, 0)
        orow.addWidget(QLabel("Druga preporuka:"))
        self.rec_other = QLineEdit(lesion.get("rec_other") or "")
        self.rec_other.textEdited.connect(lambda _t: self._rec_changed())
        orow.addWidget(self.rec_other, 1)
        v.addWidget(self.rec_row)
        mri = kind == O.MR
        for w in (self.rec_head, self.recs, self.rec_row):
            w.setVisible(not mri)
        if mri:
            self.pick.setItemText(0, "kao izračunato")
            for k in range(6):
                self.pick.setItemText(k + 1, f"O-RADS MRI {k} – {O.MR_LABELS[k]}")

    def _row_changed(self):
        self.collect()
        self.changed.emit()

    def set_orders(self, lines: list[str], results: list[str]):
        """v0.143.0: the lesion's orders (number, kind, stage) and the result of each signed case."""
        self.orders_line.setText("\n".join(lines))
        self.orders_line.setVisible(bool(lines))
        self.result_line.setText("\n".join(f"Patologija – {r}" for r in results))
        self.result_line.setVisible(bool(results))

    def _pick_changed(self, *_a):
        self.lesion["final"] = self.pick.currentData()
        self.lesion["reason"] = self.reason.text().strip()
        self.changed.emit()

    def _rec_changed(self):
        self.lesion["rec_auto"] = False
        self.lesion["rec"] = self.recs.chosen()
        self.lesion["rec_other"] = self.rec_other.text().strip()
        self.changed.emit()

    def collect(self) -> dict:
        self.lesion["values"], self.lesion["comments"] = _collect_rows(self.rows)
        return self.lesion

    def refresh(self, report: dict, risk: bool):
        x, v = self.lesion, self.lesion.get("values") or {}
        self.setTitle(f"Promena {x.get('n')}" + (" – izabrana na šemi" if self.picked else ""))
        kind_key = "mr_kind" if self.kind == O.MR else "kind"
        kind = v.get(kind_key)
        need = set(O.lesion_needs(v, report))
        for key, row in self.rows.items():
            row.setVisible(key in need or (not kind and key in ("side", kind_key)))
        child = O.is_child(report)
        calc, why = O.category(v, report)
        final = O.final_category(x, report)
        if report.get("status") == "final" and "calc" in x and not child:
            # OW5 (decision 7): a signed report shows the category it was signed with (calculated at its last
            # save); today's calculation is only a note when it differs – nothing is changed
            now, calc = calc, x.get("calc")
            f = x.get("final")
            final = f if isinstance(f, int) and 0 <= f <= 5 else calc
            if now != calc:
                why = signed_note(O.cat_text(now, risk, report) if now is not None else "–")
        set_badge(self.badge, final, report)
        prior = "" if self.kind == O.MR else O.growth_text(report, x)
        self.prior_line.setText(prior)
        self.prior_line.setVisible(bool(prior))
        self.summary.setText(", ".join(s for s in (O.SIDE_WORD.get(v.get("side"), ""),
                                                   O.label_of(O.MR_KIND if self.kind == O.MR else O.KIND, kind),
                                                   f"{v['size_mm']} mm" if v.get("size_mm") else "") if s))
        if child:
            self.calc_line.setText(O.NOT_SCORED)
        elif calc is None:
            self.calc_line.setText(f"Izračunato: – ({why})")
        else:
            self.calc_line.setText(f"Izračunato: {O.cat_text(calc, risk, report)}. {why}")
        self.pick.setEnabled(not child and self._editable)
        self.reason.setVisible(isinstance(x.get("final"), int) and x.get("final") != calc)
        offered = O.offered(report, x)
        if x.get("rec_auto", True) and report.get("status") != "final":     # a signed report keeps its advice
            x["rec"] = O.default_rec(offered)
        self.recs.fill(offered, list(x.get("rec") or []))
        self.recs.set_read_only(not self._editable)

    _editable = True

    def set_read_only(self, ro: bool):
        self._editable = not ro
        for row in self.rows.values():
            row.setEnabled(not ro)
        for w in (self.pick, self.reason, self.rec_other, self.remove_btn):
            w.setEnabled(not ro)
        self.recs.set_read_only(ro)

    def set_missing(self, keys: set[str]):
        n = self.lesion.get("n")
        for k, row in self.rows.items():
            row.set_missing(f"l{n}.{k}" in keys)


# ------------------------------------------------------------------------------------------------ the form
class ReportForm(QWidget):
    """The form of one kind of report: O-RADS ultrasound ("us") or O-RADS MRI (O.MR; no markers, no advice lines,
    a free-text recommendation). The window makes a new form when it opens a report of the other kind."""
    changed = Signal()
    selected = Signal(int)                     # v0.140.0: a lesion's „Na šemi”, or a lesion just added
    order = Signal(object)                     # v0.143.0: lesion n („Uputnica za patologiju…”), None: the ascites
    take_over = Signal()                       # „Preuzmi iz ranijeg nalaza…” (ultrasound only)

    def __init__(self, parent=None, kind: str = "us"):
        super().__init__(parent)
        self.kind = kind
        mri = kind == O.MR
        self.rows: dict[str, FieldRow] = {}
        self.cards: list[LesionCard] = []
        self.report: dict = O.blank(kind=kind)
        self._read_only = False
        v = QVBoxLayout(self)
        v.addWidget(self._group("Pregled", O.MR_EXAM if mri else O.EXAM))
        self.meno_note = QLabel()
        self.meno_note.setObjectName("hint")
        self.meno_note.setWordWrap(True)
        self.meno_note.hide()
        self.exam_box.layout().addWidget(self.meno_note)
        self.protocol_note = QLabel()              # O-RADS MRI: missing sequences, no contrast, acute (on screen)
        self.protocol_note.setObjectName("banner")
        self.protocol_note.setWordWrap(True)
        self.protocol_note.hide()
        self.exam_box.layout().addWidget(self.protocol_note)
        self.lab_ranges = lambda: TL.defaults(O.LAB_ANALYTES)    # the window gives the Administrator's list
        self.lab = LabSection(title=O.LAB_TITLE, hint=O.LAB_HINT)
        self.lab.changed.connect(self.changed)
        v.addWidget(self.lab)
        self.lab.setVisible(not mri)
        self.lesions_group = QGroupBox("Promene na jajnicima i adneksama")
        lv = QVBoxLayout(self.lesions_group)
        self.no_lesions = QCheckBox("Bez promena na jajnicima i adneksama (O-RADS 1)")
        self.no_lesions.toggled.connect(self._no_lesions)
        lv.addWidget(self.no_lesions)
        self.cards_box = QVBoxLayout()
        lv.addLayout(self.cards_box)
        self.add_btn = QPushButton("Dodaj promenu")
        self.add_btn.clicked.connect(lambda: self.selected.emit(self.add_lesion().lesion["n"]))
        self.take_btn = QPushButton("Preuzmi iz ranijeg nalaza…")
        self.take_btn.setToolTip("Promene iz ranijeg potpisanog O-RADS ultrazvučnog nalaza iste pacijentkinje: opis se "
                                 "preuzima za proveru, veličina se meri ponovo, a ranija veličina ostaje za poređenje")
        self.take_btn.clicked.connect(self.take_over)
        self.take_btn.setVisible(not mri)
        brow = QHBoxLayout()
        brow.addWidget(self.add_btn)
        brow.addWidget(self.take_btn)
        brow.addStretch(1)
        lv.addLayout(brow)
        v.addWidget(self.lesions_group)
        v.addWidget(self._group("Peritoneum", O.MR_PERITONEUM if mri else O.PERITONEUM, attr="peri_box"))
        self.peri_note = QLabel()
        self.peri_note.setObjectName("banner")
        self.peri_note.setWordWrap(True)
        self.peri_note.hide()
        self.peri_box.layout().addWidget(self.peri_note)
        prow = QHBoxLayout()                       # v0.143.0: the ascites to cytology, and its orders
        self.fluid_btn = QPushButton("Uputnica za citologiju ascitesa…")
        self.fluid_btn.setObjectName("labSmall")
        self.fluid_btn.setToolTip("Ascites ili peritonealna tečnost na Citologiju (serozne tečnosti); nalaz se prvo čuva")
        self.fluid_btn.clicked.connect(lambda: self.order.emit(None))
        self.fluid_btn.hide()
        prow.addWidget(self.fluid_btn)
        prow.addStretch(1)
        self.peri_box.layout().addLayout(prow)
        self.fluid_orders = QLabel()
        self.fluid_orders.setObjectName("hint")
        self.fluid_orders.setWordWrap(True)
        self.fluid_orders.hide()
        self.peri_box.layout().addWidget(self.fluid_orders)
        self.fluid_result = QLabel()
        self.fluid_result.setObjectName("labTag")
        self.fluid_result.setWordWrap(True)
        self.fluid_result.hide()
        self.peri_box.layout().addWidget(self.fluid_result)
        self._order_allowed = False
        self._orders: tuple[dict, dict] = ({}, {})
        self.rec_group = QGroupBox("Preporuka za ceo nalaz (štiklirane rečenice idu u nalaz)")
        rv = QVBoxLayout(self.rec_group)
        self.report_recs = RecLines()
        self.report_recs.changed.connect(self._report_rec_changed)
        rv.addWidget(self.report_recs)
        v.addWidget(self.rec_group)
        v.addWidget(self._group("Preporuka i zaključak" if mri else "Zaključak",
                                O.MR_REPORT if mri else (O.CONCLUSION,), attr="concl_box"))
        v.addStretch(1)

    def _group(self, title, fields, attr="exam_box") -> QGroupBox:
        box = QGroupBox(title)
        lay = QVBoxLayout(box)
        lay.setSpacing(2)
        for f in fields:
            row = FieldRow(f)
            row.changed.connect(self._row_changed)
            self.rows[f.key] = row
            lay.addWidget(row)
        setattr(self, attr, box)
        return box

    def _row_changed(self):
        self.changed.emit()

    def _no_lesions(self, on: bool):
        self.add_btn.setEnabled(not on and not self._read_only)
        self.take_btn.setEnabled(not on and not self._read_only)
        self.changed.emit()

    def _report_rec_changed(self):
        self.report["report_rec_auto"] = False
        self.report["report_rec"] = self.report_recs.chosen()
        self.changed.emit()

    def _card(self, lesion: dict) -> LesionCard:
        card = LesionCard(lesion, kind=self.kind)
        card.changed.connect(self.changed)
        card.remove.connect(self.remove_lesion)
        card.show_on_map.connect(lambda c: self.selected.emit(c.lesion.get("n")))
        card.order.connect(lambda c: self.order.emit(c.lesion.get("n")))
        card.order_btn.setVisible(self._order_allowed)
        lines, results = self._orders
        card.set_orders(lines.get(lesion.get("n")) or [], results.get(lesion.get("n")) or [])
        self.cards.append(card)
        self.cards_box.addWidget(card)
        return card

    def add_lesion(self, values: dict | None = None) -> LesionCard:
        n = max((c.lesion.get("n") or 0 for c in self.cards), default=0) + 1
        x = O.new_lesion(n)
        x["values"].update(values or {})
        card = self._card(x)
        self.no_lesions.setChecked(False)
        self.changed.emit()
        return card

    def add_taken(self, lesions: list[dict]) -> list[LesionCard]:
        """Lesions taken over from an earlier report (O.take_over), numbered after the ones already here."""
        start = max((c.lesion.get("n") or 0 for c in self.cards), default=0)
        cards = []
        for i, x in enumerate(lesions, 1):
            x["n"] = start + i
            cards.append(self._card(x))
        if cards:
            self.no_lesions.setChecked(False)
            self.changed.emit()
        return cards

    def remove_lesion(self, card: LesionCard):
        if card in self.cards:
            self.cards.remove(card)
            card.hide()
            card.setParent(None)
            card.deleteLater()
            for i, c in enumerate(self.cards, 1):
                c.lesion["n"] = i
            self.changed.emit()

    def card(self, n: int | None) -> LesionCard | None:
        return next((c for c in self.cards if c.lesion.get("n") == n), None)

    def set_order_allowed(self, on: bool):
        """v0.143.0: „Uputnica za patologiju…” on each lesion and the ascites button (who may order)."""
        self._order_allowed = on
        self.fluid_btn.setVisible(on)
        for c in self.cards:
            c.order_btn.setVisible(on)

    def set_orders(self, lines: dict, results: dict):
        """{lesion n (None: the ascites): [order lines]} and {n: [result lines]} under the cards."""
        self._orders = (lines, results)
        for c in self.cards:
            n = c.lesion.get("n")
            c.set_orders(lines.get(n) or [], results.get(n) or [])
        self.fluid_orders.setText("\n".join(lines.get(None) or []))
        self.fluid_orders.setVisible(bool(lines.get(None)))
        self.fluid_result.setText("\n".join(f"Patologija – {r}" for r in results.get(None) or []))
        self.fluid_result.setVisible(bool(results.get(None)))

    def load(self, report: dict):
        self.report = report
        a, c = report.get("answers") or {}, report.get("comments") or {}
        for k, row in self.rows.items():
            row.set_value(a.get(k))
            row.set_comment(c.get(k))
        for card in self.cards:
            card.hide()
            card.setParent(None)
            card.deleteLater()
        self.cards = []
        for x in O.renumber(list(report.get("lesions") or [])):
            self._card(x)
        self.no_lesions.blockSignals(True)
        self.no_lesions.setChecked(bool(report.get("no_lesions")))
        self.no_lesions.blockSignals(False)
        self.report_recs._key = None
        self.lab.set_rows(TL.form_rows(report.get("lab"), self.lab_ranges()))

    def collect(self, report: dict) -> dict:
        report["answers"], report["comments"] = _collect_rows(self.rows)
        report["lesions"] = [c.collect() for c in self.cards]
        report["no_lesions"] = self.no_lesions.isChecked() and not self.cards
        report["lab"] = [] if self.kind == O.MR else self.lab.rows()
        report.setdefault("report_rec_auto", True)
        if report.get("report_rec_auto", True):
            report["report_rec"] = O.default_rec(O.report_offered(report))
        return report

    def refresh(self, report: dict, risk: bool):
        self.report = report
        a = report.get("answers") or {}
        _cls, how = (O.mr_meno if self.kind == O.MR else O.meno_class)(report)
        self.meno_note.setText(O.NOT_SCORED if O.is_child(report) else how)
        self.meno_note.setVisible(bool(self.meno_note.text()))
        explained = a.get("other_cause") == "yes"
        for key in ("other_cause", "cause_text"):
            if key in self.rows:
                self.rows[key].setVisible(O.peritoneal_finding(report) and (key == "other_cause" or explained))
        if self.kind == O.MR:
            gone = O.mr_protocol_missing(report) if O.as_list(a.get("sequences")) else []
            notes = []
            if gone:
                notes.append("Minimalni protokol nije ispunjen – nedostaje: " + "; ".join(gone) + ".")
            if a.get("contrast") == "none":
                notes.append(O.MR_NO_CONTRAST)
            elif a.get("contrast") == "nondce":
                notes.append("Bez dinamskog snimanja tačnost je manja; skor 3 za solidno tkivo nije moguć.")
            if O.ticked(a.get("acute")):
                notes.append(O.MR_NOT_APPLIED)
            self.protocol_note.setText("\n".join(notes))
            self.protocol_note.setVisible(bool(notes))
        note = O.peritoneal_note(report)
        self.peri_note.setText(note)
        self.peri_note.setVisible(bool(note))
        for card in self.cards:
            card.refresh(report, risk)
        offered = O.report_offered(report)
        self.report_recs.fill(offered, list(report.get("report_rec") or []))
        self.report_recs.set_read_only(self._read_only)
        self.rec_group.setVisible(bool(offered))

    def set_read_only(self, ro: bool):
        self._read_only = ro
        for row in self.rows.values():
            row.setEnabled(not ro)
        self.no_lesions.setEnabled(not ro)
        self.lab.setEnabled(not ro)
        self.add_btn.setEnabled(not ro and not self.no_lesions.isChecked())
        self.take_btn.setEnabled(not ro and not self.no_lesions.isChecked())
        for c in self.cards:
            c.set_read_only(ro)
        self.report_recs.set_read_only(ro)

    def mark_missing(self, keys: set[str]):
        for k, row in self.rows.items():
            row.set_missing(k in keys)
        for c in self.cards:
            c.set_missing(keys)


class _Activity(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.Wheel):
            self.window.last_activity = datetime.now()
        return False


# ------------------------------------------------------------------------------------------------ the window
class OradsWindow(QMainWindow):
    RESCUE_KIND = "orads"           # U2: a draft that cannot be saved quietly is kept on this PC (update_ui.rescue)

    def __init__(self, db, user: User | None, standalone: bool = True, parent=None, backups=None):
        super().__init__(parent)
        if parent is not None:
            self.setWindowFlag(Qt.Window, True)
        self.db, self.user, self.standalone, self.backups = db, user, standalone, backups
        self.store = O.OradsStore(db.conn)
        self.report: dict = O.blank()
        self.dirty = False
        self._loading = False
        self._locked = False
        self._stamp = None
        self.selected: int | None = None             # v0.140.0: the lesion selected on the diagram
        self._results: dict = {}                     # v0.143.0: {lesion n: [result lines]} of the signed cases
        self._orders_stamp = None
        self.risk = O.show_risk(db)
        self.last_activity = datetime.now()
        self.setWindowTitle(f"BRPIS – {TITLE}")
        self.resize(1500, 960)
        self._build_toolbar()
        self._build_ui()
        self.refresh_list()
        self.new_exam(ask=False)
        self._list_timer = QTimer(self, interval=LIST_REFRESH_MS)
        self._list_timer.timeout.connect(self._tick)
        self._list_timer.start()
        if standalone:
            from . import live as live_ui
            self._live = live_ui.shared(db)
            self._live.set_user(user)
        if standalone and user is not None:
            self._activity = _Activity(self)
            appfilter.install(self._activity, appfilter.ACTIVITY)
            self._idle = QTimer(self, interval=30_000)
            self._idle.timeout.connect(self._check_idle)
            self._idle.start()

    # ---------------------------------------------------------------- building
    def _build_toolbar(self):
        tb = QToolBar(TITLE)
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.addToolBar(tb)
        title = QLabel(f" {'O-RADS ultrazvuk i MR' if O.may_mri(self.user) else TITLE} ")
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
        self.a_new = act("Novi pregled", lambda: self.new_exam(), "Ctrl+N",
                         tip="Novi O-RADS ultrazvučni pregled (Ctrl+N)")
        self.a_new_mr = act("Novi MR pregled", lambda: self.new_exam(kind=O.MR), "Ctrl+Shift+N",
                            tip="Novi O-RADS MRI nalaz – radiolog i administrator (Ctrl+Shift+N)")
        self.a_new_mr.setVisible(O.may_mri(self.user))
        self.a_save = act("Sačuvaj", lambda: self.save(), "Ctrl+S")
        self.a_final = act("Finalizuj", self.finalize, "Ctrl+Shift+F",
                           tip="Potpisuje nalaz (traži se vaša BRPIS lozinka)")
        self.a_reopen = act("Izmeni nalaz", self.reopen,
                            tip=f"Potpisan nalaz menja lekar koji ga je potpisao (do {O.REOPEN_DAYS} dana) ili "
                                "administrator, uz razlog")
        tb.addSeparator()
        pmenu = QMenu(self)
        pmenu.addAction("Štampaj nalaz…", self.print_report)
        pmenu.addAction("Sačuvaj nalaz kao PDF…", self.save_pdf)
        self.print_btn = QToolButton(text="Štampa ▾")
        self.print_btn.setMenu(pmenu)
        self.print_btn.setPopupMode(QToolButton.InstantPopup)
        self.a_print = tb.addWidget(self.print_btn)
        self.a_print.setVisible(ui_visible(self.user, "orads_print") and O.may_print(self.user))
        self.a_copy = act("Kopiraj nalaz", self.copy_report, "Ctrl+Shift+C")
        if self.user is None or self.user.can("manage"):
            smenu = QMenu(self)
            self.a_risk = smenu.addAction("Prikaži rizik maligniteta na ekranu (ne štampa se)")
            self.a_risk.setCheckable(True)
            self.a_risk.setChecked(self.risk)
            self.a_risk.toggled.connect(self.set_risk)
            self.a_ranges = smenu.addAction(O.LAB_RANGES_TITLE + "…", self.edit_ranges)
            sbtn = QToolButton(text="Podešavanja ▾")
            sbtn.setToolTip("Važi za sve računare (administrator)")
            sbtn.setMenu(smenu)
            sbtn.setPopupMode(QToolButton.InstantPopup)
            tb.addWidget(sbtn)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        if self.user is not None and self.standalone:
            umenu = QMenu(self)
            umenu.addAction("Promeni lozinku…", self.change_password)
            umenu.addAction("Zaključaj (Ctrl+L)", self.lock, QKeySequence("Ctrl+L"))
            theme.add_menu(umenu, lambda: self.user)
            umenu.addSeparator()
            umenu.addAction(f"BRPIS {__version__} – Patološki informacioni sistem").setEnabled(False)
            ubtn = QToolButton(text=f"{self.user.display} · {self.user.role_label} ▾")
            ubtn.setMenu(umenu)
            ubtn.setPopupMode(QToolButton.InstantPopup)
            tb.addWidget(ubtn)
        self.toolbar = tb

    def _build_ui(self):
        split = QSplitter()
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
        mid = QWidget()
        mv = QVBoxLayout(mid)
        mv.setContentsMargins(0, 0, 0, 0)
        mv.addWidget(self._build_header())
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        mv.addWidget(self.scroll, 1)
        split.addWidget(mid)
        self.tabs = QTabWidget()
        self.text = QPlainTextEdit(readOnly=True)
        self.text.setFont(QFont("Consolas", 9))
        self.tabs.addTab(self.text, "Nalaz")
        self.map_panel = self._build_map_panel()
        self.tabs.addTab(self.map_panel, "Šema")
        self.missing_list = QListWidget()
        self.missing_list.itemActivated.connect(self._missing_clicked)
        self.missing_list.itemClicked.connect(self._missing_clicked)
        self.tabs.addTab(self.missing_list, "Nedostaje")
        self.path_tab = None
        if self._sees_pathology():                   # v0.143.0: the signed report of the case of each order
            self.path_tab = self._build_path_tab()
            self.tabs.addTab(self.path_tab, "Patologija")
        self.tabs.setMaximumWidth(560)
        split.addWidget(self.tabs)
        split.setSizes([220, 900, 480])
        split.setStretchFactor(1, 1)
        self.setCentralWidget(split)
        self.status_label = QLabel()
        self.statusBar().addWidget(self.status_label, 1)
        self._make_form("us")

    def _make_form(self, kind: str):
        """A new form for this kind of report (ultrasound or MRI); the old one is dropped."""
        self.form = ReportForm(kind=kind)
        self.form.lab_ranges = self._lab_ranges          # the Administrator's CA-125 / HE4 reference ranges
        self.form.changed.connect(self._changed)
        self.form.selected.connect(lambda n: self.select_lesion(n))
        self.form.order.connect(self.order_pathology)
        self.form.take_over.connect(lambda: self.take_over_lesions())
        old = self.scroll.takeWidget()
        self.scroll.setWidget(self.form)
        if old is not None:
            old.deleteLater()

    def _build_map_panel(self) -> QWidget:
        """v0.140.0: the diagram – uterus with both adnexa, front view; a click places the selected lesion (a new one
        when none is selected) and sets its side; a click on a marker selects the lesion. On screen only."""
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        self.place_btn = QPushButton("Postavi klikom")
        self.place_btn.setCheckable(True)
        self.place_btn.setChecked(True)
        self.place_btn.setToolTip("Klik na šemu upisuje mesto i stranu izabrane promene; klik na oznaku bira promenu")
        self.place_btn.toggled.connect(lambda _on: self._placing())
        top.addWidget(self.place_btn)
        self.map_new_btn = QPushButton("Nova promena")
        self.map_new_btn.setToolTip("Dodaje novu promenu; sledeći klik na šemu upisuje njeno mesto i stranu")
        self.map_new_btn.clicked.connect(self._map_new)
        top.addWidget(self.map_new_btn)
        self.map_pick_label = QLabel()
        self.map_pick_label.setObjectName("hint")
        top.addWidget(self.map_pick_label, 1)
        v.addLayout(top)
        self.map = OradsMap()
        self.map.placed.connect(self._map_placed)
        self.map.picked.connect(lambda n: self.select_lesion(n, show_map=False))
        v.addWidget(self.map, 1)
        leg = QHBoxLayout()
        self.map_legend = []
        for k in (2, 3, 4, 5):
            sw = QLabel()
            sw.setObjectName("biradsBadge")
            sw.setProperty("cat", O.group(k))
            leg.addWidget(sw)
            self.map_legend.append((k, sw))
        leg.addStretch(1)
        v.addLayout(leg)
        hint = QLabel("Šema je pogled spreda: desna strana pacijentkinje je levo. Klik upisuje mesto i stranu "
                      "izabrane promene (sredina = materica: središnje / nejasno); klik na oznaku bira promenu u "
                      "obrascu. Oznake su numerisane kao promene, boja prema kategoriji. Šema se ne štampa.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        return w

    # ---------------------------------------------------------------- v0.143.0: orders to pathology
    def _sees_pathology(self) -> bool:
        return ui_visible(self.user, "orads_pathology")

    def _may_order(self) -> bool:
        return R.may_order_report(self.user, self.report) and ui_visible(self.user, "orads_order")

    def _series(self) -> str:
        """GIN on the Ginekolog workplace (the gynaecologist, or the Administrator on that PC), else IMG."""
        from .. import workplace
        return R.series_for(self.user, gynecology=workplace.current_role() == workplace.GYNECOLOGY)

    def _build_path_tab(self) -> QWidget:
        """„Patologija”: the signed pathology report of the case linked to an order of this report, read only."""
        from .pathology_panel import PathologyPanel
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 4, 4, 4)
        row = QHBoxLayout()
        row.addWidget(QLabel("Uputnica:"))
        self.path_pick = QComboBox()
        self.path_pick.currentIndexChanged.connect(self._path_picked)
        row.addWidget(self.path_pick, 1)
        v.addLayout(row)
        self.path_panel = PathologyPanel(self.db, R.ORADS, self._names())
        v.addWidget(self.path_panel, 1)
        self._path_orders: list[dict] = []
        return w

    def _fill_path_pick(self, orders: list[dict]):
        keep = self.path_pick.currentData()
        self._path_orders = [o for o in orders if o["stage"] != "cancelled"]
        self.path_pick.blockSignals(True)
        self.path_pick.clear()
        for o in self._path_orders:
            where = f"promena {o['lesion_n']}" if o.get("lesion_n") is not None else "ascites"
            self.path_pick.addItem(f"{o['number']} · {where} · {R.kind_word(o)} · {R.STAGES.get(o['stage'], '')}",
                                   o["id"])
        i = self.path_pick.findData(keep) if keep is not None else -1
        self.path_pick.setCurrentIndex(i if i >= 0 else (0 if self._path_orders else -1))
        self.path_pick.blockSignals(False)
        self.path_pick.setEnabled(bool(self._path_orders))
        self._path_picked()

    def _path_picked(self, _i=None):
        i = self.path_pick.currentIndex()
        o = self._path_orders[i] if 0 <= i < len(self._path_orders) else None
        if o is not None or self.path_panel.order is not None:
            self.path_panel.set_order(o)
        if o is None:
            self.path_panel.line.setText("Za ovaj pregled nema uputnica za patologiju." if self.report.get("id")
                                         else "Sačuvajte nalaz; uputnice za patologiju su pri promenama i ascitesu.")

    def _load_orders(self):
        """Under each lesion card (and the ascites): its orders with their stage, and the diagnosis line of each
        signed case; the markers of the diagram; the picker of „Patologija”."""
        lines: dict = {}
        results: dict = {}
        orders: list[dict] = []
        rid = self.report.get("id")
        sees = self._sees_pathology()
        if rid is not None:
            try:
                orders = R.OradsOrderStore(self.db.conn).of_report(rid)
                for o in orders:
                    text = R.stage_line(o)
                    if o["stage"] == "received":
                        from .. import order_links as L
                        text += " · " + L.order_case_text(self.db.conn, R.ORADS, o["id"])
                    lines.setdefault(o.get("lesion_n"), []).append(text)
                if sees:
                    results = R.results_of_report(self.db.conn, rid, getattr(self.db, "protocols", None))
            except storage.Errors:
                lines, results, orders = {}, {}, []
        self._results = results
        self.form.set_orders(lines, results)
        self._refresh_map(self.collect())
        if sees and self.path_tab is not None:
            self._fill_path_pick(orders)

    def _pick_order(self, orders: list[dict]):
        """An open order of the lesion exists: which one to open, or a new one (None); False: nothing."""
        menu = QMenu(self)
        for o in orders:
            menu.addAction(f"Otvori {o['number']} ({R.kind_word(o)})").setData(o["id"])
        menu.addSeparator()
        new = menu.addAction("Nova uputnica…")
        chosen = menu.exec(QCursor.pos())
        if chosen is None:
            return False
        if chosen is new:
            return None
        return next((o for o in orders if o["id"] == chosen.data()), False)

    def order_pathology(self, n: int | None):
        """„Uputnica za patologiju…” on a lesion card (n) or for the ascites (None): the report is saved first (the
        order needs it), then the order dialog; with an open order of the lesion the doctor picks it or a new one."""
        if not self._may_order():
            return
        if self.report.get("status") != "final" and (self.report.get("id") is None or self.dirty):
            if not self.save():
                return
        if self.report.get("id") is None:
            return
        from .orads_orders import OradsOrderDialog
        try:
            store = R.OradsOrderStore(self.db.conn)
            report = self.store.get(self.report["id"])
            mine = [o for o in store.of_report(self.report["id"]) if o.get("lesion_n") == n
                    and o["stage"] in R.WAITING]
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return
        order = None
        if mine:
            order = self._pick_order(mine)
            if order is False:
                return
        kind = R.BIOPSY if n is not None else R.FLUID
        dlg = OradsOrderDialog(self.db, self.user, report, order=order, n=n, kind=kind,
                               fluid="" if n is not None else R.ASCITES, series=self._series(), parent=self)
        dlg.exec()
        self._load_orders()

    def take_over_lesions(self, report_id: int | None = None) -> int:
        """„Preuzmi iz ranijeg nalaza…”: the lesions of an earlier signed O-RADS ultrasound report of the same patient
        come into this report (O.take_over); the earlier report does not change. Returns how many were taken."""
        if not self._editable() or O.is_mri(self.report):
            return 0
        r = self.collect()
        try:
            earlier = self.store.earlier_for(r)
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return 0
        if not earlier:
            QMessageBox.information(self, TITLE, "Za ovaj ID pacijenta nema ranijeg potpisanog O-RADS ultrazvučnog "
                                                 "nalaza sa promenama (upišite ID pacijenta i datum pregleda).")
            return 0
        if report_id is None:
            names = [f"{O.date_sr(e.get('exam_date'))} – {O.badge_text(e.get('category'), e)} – promena: "
                     f"{len(e.get('lesions') or [])}" for e in earlier]
            name, ok = QInputDialog.getItem(self, "Preuzmi iz ranijeg nalaza", "Raniji potpisani nalaz:", names, 0,
                                            False)
            if not ok:
                return 0
            chosen = earlier[names.index(name)]
        else:
            chosen = next((e for e in earlier if e.get("id") == report_id), None)
            if chosen is None:
                return 0
        if any((x.get("prior") or {}).get("report_id") == chosen.get("id") for x in r.get("lesions") or []):
            if QMessageBox.question(self, TITLE, "Promene iz tog nalaza su već preuzete. Preuzeti ih ponovo?") \
                    != QMessageBox.Yes:
                return 0
        cards = self.form.add_taken(O.take_over(r, chosen))
        if cards:
            self.select_lesion(cards[0].lesion.get("n"))
        return len(cards)

    def _editable(self) -> bool:
        return self.report.get("status") != "final" and O.may_edit(self.user, self.report) and not self._locked

    def _placing(self):
        self.map.set_placing(self.place_btn.isChecked() and self._editable())

    def select_lesion(self, n: int | None, show_map: bool = True):
        """The lesion selected on the diagram: its marker ringed, its card titled and shown in the form."""
        card = self.form.card(n)
        self.selected = n if card is not None else None
        for c in self.form.cards:
            c.picked = c is card
        if card is not None:
            self._show_in_form(card)
        if show_map:
            self.tabs.setCurrentWidget(self.map_panel)
        self._refresh()

    def _map_new(self):
        if not self._editable():
            return
        card = self.form.add_lesion()
        self.select_lesion(card.lesion["n"])

    def _map_placed(self, x: float, y: float, side: str):
        """A click on the diagram: the selected lesion (a new one when none is selected) takes the place and the side."""
        if not self._editable():
            return
        card = self.form.card(self.selected)
        if card is None:
            card = self.form.add_lesion()
        card.lesion["pos"] = [round(x), round(y)]          # drawing units, whole numbers
        card.rows["side"].set_value(side)
        card.collect()
        self.select_lesion(card.lesion["n"], show_map=False)
        self._changed()

    def _refresh_map(self, r: dict):
        res = getattr(self, "_results", {}) or {}
        self.map.set_points([lesion_point(r, x, "\n".join(res.get(x.get("n")) or [])) for x in r.get("lesions") or []],
                            self.selected)
        for k, sw in self.map_legend:
            sw.setText(O.badge_text(k, r))
        unplaced = [str(x.get("n")) for x in r.get("lesions") or [] if not (x.get("values") or {}).get("side")]
        text = f"Izabrana: promena {self.selected}" if self.selected else "Nijedna promena nije izabrana – klik dodaje novu"
        if not self._editable():
            text = "Nalaz se ne menja – klik na oznaku bira promenu"
        if unplaced:
            text += f" · bez strane: {', '.join(unplaced)}"
        self.map_pick_label.setText(text)

    def _build_header(self) -> QWidget:
        w = QWidget()
        g = QGridLayout(w)
        g.addWidget(QLabel("ID pacijenta:"), 0, 0)
        self.f_patient = QLineEdit(placeholderText="1–999999")
        self.f_patient.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,6}")))
        self.f_patient.setToolTip(O.PATIENT_ID_RULE)
        self.f_patient.textEdited.connect(lambda _t: self._changed())
        g.addWidget(self.f_patient, 0, 1)
        g.addWidget(QLabel("Datum pregleda:"), 0, 2)
        self.f_date = QDateEdit(QDate.currentDate())
        self.f_date.setCalendarPopup(True)
        self.f_date.setDisplayFormat("dd.MM.yyyy.")
        self.f_date.dateChanged.connect(lambda _d: self._changed())
        g.addWidget(self.f_date, 0, 3)
        g.addWidget(QLabel("Lekar:"), 1, 0)
        self.f_doctor = QComboBox()
        self.f_doctor.currentIndexChanged.connect(lambda _i: self._changed())
        g.addWidget(self.f_doctor, 1, 1)
        g.addWidget(QLabel("Ukupno:"), 1, 2)
        self.total = _badge()
        self.total.setToolTip("Najviša kategorija nalaza (promene, bez promena = 1, neadekvatan pregled = 0, "
                              "ascites ili peritonealni čvorovi bez drugog uzroka = 5)")
        g.addWidget(self.total, 1, 3, Qt.AlignLeft)
        g.setColumnStretch(1, 1)
        g.setColumnStretch(3, 1)
        self.state_banner = QLabel()
        self.state_banner.setObjectName("banner")
        self.state_banner.setWordWrap(True)
        self.state_banner.hide()
        g.addWidget(self.state_banner, 2, 0, 1, 4)
        return w

    def _names(self) -> dict:
        """Display names of all users (IW3: read once a minute per window, not at every key press)."""
        return dbguard.user_names(self)

    def set_risk(self, on: bool):
        """Administrator: risk bands on screen for every PC (others see it when they next open the window)."""
        if self.user is not None and not self.user.can("manage"):
            return
        try:
            self.db.set_setting(O.RISK_KEY, "1" if on else "0")
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return
        self.risk = on
        self._refresh()

    def _lab_ranges(self) -> list[dict]:
        try:
            return O.lab_ranges(self.db.setting)
        except storage.Errors:
            return TL.defaults(O.LAB_ANALYTES)

    def edit_ranges(self):
        """Administrator: the reference ranges of CA-125 and HE4 (own list, own settings key); rows not filled yet
        take the new list, filled rows keep the range they were entered with."""
        try:
            saved = open_ranges(self.db, self.user, self, key=O.LAB_KEY, base=O.LAB_ANALYTES,
                                title=O.LAB_RANGES_TITLE)
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return
        if saved and self.report.get("status") != "final":
            rows = [r for r in self.form.lab.rows() if TL.filled(r)]
            self.form.lab.set_rows(TL.form_rows(rows, self._lab_ranges()))
            self._refresh()

    def refresh_list(self):
        try:
            rows = self.store.list(self.search.text(), kinds=("us", O.MR) if O.may_mri(self.user) else ("us",))
            self._stamp = self.store.stamp()
        except storage.Errors:
            self.status_label.setText("Baza trenutno nije dostupna – spisak pregleda se ne osvežava.")
            return
        current = self.report.get("id")
        self.list.blockSignals(True)
        self.list.clear()
        for r in rows:
            cat = O.badge_text(r["category"], r) if r.get("category") is not None else \
                ("O-RADS MRI –" if O.is_mri(r) else "—")
            it = QListWidgetItem(f"{r['patient_id']} · {O.date_label(r['exam_date'])}\n{cat} · "
                                 f"{STATUS.get(r['status'], r['status'])}")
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
        if self.report.get("id") is not None:          # v0.143.0: an order received or a case signed meanwhile
            try:
                orders = (R.OradsOrderStore(self.db.conn).stamp(), R.stamp(self.db.conn))
            except storage.Errors:
                orders = self._orders_stamp
            if orders != self._orders_stamp:
                self._orders_stamp = orders
                self._load_orders()
            elif self.path_tab is not None and self.path_panel.order is not None:
                self.path_panel.refresh()

    def _list_open(self, item):
        rid = item.data(Qt.UserRole)
        if rid is None or rid == self.report.get("id"):
            return
        if self._confirm_discard():
            self.open_report(rid)
        else:
            self.refresh_list()

    # ---------------------------------------------------------------- one report
    def _doctors(self) -> list[User]:
        me = getattr(self.user, "username", None)
        try:
            roles = ("radiologist",) if O.is_mri(self.report) else DOCTOR_ROLES     # MRI: radiologists only
            return [u for u in self.db.users.all() if u.active and (u.role in roles or u.username == me)]
        except storage.Errors:
            return []

    def _fill_doctors(self, username: str | None):
        self.f_doctor.blockSignals(True)
        self.f_doctor.clear()
        for u in self._doctors():
            self.f_doctor.addItem(u.display, u.username)
        if username and self.f_doctor.findData(username) < 0:
            self.f_doctor.addItem(self._names().get(username, username), username)
        if self.f_doctor.count() == 0:
            self.f_doctor.addItem("—", "")
        self.f_doctor.setCurrentIndex(max(0, self.f_doctor.findData(username or "")))
        self.f_doctor.blockSignals(False)

    def new_exam(self, ask: bool = True, kind: str = "us"):
        if kind == O.MR and not O.may_mri(self.user):
            return
        if ask and not self._confirm_discard():
            return
        me = self.user.username if self.user is not None and self.user.can(O.PERM_EDIT) \
            and self.user.role != "admin" else ""
        self.load(O.blank("", date.today().isoformat(), me, kind=kind))
        self.f_patient.setFocus()

    def open_report(self, report_id: int):
        try:
            r = self.store.get(report_id)
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return
        if r is None:
            QMessageBox.information(self, TITLE, "Nalaz više ne postoji.")
            self.refresh_list()
            return
        if O.is_mri(r) and not O.may_mri(self.user):
            QMessageBox.information(self, TITLE, "O-RADS MRI nalaze otvara radiolog ili administrator.")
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
            self._fill_doctors(report.get("doctor"))
            if self.form.kind != O.modality(report):
                self._make_form(O.modality(report))
            self.form.load(report)
            self.selected = None
        finally:
            self._loading = False
        self.dirty = False
        self._apply_status()
        self._refresh()
        self._load_orders()
        self.refresh_list()

    def collect(self) -> dict:
        r = self.report
        r["patient_id"] = self.f_patient.text().strip()
        d = self.f_date.date()
        r["exam_date"] = date(d.year(), d.month(), d.day()).isoformat()
        r["doctor"] = self.f_doctor.currentData() or ""
        self.form.collect(r)
        return r

    def _changed(self):
        if self._loading:
            return
        self.dirty = True
        self._refresh()

    def _refresh(self):
        r = self.collect()
        if self.form.card(self.selected) is None:      # the selected lesion was removed
            self.selected = None
        for c in self.form.cards:
            c.picked = c.lesion.get("n") == self.selected
        self.form.refresh(r, self.risk)
        self.form.collect(r)                          # the advice lines ticked just now
        self._refresh_map(r)
        total = r.get("category") if r.get("status") == "final" and "category" in r else O.report_category(r)
        set_badge(self.total, total, r)                  # OW5: a signed report – the category it was signed with
        self.total.setToolTip(O.cat_text(total, self.risk, r))
        names = self._names()
        shown = r.get("report_text") if r.get("status") == "final" and r.get("report_text") else O.report_text(r, names)
        if self.text.toPlainText() != shown:
            self.text.setPlainText(shown)
        gaps = O.missing(r) if r.get("status") != "final" else []
        self.missing_list.clear()
        for key, text in gaps:
            it = QListWidgetItem(text)
            it.setData(Qt.UserRole, key)
            self.missing_list.addItem(it)
        if not gaps:
            it = QListWidgetItem("Sve obavezno je popunjeno." if r.get("status") != "final" else "Nalaz je potpisan.")
            it.setFlags(Qt.NoItemFlags)
            self.missing_list.addItem(it)
        self.tabs.setTabText(self.tabs.indexOf(self.missing_list), f"Nedostaje ({len(gaps)})" if gaps else "Nedostaje")
        self.form.mark_missing({k for k, _t in gaps})
        self.status_label.setText(f"Nedostaje obaveznih elemenata: {len(gaps)}   Status: "
                                  f"{STATUS.get(r.get('status'), '')}" + ("   (izmene nisu sačuvane)" if self.dirty
                                                                           else ""))

    def _apply_status(self):
        r = self.report
        final = r.get("status") == "final"
        edit = O.may_edit(self.user, r) and not self._locked
        for w in (self.f_patient, self.f_date, self.f_doctor):
            w.setEnabled(edit and not final)
        self.form.set_read_only(final or not edit)
        self.map_new_btn.setEnabled(edit and not final)
        self.place_btn.setEnabled(edit and not final)
        self.form.set_order_allowed(self._may_order() and not self._locked)
        self._placing()
        self.a_new.setEnabled(edit)
        self.a_save.setEnabled(edit and not final)
        self.a_final.setEnabled(edit and not final and O.may_sign(self.user, r))
        self.a_final.setVisible(O.may_sign(self.user))
        self.a_reopen.setVisible(final)
        self.a_reopen.setEnabled(final and O.may_reopen(self.user, r))
        if final:
            when = r.get("finalized_at") or ""
            try:
                when = f"{datetime.fromisoformat(when):%d.%m.%Y. %H:%M}"
            except ValueError:
                pass
            self.state_banner.setText(f"Potpisan nalaz ({self._names().get(r.get('finalized_by'), r.get('finalized_by'))}"
                                      f", {when}) – samo za čitanje.")
            self.state_banner.show()
        else:
            self.state_banner.hide()

    def _show_in_form(self, widget):
        def go():
            self.scroll.ensureWidgetVisible(widget, 0, 60)
        QTimer.singleShot(0, widget, go)

    def _missing_clicked(self, item):
        key = item.data(Qt.UserRole)
        if not key:
            return
        if key.startswith("l") and "." in key:
            try:
                n = int(key[1:].split(".", 1)[0])
            except ValueError:
                return
            card = self.form.card(n)
            if card is not None:
                row = card.rows.get(key.split(".", 1)[1])
                self._show_in_form(row if row is not None and row.isVisible() else card)
            return
        row = self.form.rows.get(key)
        target = row or {"lesions": self.form.lesions_group}.get(key)
        if target is not None:
            self._show_in_form(target)
        if key == "patient_id":
            self.f_patient.setFocus()

    def _confirm_discard(self) -> bool:
        if not self.dirty or self.report.get("status") == "final":
            return True
        b = QMessageBox.question(self, TITLE, "Nalaz ima nesačuvane izmene. Sačuvati ih?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if b == QMessageBox.Save:
            return self.save()
        return b == QMessageBox.Discard

    def save(self, quiet: bool = False) -> bool:
        if not O.may_edit(self.user, self.report) or self._locked or self.report.get("status") == "final":
            return False
        r = self.collect()
        try:
            stored = self.store.save(r, self.user)
        except O.ConflictError as e:
            if not (quiet and lockguard.quiet_mode(self)):    # no box to whoever is at a locked PC (LOCK1)
                self._conflict(str(e))
            return False
        except O.OradsError as e:
            if not quiet:
                QMessageBox.warning(self, "Sačuvaj", str(e))
            return False
        except storage.Errors:
            if not quiet:
                QMessageBox.information(self, "Sačuvaj", DB_AWAY)
            return False
        self.load(stored)
        self.statusBar().showMessage("Nalaz je sačuvan.", 4000)
        return True

    def _conflict(self, reason: str):
        box = QMessageBox(QMessageBox.Warning, "Izmene nisu sačuvane", reason, parent=self)
        box.setInformativeText("Vaš tekst nalaza možete kopirati i otvoriti aktuelnu verziju.")
        copy = box.addButton("Kopiraj moj nalaz", QMessageBox.AcceptRole)
        reload_ = box.addButton("Otvori aktuelnu verziju", QMessageBox.DestructiveRole)
        box.addButton("Zatvori", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is copy:
            QGuiApplication.clipboard().setText(self.text.toPlainText())
        elif box.clickedButton() is reload_ and self.report.get("id") is not None:
            self.dirty = False
            self.open_report(self.report["id"])

    def finalize(self):
        if not O.may_sign(self.user, self.report) or self.report.get("status") == "final":
            return
        r = self.collect()
        gaps = O.missing(r)
        if gaps:
            self.tabs.setCurrentWidget(self.missing_list)
            QMessageBox.warning(self, "Finalizuj", "Nalaz nije potpun. Nedostaje:\n• "
                                + "\n• ".join(t for _k, t in gaps[:12]))
            return
        if self.user is not None and not confirm_password(self, self.db.users, self.user,
                                                          "Potpisivanje O-RADS MRI nalaza" if O.is_mri(r) else "Potpisivanje O-RADS nalaza ultrazvuka"):
            return
        try:
            stored = self.store.finalize(r, self.user, self._names())
        except O.ConflictError as e:
            self._conflict(str(e))
            return
        except O.OradsError as e:
            QMessageBox.warning(self, "Finalizuj", str(e))
            return
        except storage.Errors:
            QMessageBox.information(self, "Finalizuj", DB_AWAY)
            return
        self.load(stored)
        self.statusBar().showMessage("Nalaz je potpisan.", 5000)

    def reopen(self):
        r = self.report
        if r.get("id") is None or not O.may_reopen(self.user, r):
            return
        reason, ok = QInputDialog.getText(self, "Izmeni nalaz", "Razlog izmene potpisanog nalaza:")
        if not ok:
            return
        try:
            self.load(self.store.reopen(r["id"], self.user, reason))
        except O.OradsError as e:
            QMessageBox.warning(self, "Izmeni nalaz", str(e))
        except storage.Errors:
            QMessageBox.information(self, "Izmeni nalaz", DB_AWAY)

    def _html(self) -> str:
        return O.report_html(self.collect(), self._names())

    def print_report(self):
        from PySide6.QtGui import QPageSize
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter

        from .lab_orders import _document
        if not O.may_print(self.user):
            return
        printer = QPrinter(QPrinter.HighResolution)
        printer.setPageSize(QPageSize(QPageSize.A4))
        dlg = QPrintDialog(printer, self)
        dlg.setWindowTitle("Štampaj O-RADS nalaz")
        if dlg.exec() == QDialog.Accepted:
            _document(self._html()).print_(printer)

    def save_pdf(self):
        from .lab_orders import html_to_pdf
        if not O.may_print(self.user):
            return
        r = self.collect()
        name = f"O-RADS {r.get('patient_id') or 'nalaz'} {r.get('exam_date')}.pdf"
        path, _ = QFileDialog.getSaveFileName(self, "Sačuvaj nalaz kao PDF", name, "PDF (*.pdf)")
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
        self.statusBar().showMessage("Nalaz je kopiran u clipboard.", 4000)

    # ---------------------------------------------------------------- who works here
    def change_password(self):
        if self.user is not None and ChangePasswordDialog(self.db.users, self.user, self).exec():
            self.statusBar().showMessage("Lozinka je promenjena.", 4000)

    def _check_idle(self):
        if not self._locked and (datetime.now() - self.last_activity).total_seconds() > AUTO_LOCK_MINUTES * 60:
            self.lock()

    def _check_account(self):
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
        """Auto-lock / Ctrl+L. „Zatvori program” on the lock screen closes the window with its draft saved; when the
        draft cannot be saved the window stays locked and the lock screen comes back (LOCK1): a cancelled lock
        never leaves the window usable."""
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
            self.close()                    # closeEvent: no questions, the draft saved quietly (quiet_mode)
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
        mode = lockguard.quiet_mode(self)
        if self.dirty and self.report.get("status") != "final":
            if mode:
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
        super().closeEvent(e)
