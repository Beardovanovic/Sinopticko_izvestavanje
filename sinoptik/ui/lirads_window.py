"""„LI-RADS – CT/MR jetre”: the radiologist's LI-RADS report of a liver CT or MRI (plan step 4, 10 Dec 2026).

Opened from the imaging centre window by the toolbar button „LI-RADS…” (level Radiolog and the Administrator;
residents have no access). Its own window, the same frame as the thyroid and BI-RADS windows: on the left the LI-RADS
examinations (searched by the patient ID), in the middle the report – patient ID, date, doctor – with the exam part,
AFP and one card per observation (the calculated category, the steps that led to it, the doctor's own category with a
required reason, the advice line with its print tick), on the right the report text, what is still missing and the
liver diagram („Šema”, v0.144.0: Couinaud segments, a click places the selected observation; on screen only).
Rules and store: sinoptik/lirads.py (no Qt). Colours only from the theme (QLabel#biradsBadge, theme.set_tone)."""
from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate, QRegularExpression, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QCursor, QFont, QGuiApplication, QKeySequence,
                           QRegularExpressionValidator)
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDateEdit, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton,
                               QScrollArea, QSizePolicy, QSplitter, QTabWidget, QToolBar, QToolButton, QVBoxLayout,
                               QWidget)

from .. import lirads as LR
from .. import lirads_orders as LRO
from .. import storage
from .. import thyroid_lab as TL
from ..auth import User, ui_visible
from . import mm_field, theme
from .auth_dialogs import confirm_password
from .lirads_map import LiverMap, obs_point
from .thyroid_lab import _Row as LabRow
from . import dbguard

TITLE = "LI-RADS – jetra"
LABEL_W, COMMENT_W = 210, 160
CHOICES_W = 560            # room for the choices of an observation row (an exam row also has its comment box)
LIST_REFRESH_MS = 20_000
DB_AWAY = "Baza trenutno nije dostupna, pa izmena nije sačuvana. Pokušajte ponovo za nekoliko trenutaka."
STATUS = {"draft": "Nacrt", "final": "Potpisan"}
CALCULATED = "— izračunata —"
KIND_SHORT = {LR.KIND_CTMR: "CT/MR", LR.KIND_US: "UZ praćenje", LR.KIND_TRA: "posle lečenja"}


def _cols(options) -> int:
    longest = max((len(o.label) for o in options), default=10)
    return 1 if longest > 40 else 2 if longest > 22 else 3 if longest > 8 else 9


def set_badge(lab: QLabel, cat: str | None, text: str | None = None) -> None:
    lab.setText(text or cat or "–")
    group = LR.group(cat)
    if lab.property("cat") != group:
        lab.setProperty("cat", group)
        lab.style().unpolish(lab)
        lab.style().polish(lab)


def _badge() -> QLabel:
    lab = QLabel("–")
    lab.setObjectName("biradsBadge")
    lab.setProperty("cat", "none")
    return lab


def _hint(text: str = "") -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("hint")
    lab.setWordWrap(True)
    return lab


# ------------------------------------------------------------------------------------------------ one field

def signed_note(now: str | None) -> str:
    """OW5: the note on the card of a signed report whose category would be calculated differently today."""
    return (f"Po današnjim pravilima bi bilo izračunato: {now or 'bez kategorije'}. Potpisan izveštaj se ne menja – "
            "važi kategorija iz potpisanog teksta (i njegova preporuka).")


def as_signed(report: dict, ev: dict) -> dict:
    """OW5 (decision 7): the cards of a signed report show the category it was signed with – the one calculated at
    its last save, kept in the report (cat_calc, no_cat) – and the doctor's own choice; when today's rules give
    another category, a note says so and nothing is changed. Drafts and reports saved before cat_calc existed
    show today's calculation, as before."""
    if report.get("status") != "final":
        return ev
    if LR.kind_of(report) == LR.KIND_US:
        s = report.get("summary") or {}
        if "cat_calc" not in s:
            return ev
        calc, na = s.get("cat_calc"), s.get("no_cat")
        if (calc, na) == (ev.get("cat"), ev.get("na")):
            return ev
        fin = s.get("cat_final")
        final = None if na else (fin if fin in LR.US_CATS else calc)
        same = final == ev.get("final")
        return dict(ev, cat=calc, na=na, final=final, changed=bool(fin in LR.US_CATS and fin != calc),
                    why=[], advice=ev.get("advice") if same else "",
                    notes=list(ev.get("notes") or []) + [signed_note(ev.get("cat"))])
    out = dict(ev)
    for o in report.get("observations") or []:
        n = o.get("n")
        if "cat_calc" not in o or n not in ev:
            continue
        e = ev.get(n) or {}
        calc, nc = o.get("cat_calc"), o.get("no_cat")
        if (calc, nc) == (e.get("cat"), e.get("no_cat")):
            continue
        fin = o.get("cat_final")
        final = None if nc else (fin or calc)
        out[n] = dict(e, cat=calc, no_cat=nc, final=final, why=[],
                      advice=e.get("advice") if final == e.get("final") else "",
                      notes=list(e.get("notes") or []) + [signed_note(e.get("cat") if not e.get("no_cat") else None)])
    return out

class Choices(QWidget):
    """Radio buttons (a second click clears) or check boxes over lirads.Opt; the value is the option id (a list of
    ids for a check field)."""
    changed = Signal()

    def __init__(self, field: LR.TField, parent=None, room: int = CHOICES_W):
        super().__init__(parent)
        self.field = field
        self.multi = field.kind == "check"
        g = QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(2)
        self.buttons: dict[str, QCheckBox | QRadioButton] = {}
        group = QButtonGroup(self)
        group.setExclusive(False)
        for o in field.options:
            b = QCheckBox(o.label) if self.multi else QRadioButton(o.label)
            group.addButton(b)
            self.buttons[o.id] = b
            b.toggled.connect(lambda on, oid=o.id: self._toggled(oid, on))
        # as many columns as fit in the room (measured, not guessed), so the form needs no sideways scrolling
        n = _cols(field.options)
        widest = max((b.sizeHint().width() for b in self.buttons.values()), default=0)
        while n > 1 and n * widest + (n - 1) * 14 > room:
            n -= 1
        self.cols = n
        for i, b in enumerate(self.buttons.values()):
            g.addWidget(b, i // n, i % n)
        g.setColumnStretch(n, 1)

    def _toggled(self, oid, on):
        if on and not self.multi:
            for k, b in self.buttons.items():
                if k != oid and b.isChecked():
                    b.blockSignals(True)
                    b.setChecked(False)
                    b.blockSignals(False)
        self.changed.emit()

    def value(self):
        chosen = [k for k, b in self.buttons.items() if b.isChecked()]
        return chosen if self.multi else (chosen[0] if chosen else "")

    def set_value(self, v):
        want = set(LR.as_list(v)) if self.multi else ({v} if v else set())
        for k, b in self.buttons.items():
            b.blockSignals(True)
            b.setChecked(k in want)
            b.blockSignals(False)


class FieldRow(QFrame):
    """Label (with the short definition) | value | comment (exam fields only); marked when missing."""
    changed = Signal()

    def __init__(self, field: LR.TField, comment: bool = True, parent=None):
        super().__init__(parent)
        self.field = field
        self._comment = comment
        self.setObjectName("item")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(10)
        lv = QVBoxLayout()
        lv.setSpacing(0)
        lab = QLabel(field.label)
        lab.setObjectName("itemTitle")
        lab.setWordWrap(True)
        lab.setFixedWidth(LABEL_W)
        lv.addWidget(lab)
        if field.hint:
            h = _hint(field.hint)
            h.setFixedWidth(LABEL_W)
            lv.addWidget(h)
        lv.addStretch(1)
        lay.addLayout(lv)
        self.edits: list = []
        self.box: QCheckBox | None = None
        self.choices: Choices | None = None
        self.widget = self._make()
        lay.addWidget(self.widget, 1)
        self.comment = QLineEdit(placeholderText="komentar…")
        self.comment.setFixedWidth(COMMENT_W)
        self.comment.setToolTip(f"Komentar uz „{field.label}” (ide u izveštaj u zagradi)")
        self.comment.textEdited.connect(lambda _t: self.changed.emit())
        lay.addWidget(self.comment, 0, Qt.AlignTop)
        self.comment.setVisible(comment)

    def _make(self) -> QWidget:
        f = self.field
        if f.kind in ("radio", "check"):
            self.choices = Choices(f, room=CHOICES_W - (COMMENT_W + 10 if self._comment else 0))
            self.choices.changed.connect(self.changed)
            return self.choices
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        if f.kind == "bool":
            self.box = QCheckBox("Da")
            self.box.toggled.connect(lambda _on: self.changed.emit())
            lay.addWidget(self.box)
        elif f.kind == "text":
            e = QLineEdit()
            e.textEdited.connect(lambda _t: self.changed.emit())
            self.edits = [e]
            lay.addWidget(e)
        elif f.kind == "mm":
            e = QLineEdit(placeholderText="mm")
            mm_field.size_box(e)                                 # C44: a size above 0, digits only
            e.setFixedWidth(64)
            e.textEdited.connect(lambda _t: self.changed.emit())
            self.edits = [e]
            lay.addWidget(e)
            lay.addWidget(QLabel("mm"))
        elif f.kind == "num":
            e = QLineEdit(placeholderText="god.")
            e.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,3}")))
            e.setFixedWidth(64)
            e.textEdited.connect(lambda _t: self.changed.emit())
            self.edits = [e]
            lay.addWidget(e)
        elif f.kind == "date":
            e = QLineEdit(placeholderText="dd.mm.gggg.")
            e.setFixedWidth(110)
            e.textEdited.connect(lambda _t: self.changed.emit())
            self.edits = [e]
            lay.addWidget(e)
        lay.addStretch(1)
        return w

    def value(self):
        k = self.field.kind
        if self.choices is not None:
            return self.choices.value()
        if k == "bool":
            return bool(self.box.isChecked())
        text = self.edits[0].text().strip()
        if k == "mm":
            return text.replace(",", ".")
        if k == "date":
            return LR._iso(text) or text
        return text

    def set_value(self, v):
        k = self.field.kind
        if self.choices is not None:
            self.choices.set_value(v)
            return
        if k == "bool":
            self.box.blockSignals(True)
            self.box.setChecked(bool(v))
            self.box.blockSignals(False)
            return
        e = self.edits[0]
        e.blockSignals(True)
        if k == "date" and LR._iso(v):
            e.setText(LR.date_label(LR._iso(v)))
        elif k == "mm" and v not in (None, ""):
            e.setText(str(v).replace(".", ","))
        else:
            e.setText("" if v is None else str(v))
        e.blockSignals(False)

    def set_missing(self, on: bool):
        if bool(self.property("missing")) != on:
            self.setProperty("missing", on)
            self.style().unpolish(self)
            self.style().polish(self)

    def set_read_only(self, ro: bool):
        self.widget.setEnabled(not ro)
        self.comment.setReadOnly(ro)


def _sub(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("subHeader")
    return lab


# ------------------------------------------------------------------------------------------------ an observation
OBS_GROUPS = (
    ("Mesto i veličina", ("segments", "series", "size_mm", "status")),
    ("Prvi korak: posebne kategorije", ("nc", "tiv", "tiv_vessels", "tiv_contig", "benign", "benign_entity")),
    ("Glavne osobine", ("aphe", "washout", "capsule", "threshold", "prev_size_mm", "prev_date", "pseudo")),
    ("Osobine LR-M", ("targetoid", "nontargetoid", "etiology")),
    ("Pomoćne osobine", ("af_mal", "af_hcc", "af_ben", "apply_af")),
    ("Nesigurnost i napomena", ("unsure", "note")),
)


US_OBS_GROUPS = (
    ("Mesto i veličina", ("segments", "size_mm", "dims")),
    ("Opis", ("echo", "us_benign", "followed", "doppler", "relation", "note")),
)


TRA_OBS_GROUPS = (
    ("Mesto", ("segments", "series")),
    ("Pre lečenja i lečenje", ("pre_cat", "pre_size_mm", "pre_date", "treatment", "treat_date")),
    ("Nalaz u lečenoj zoni", ("noneval", "noneval_reason", "masslike", "location", "mass_mm", "prev_mass_mm",
                              "prev_mass_date", "trend")),
    ("Pomoćne osobine (MR)", ("af_dwi", "af_t2", "af_new", "apply_af")),
    ("Promena i napomena", ("change", "note")),
)


class ObsCard(QGroupBox):
    """One observation: its fields, the calculated category with the steps, the doctor's category with a reason,
    the advice line with its print tick. US surveillance (kind "us"): the fields and what the observation adds to
    the one category of the examination (the category, its reason and advice are on the form, not on the card)."""
    changed = Signal()
    remove = Signal(object)
    order = Signal(object)                     # v0.145.0: „Uputnica za biopsiju…” of this observation

    def __init__(self, obs: dict, parent=None, kind: str = LR.KIND_CTMR):
        super().__init__(parent)
        self.obs = dict(obs)
        self.kind = kind
        self._ro = False
        self.picked = False                       # the observation selected on the diagram
        v = QVBoxLayout(self)
        top = QHBoxLayout()
        self.badge = _badge()
        top.addWidget(self.badge)
        self.why = _hint()
        top.addWidget(self.why, 1)
        self.order_btn = QPushButton("Uputnica za biopsiju…")
        self.order_btn.setObjectName("labSmall")
        self.order_btn.setToolTip("Iglena biopsija ove opservacije (prijem u Histolabu); izveštaj se prvo čuva")
        self.order_btn.clicked.connect(lambda: self.order.emit(self))
        self.order_btn.hide()
        top.addWidget(self.order_btn, 0, Qt.AlignTop)
        self.rm = QToolButton(text="Ukloni")
        self.rm.setToolTip("Ukloni ovu opservaciju iz izveštaja")
        self.rm.clicked.connect(lambda: self.remove.emit(self))
        top.addWidget(self.rm, 0, Qt.AlignTop)
        v.addLayout(top)
        self.notes = _hint()
        self.notes.hide()
        v.addWidget(self.notes)
        self.prev = _hint()
        self.prev.hide()
        v.addWidget(self.prev)
        self.orders_line = _hint()                # v0.145.0: the orders of this observation and their stage
        self.orders_line.hide()
        v.addWidget(self.orders_line)
        self.result_line = QLabel()               # v0.145.0: the diagnosis line of each signed case (no interpretation)
        self.result_line.setObjectName("labTag")
        self.result_line.setWordWrap(True)
        self.result_line.setToolTip("Potpisan izveštaj patologije slučaja povezanog sa uputnicom ove opservacije – "
                                    "dijagnoza kako je napisana; ceo izveštaj je na kartici „Patologija”")
        self.result_line.hide()
        v.addWidget(self.result_line)
        self.rows: dict[str, FieldRow] = {}
        us = kind == LR.KIND_US
        by_key = {LR.KIND_US: LR.US_OBS_BY_KEY, LR.KIND_TRA: LR.TRA_OBS_BY_KEY}.get(kind, LR.OBS_BY_KEY)
        groups = {LR.KIND_US: US_OBS_GROUPS, LR.KIND_TRA: TRA_OBS_GROUPS}.get(kind, OBS_GROUPS)
        for title, keys in groups:
            v.addWidget(_sub(title))
            for k in keys:
                row = FieldRow(by_key[k], comment=False)
                row.changed.connect(self._row_changed)
                self.rows[k] = row
                v.addWidget(row)
        self._cat_title = _sub("Kategorija")
        v.addWidget(self._cat_title)
        fin = QHBoxLayout()
        fin_label = QLabel("Kategorija u izveštaju:")
        fin.addWidget(fin_label)
        self.final = QComboBox()
        self.final.addItem(CALCULATED, "")
        self.cats = LR.TRA_CATS if kind == LR.KIND_TRA else LR.CATS
        names = LR.TRA_NAMES if kind == LR.KIND_TRA else LR.NAMES
        for c in self.cats:
            self.final.addItem(f"{c} – {names[c]}", c)
        self.final.currentIndexChanged.connect(lambda _i: self._row_changed())
        fin.addWidget(self.final)
        fin.addStretch(1)
        v.addLayout(fin)
        self.reason = QLineEdit(placeholderText="razlog promene izračunate kategorije (obavezan, ide u izveštaj)")
        self.reason.textEdited.connect(lambda _t: self._row_changed())
        v.addWidget(self.reason)
        self.risk = _hint()
        self.risk.hide()
        v.addWidget(self.risk)
        arow = QHBoxLayout()
        self.advice_box = QCheckBox("Štampaj preporuku:")
        self.advice_box.setChecked(True)
        self.advice_box.toggled.connect(lambda _on: self._row_changed())
        arow.addWidget(self.advice_box, 0, Qt.AlignTop)
        self.advice = QLabel()
        self.advice.setWordWrap(True)
        arow.addWidget(self.advice, 1)
        v.addLayout(arow)
        self._cat_widgets = [self._cat_title, self.final, self.reason, self.risk, self.advice_box, self.advice]
        if us:
            fin_label.setParent(None)
            for w in self._cat_widgets:
                w.hide()
        self.set_values()

    @property
    def n(self) -> int:
        return int(self.obs.get("n") or 0)

    def retitle(self):
        segs = LR.segments_text(self.obs.get("values") or {})
        self.setTitle(f"Opservacija {self.n}" + (f" – {segs}" if segs else "")
                      + (" – izabrana na šemi" if self.picked else ""))

    def set_values(self):
        vals = self.obs.get("values") or {}
        for k, row in self.rows.items():
            row.set_value(vals.get(k, True if k == "apply_af" else None))
        self.final.blockSignals(True)
        self.final.setCurrentIndex(max(0, self.final.findData(self.obs.get("cat_final") or "")))
        self.final.blockSignals(False)
        self.reason.setText(self.obs.get("reason") or "")
        self.advice_box.blockSignals(True)
        self.advice_box.setChecked(self.obs.get("advice_print", True) is not False)
        self.advice_box.blockSignals(False)
        self.retitle()

    def _row_changed(self):
        self.collect()
        self.retitle()
        self.changed.emit()

    def collect(self) -> dict:
        vals = {k: v for k, v in (self.obs.get("values") or {}).items() if k not in self.rows}   # prev_* links
        for k, row in self.rows.items():
            val = row.value()
            if val not in ("", [], None, False) or k == "apply_af":
                vals[k] = val
        if self.kind == LR.KIND_US:
            self.obs.update(values=vals)
        else:
            self.obs.update(values=vals, cat_final=self.final.currentData() or None,
                            reason=self.reason.text().strip(), advice_print=self.advice_box.isChecked())
        return dict(self.obs)

    def refresh_us(self, cat_why: tuple):
        cat, why = cat_why if cat_why else (None, "")
        set_badge(self.badge, cat, cat or "–")
        self.why.setText(f"Doprinos kategoriji pregleda: {cat} ({why})." if cat else "Upišite najveći promer.")
        vals = self.obs.get("values") or {}
        size = LR.number(vals.get("size_mm"))
        self.rows["followed"].setVisible(bool(vals.get("followed")) or (size is not None and size < 10))

    def _tra_rows(self, report: dict, vals: dict):
        """Treatment response: show what the chosen treatment and findings need (radiation: the trend)."""
        rad = LR.tra_radiation(vals)
        noneval = bool(vals.get("noneval"))
        mass = vals.get("masslike") or ""
        mri = (report.get("answers") or {}).get("modality") in LR.MRI_MODALITIES
        self.rows["noneval_reason"].setVisible(noneval)
        for k in ("masslike", "location", "mass_mm", "prev_mass_mm", "prev_mass_date", "trend", "af_dwi", "af_t2",
                  "af_new", "apply_af"):
            self.rows[k].setVisible(not noneval)
        if noneval:
            return
        self.rows["location"].setVisible(mass in ("present", "uncertain"))
        self.rows["mass_mm"].setVisible(mass in ("present", "uncertain"))
        for k in ("prev_mass_mm", "prev_mass_date", "trend"):
            self.rows[k].setVisible(rad and mass == "present")         # kept, but neither used nor printed otherwise
        for k in ("af_dwi", "af_t2", "apply_af"):
            self.rows[k].setVisible(mri or bool(vals.get(k) and k != "apply_af"))
        self.rows["af_new"].setVisible(rad and mri)

    def refresh(self, report: dict, ev: dict, show_risk: bool):
        if self.kind == LR.KIND_US:
            return
        vals = self.obs.get("values") or {}
        if self.kind == LR.KIND_TRA:
            self._tra_rows(report, vals)
        else:
            tiv = vals.get("tiv") == "definite"
            benign = (vals.get("benign") or "none") != "none"
            hba = (report.get("answers") or {}).get("modality") == "mri_hba"
            hbp = LR.hbp_features_allowed(report.get("answers") or {})       # gadoxetate, or gadobenate with HBP
            self.rows["tiv_vessels"].setVisible(tiv)
            self.rows["tiv_contig"].setVisible(tiv)
            self.rows["benign_entity"].setVisible(benign and vals.get("benign") not in ("distinctive", "disappeared"))
            self.rows["pseudo"].setVisible(bool(ev.get("growth")))
            for k, oid in (("af_mal", "tp"), ("af_mal", "hbp"), ("af_ben", "hbp"), ("targetoid", "hbp")):
                b = self.rows[k].choices.buttons[oid]
                b.setVisible((hba if oid == "tp" else hbp) or b.isChecked())
            ct = (report.get("answers") or {}).get("modality") == "ct"
            for k, ids in LR.MRI_ONLY.items():          # diffusion, T2, iron sparing: MRI only
                for oid in ids:
                    b = self.rows[k].choices.buttons[oid]
                    b.setVisible(not ct or b.isChecked())
        no_cat = ev.get("no_cat")
        calc = ev.get("cat")
        fin = ev.get("final")
        if no_cat:
            set_badge(self.badge, None, "bez kategorije")
            self.why.setText(f"Bez LI-RADS kategorije: {no_cat}.")
        else:
            changed = self.obs.get("cat_final") in self.cats and self.obs["cat_final"] != calc
            set_badge(self.badge, fin, fin or "–")
            steps = "; ".join(ev.get("why") or [])
            self.why.setText((f"Izračunato: {calc or '—'}" + (f" ({steps})" if steps else "")
                              + (f". U izveštaju: {fin} (promenio lekar)." if changed else ".")))
        self.final.setEnabled(not no_cat and not self._ro)
        changed = not no_cat and self.obs.get("cat_final") in self.cats and self.obs["cat_final"] != calc
        self.reason.setVisible(changed)
        notes = list(ev.get("notes") or [])
        self.notes.setText("\n".join(notes))
        self.notes.setVisible(bool(notes))
        theme.set_tone(self.notes, "warn" if notes else None)
        prev = []
        if vals.get("prev_cat"):
            prev.append(f"Na ranijem BRPIS izveštaju: {vals['prev_cat']}")
        if vals.get("prev_threshold"):
            prev.append("prag rasta je već utvrđen (ostaje)")
        g = ev.get("growth")
        if g:
            prev.append(f"rast od ranijeg pregleda {LR.growth_text(g)}"
                        + (" – prag rasta ispunjen" if g["threshold"] else ""))
        self.prev.setText("; ".join(prev) + ("." if prev else ""))
        self.prev.setVisible(bool(prev))
        self.risk.setText(f"Objavljeni udeo: {LR.RISK_PCT[fin]} ({LR.RISK_SOURCE})" if show_risk and fin in LR.RISK_PCT
                          else "")
        self.risk.setVisible(bool(self.risk.text()))
        adv = ev.get("advice") or ""
        self.advice.setText(adv or ("—" if not no_cat else "Bez preporuke po kategoriji."))
        self.advice_box.setEnabled(bool(adv) and not self._ro)

    def set_missing(self, keys: set[str]):
        for k, row in self.rows.items():
            row.set_missing(f"o{self.n}.{k}" in keys)

    def set_orders(self, lines: list[str], results: list[str]):
        """v0.145.0: the observation's orders (number, stage) and the result of each signed case."""
        self.orders_line.setText("\n".join(lines))
        self.orders_line.setVisible(bool(lines))
        self.result_line.setText("\n".join(f"Patologija – {r}" for r in results))
        self.result_line.setVisible(bool(results))

    def set_read_only(self, ro: bool):
        self._ro = ro
        for row in self.rows.values():
            row.set_read_only(ro)
        self.final.setEnabled(not ro and self.kind != LR.KIND_US)
        self.reason.setReadOnly(ro)
        self.advice_box.setEnabled(not ro)
        self.rm.setVisible(not ro)


class SummaryBox(QGroupBox):
    """US surveillance: the one category of the examination – calculated with its steps, the doctor's category with
    a reason, the advice line (by category and visualisation score) with its print tick."""
    changed = Signal()

    def __init__(self, title: str, parent=None):
        super().__init__(title, parent)
        v = QVBoxLayout(self)
        top = QHBoxLayout()
        self.badge = _badge()
        top.addWidget(self.badge)
        self.why = _hint()
        top.addWidget(self.why, 1)
        v.addLayout(top)
        self.notes = _hint()
        self.notes.hide()
        v.addWidget(self.notes)
        fin = QHBoxLayout()
        fin.addWidget(QLabel("Kategorija u izveštaju:"))
        self.final = QComboBox()
        self.final.addItem(CALCULATED, "")
        for c in LR.US_CATS:
            self.final.addItem(f"{c} – {LR.US_NAMES[c]}", c)
        self.final.currentIndexChanged.connect(lambda _i: self.changed.emit())
        fin.addWidget(self.final)
        fin.addStretch(1)
        v.addLayout(fin)
        self.reason = QLineEdit(placeholderText="razlog promene izračunate kategorije (obavezan, ide u izveštaj)")
        self.reason.textEdited.connect(lambda _t: self.changed.emit())
        v.addWidget(self.reason)
        arow = QHBoxLayout()
        self.advice_box = QCheckBox("Štampaj preporuku:")
        self.advice_box.setChecked(True)
        self.advice_box.toggled.connect(lambda _on: self.changed.emit())
        arow.addWidget(self.advice_box, 0, Qt.AlignTop)
        self.advice = QLabel()
        self.advice.setWordWrap(True)
        arow.addWidget(self.advice, 1)
        v.addLayout(arow)
        self._ro = False

    def set_values(self, summary: dict | None):
        s = summary or {}
        for w in (self.final, self.advice_box):
            w.blockSignals(True)
        self.final.setCurrentIndex(max(0, self.final.findData(s.get("cat_final") or "")))
        self.advice_box.setChecked(s.get("advice_print", True) is not False)
        for w in (self.final, self.advice_box):
            w.blockSignals(False)
        self.reason.setText(s.get("reason") or "")

    def collect(self) -> dict:
        return {"cat_final": self.final.currentData() or None, "reason": self.reason.text().strip(),
                "advice_print": self.advice_box.isChecked()}

    def refresh(self, ev: dict):
        na = ev.get("na")
        if na:
            set_badge(self.badge, None, "bez kategorije")
            self.why.setText(f"Bez LI-RADS kategorije: {na}.")
        else:
            calc, fin = ev.get("cat"), ev.get("final")
            set_badge(self.badge, fin, fin or "–")
            steps = "; ".join(ev.get("why") or [])
            self.why.setText(f"Izračunato: {calc or '—'}" + (f" ({steps})" if steps else "")
                             + (f". U izveštaju: {fin} (promenio lekar)." if ev.get("changed") else "."))
        notes = list(ev.get("notes") or [])
        self.notes.setText("\n".join(notes))
        self.notes.setVisible(bool(notes))
        theme.set_tone(self.notes, "warn" if notes else None)
        self.final.setEnabled(not na and not self._ro)
        self.reason.setVisible(bool(ev.get("changed")))
        adv = ev.get("advice") or ""
        self.advice.setText(adv or ("—" if not na else "Bez preporuke po kategoriji."))
        self.advice_box.setEnabled(bool(adv) and not self._ro)

    def set_read_only(self, ro: bool):
        self._ro = ro
        self.final.setEnabled(not ro)
        self.reason.setReadOnly(ro)
        self.advice_box.setEnabled(not ro)


# ------------------------------------------------------------------------------------------------ the form
class ReportForm(QWidget):
    """The form of one report kind: CT/MRI diagnosis (exam, AFP, observations, conclusion) or US surveillance (exam,
    AFP, visualisation score, observations, liver and vessels, the category of the examination, conclusion)."""
    changed = Signal()
    order = Signal(object)                     # v0.145.0: observation n („Uputnica za biopsiju…”)

    def __init__(self, parent=None, kind: str = LR.KIND_CTMR):
        super().__init__(parent)
        self.kind = kind
        self._loading = False
        us = kind == LR.KIND_US
        v = QVBoxLayout(self)
        self.na = QLabel()
        self.na.setWordWrap(True)
        self.na.setObjectName("banner")
        self.na.hide()
        v.addWidget(self.na)
        self.rows: dict[str, FieldRow] = {}
        tra = kind == LR.KIND_TRA
        v.addWidget(self._group("1. Pregled i pacijent",
                                LR.US_EXAM_FIELDS if us else LR.TRA_EXAM_FIELDS if tra else LR.EXAM_FIELDS))
        lab = QGroupBox("2. AFP (po potrebi)")
        lv = QVBoxLayout(lab)
        if us:
            # v0.146.0: the referrer's judgement (LI-RADS US v2024 Core p.13, p.30); only the tick changes the advice
            lv.addWidget(_hint("Vrednost se ne tumači i ne menja kategoriju. Preporuku menja samo procena „Pozitivan” "
                               "lekara koji je uputio pacijenta. Prazno se ne štampa. Referentni opseg postavlja "
                               "administrator."))
        else:
            lv.addWidget(_hint("Samo za opis; vrednost ne menja kategoriju ni preporuku. Prazno se ne štampa. "
                               "Referentni opseg postavlja administrator."))
        self.lab_grid = QGridLayout()
        lv.addLayout(self.lab_grid)
        if us:
            row = FieldRow(LR.US_AFP_POS)
            row.changed.connect(self._changed)
            self.rows[LR.US_AFP_POS.key] = row
            lv.addWidget(row)
        self.afp: LabRow | None = None
        v.addWidget(lab)
        if us:
            v.addWidget(self._group("3. Prikazivost jetre (VIS)", LR.US_VIS_FIELDS))
        obs = QGroupBox("4. Opservacije" if us else "3. Lečene opservacije" if tra else "3. Opservacije")
        self.obs_box = QVBoxLayout(obs)
        nrow = QHBoxLayout()
        self.no_obs = QCheckBox("Bez opservacija u jetri")
        self.no_obs.toggled.connect(self._no_obs)
        nrow.addWidget(self.no_obs)
        self.advice_none = QCheckBox("Štampaj preporuku: " + LR.ADVICE_NONE)
        self.advice_none.setChecked(True)
        self.advice_none.toggled.connect(lambda _on: self._changed())
        nrow.addWidget(self.advice_none, 1)
        self.obs_box.addLayout(nrow)
        self.add_btn = QPushButton("Dodaj opservaciju")
        self.add_btn.clicked.connect(lambda: self.add_obs())
        self.obs_box.addWidget(self.add_btn, 0, Qt.AlignLeft)
        v.addWidget(obs)
        if tra:
            self.no_obs.hide()                    # a treatment-response report needs a treated observation
            self.advice_none.hide()
            self.obs_box.insertWidget(0, _hint("Samo lečene opservacije. Nove ili nelečene opservacije van lečene "
                                               "zone opisuju se u izveštaju CT/MR jetre – dijagnostika."))
        self.summary: SummaryBox | None = None
        if us:
            self.advice_none.hide()               # the advice of US-1 is on the category box
            self.advice_none.setChecked(False)
            v.addWidget(self._group("5. Jetra, krvni sudovi i ostali nalaz", LR.US_FINDING_FIELDS))
            self.summary = SummaryBox("6. Kategorija i preporuka")
            self.summary.changed.connect(self._changed)
            v.addWidget(self.summary)
        concl = QGroupBox("7. Zaključak" if us else "4. Zaključak")
        cv = QVBoxLayout(concl)
        self.conclusion = FieldRow(LR.CONCLUSION)
        self.conclusion.changed.connect(self._changed)
        cv.addWidget(self.conclusion)
        v.addWidget(concl)
        v.addStretch(1)
        self.cards: list[ObsCard] = []
        self._order_allowed = False
        self._orders: tuple[dict, dict] = ({}, {})
        self._loading = False

    def _group(self, title: str, fields) -> QGroupBox:
        box = QGroupBox(title)
        lay = QVBoxLayout(box)
        for f in fields:
            row = FieldRow(f)
            row.changed.connect(self._changed)
            self.rows[f.key] = row
            lay.addWidget(row)
        return box

    def _changed(self):
        if not self._loading:
            self.changed.emit()

    def _no_obs(self, on: bool):
        if on and self.cards and not self._loading:
            if QMessageBox.question(self, TITLE, "Ukloniti sve opservacije iz izveštaja?") != QMessageBox.Yes:
                self.no_obs.blockSignals(True)
                self.no_obs.setChecked(False)
                self.no_obs.blockSignals(False)
                return
            for c in list(self.cards):
                self._drop(c)
        self.add_btn.setEnabled(not on)
        self.advice_none.setVisible(on and self.kind != LR.KIND_US)
        self._changed()

    def _drop(self, card: ObsCard):
        self.cards.remove(card)
        card.setParent(None)
        card.deleteLater()

    def add_obs(self, obs: dict | None = None) -> ObsCard:
        if obs is None:
            n = LR.next_n([c.collect() for c in self.cards])
            obs = {LR.KIND_US: LR.us_new_obs, LR.KIND_TRA: LR.tra_new_obs}.get(self.kind, LR.new_obs)(n)
        card = ObsCard(obs, kind=self.kind)
        card.changed.connect(self._changed)
        card.remove.connect(self.remove_obs)
        card.order.connect(lambda c: self.order.emit(c.n))
        card.order_btn.setVisible(self._order_allowed)
        lines, results = self._orders
        card.set_orders(lines.get(card.n) or [], results.get(card.n) or [])
        self.cards.append(card)
        self.obs_box.insertWidget(self.obs_box.count() - 1, card)
        if not self._loading:
            self.no_obs.setChecked(False)
            self._changed()
        return card

    def remove_obs(self, card: ObsCard):
        if QMessageBox.question(self, TITLE, f"Ukloniti opservaciju {card.n}?") != QMessageBox.Yes:
            return
        self._drop(card)
        self._changed()

    def set_order_allowed(self, on: bool):
        """v0.145.0: „Uputnica za biopsiju…” on each observation card (who may order)."""
        self._order_allowed = on
        for c in self.cards:
            c.order_btn.setVisible(on)

    def set_orders(self, lines: dict, results: dict):
        """{observation n: [order lines]} and {n: [result lines]} under the cards."""
        self._orders = (lines, results)
        for c in self.cards:
            c.set_orders(lines.get(c.n) or [], results.get(c.n) or [])

    def card(self, n) -> ObsCard | None:
        return next((c for c in self.cards if c.n == n), None)

    def set_afp(self, row: dict):
        if self.afp is not None:
            for w in self.afp.widgets():
                w.setParent(None)
                w.deleteLater()
        self.afp = LabRow(self.lab_grid, 0, row, self._changed)
        self.lab_grid.setColumnStretch(4, 1)

    def load(self, report: dict, afp_setting: dict):
        self._loading = True
        try:
            a, c = report.get("answers") or {}, report.get("comments") or {}
            for k, row in self.rows.items():
                row.set_value(a.get(k))
                row.comment.setText(c.get(k) or "")
            self.conclusion.set_value(a.get("conclusion"))
            self.conclusion.comment.setText(c.get("conclusion") or "")
            for card in list(self.cards):
                self._drop(card)
            for o in report.get("observations") or []:
                self.add_obs(o)
            self.no_obs.setChecked(bool(report.get("no_obs")))
            self.add_btn.setEnabled(not report.get("no_obs"))
            self.advice_none.setChecked(report.get("advice_none", True) is not False)
            self.advice_none.setVisible(bool(report.get("no_obs")) and self.kind != LR.KIND_US)
            if self.summary is not None:
                self.summary.set_values(report.get("summary"))
            self.set_afp(LR.afp_row(report.get("afp"), afp_setting))
        finally:
            self._loading = False

    def collect(self, report: dict) -> dict:
        a, c = {}, {}
        for k, row in list(self.rows.items()) + [("conclusion", self.conclusion)]:
            val = row.value()
            if val not in ("", [], None, False):
                a[k] = val
            if row.comment.text().strip():
                c[k] = row.comment.text().strip()
        afp = self.afp.collect() if self.afp is not None else None
        out = dict(report, answers=a, comments=c, observations=[card.collect() for card in self.cards],
                   no_obs=self.no_obs.isChecked(), advice_none=self.advice_none.isChecked(),
                   afp=afp if afp and TL.filled(afp) else None)
        if self.summary is not None:
            out["summary"] = self.summary.collect()
        return out

    def refresh(self, report: dict, show_risk: bool):
        ev = as_signed(report, LR.evaluate(report))
        na = ev.get("na")
        self.na.setText(f"LI-RADS kategorije se ne primenjuju: {na}." if na else "")
        self.na.setVisible(bool(na))
        a = report.get("answers") or {}
        if self.kind == LR.KIND_US:
            vis = a.get("vis")
            self.rows["vis_reason"].setVisible(vis in ("B", "C") or bool(LR.as_list(a.get("vis_reason"))))
            for k in ("visc_risk", "prev_visc"):
                self.rows[k].setVisible(vis == "C" or bool(a.get(k)))
            self.rows["distortion_segments"].setVisible(bool(a.get("distortion")))
            self.rows["thrombus_flow"].setVisible(bool(LR.as_list(a.get("thrombus"))))
            for card in self.cards:
                card.refresh_us(ev["obs"].get(card.n))
            self.summary.refresh(ev)
        else:
            self.rows["hbp_ok"].setVisible("hbp" in LR.as_list(a.get("phases")) and self.kind == LR.KIND_CTMR
                                           or self.kind == LR.KIND_TRA and "hbp" in LR.as_list(a.get("phases")))
            for card in self.cards:
                card.refresh(report, ev.get(card.n) or {}, show_risk)
        if self.afp is not None:
            self.afp.update_flag()

    def set_read_only(self, ro: bool):
        for row in list(self.rows.values()) + [self.conclusion]:
            row.set_read_only(ro)
        for card in self.cards:
            card.set_read_only(ro)
        self.no_obs.setEnabled(not ro)
        self.advice_none.setEnabled(not ro)
        self.add_btn.setVisible(not ro)
        if self.summary is not None:
            self.summary.set_read_only(ro)
        if self.afp is not None:
            for w in self.afp.widgets():
                w.setEnabled(not ro)

    def mark_missing(self, keys: set[str]):
        for k, row in self.rows.items():
            row.set_missing(k in keys)
        for card in self.cards:
            card.set_missing(keys)


# ------------------------------------------------------------------------------------------------ the window
class LiradsWindow(QMainWindow):
    RESCUE_KIND = "lirads"           # U2: a draft that cannot be saved quietly is kept on this PC (update_ui.rescue)

    def __init__(self, db, user: User | None, parent=None):
        super().__init__(parent)
        if parent is not None:
            self.setWindowFlag(Qt.Window, True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.db, self.user = db, user
        self.store = LR.LiradsStore(db.conn)
        self.report: dict = LR.blank()
        self.dirty = False
        self._loading = False
        self._stamp = None
        self.selected: int | None = None          # the observation selected on the diagram
        self._results: dict = {}                  # v0.145.0: {observation n: [result lines]} of the signed cases
        self._orders_stamp = None
        self.setWindowTitle(f"BRPIS – {TITLE}")
        self.resize(1600, 960)
        self._build_toolbar()
        self._build_ui()
        self.refresh_list()
        self.new_exam(ask=False)
        self._list_timer = QTimer(self, interval=LIST_REFRESH_MS)
        self._list_timer.timeout.connect(self._tick)
        self._list_timer.start()

    # ---------------------------------------------------------------- building
    def _is_admin(self) -> bool:
        return self.user is None or self.user.can("settings")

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
        nmenu = QMenu(self)
        self.a_new_kind = {}
        for kind, label in LR.KIND_LABELS.items():
            self.a_new_kind[kind] = nmenu.addAction(label, lambda k=kind: self.new_exam(kind=k))
        nbtn = QToolButton(text="Novi pregled ▾")
        nbtn.setToolTip("Novi izveštaj: CT/MR jetre ili ultrazvuk jetre (praćenje). Ctrl+N: nova vrsta kao sadašnja.")
        nbtn.setMenu(nmenu)
        nbtn.setPopupMode(QToolButton.InstantPopup)
        tb.addWidget(nbtn)
        self.a_new = QAction("Novi pregled", self)
        self.a_new.setShortcut(QKeySequence("Ctrl+N"))
        self.a_new.triggered.connect(lambda: self.new_exam())
        self.addAction(self.a_new)
        self.a_save = act("Sačuvaj", lambda: self.save(), "Ctrl+S")
        self.a_final = act("Finalizuj", self.finalize, "Ctrl+Shift+F",
                           tip="Potpisuje izveštaj (traži se vaša BRPIS lozinka)")
        self.a_reopen = act("Izmeni izveštaj", self.reopen,
                            tip=f"Potpisan izveštaj menja radiolog koji ga je potpisao (do {LR.REOPEN_DAYS} dana) ili "
                                "administrator, uz razlog")
        tb.addSeparator()
        self.a_take = act("Preuzmi lezije", self.take_previous,
                          tip="Opservacije iz poslednjeg potpisanog LI-RADS izveštaja istog pacijenta (isti brojevi i "
                              "segmenti; ranija veličina i datum za prag rasta). Stariji pregledi porede se ručno.")
        self.a_add = act("Dodaj opservaciju", lambda: self._add_obs(), "Ctrl+Shift+N")
        pmenu = QMenu(self)
        pmenu.addAction("Štampaj izveštaj…", self.print_report)
        pmenu.addAction("Sačuvaj izveštaj kao PDF…", self.save_pdf)
        pbtn = QToolButton(text="Štampa ▾")
        pbtn.setMenu(pmenu)
        pbtn.setPopupMode(QToolButton.InstantPopup)
        self.a_print = tb.addWidget(pbtn)
        self.a_copy = act("Kopiraj izveštaj", self.copy_report, "Ctrl+Shift+C")
        if self._is_admin():
            smenu = QMenu(self)
            smenu.addAction("Referentni opseg AFP…", self.edit_afp)
            self.a_risk = smenu.addAction("Prikaži objavljene udele HCC na ekranu")
            self.a_risk.setCheckable(True)
            self.a_risk.setChecked(self._show_risk())
            self.a_risk.toggled.connect(self.set_risk)
            sbtn = QToolButton(text="Podešavanja ▾")
            sbtn.setMenu(smenu)
            sbtn.setPopupMode(QToolButton.InstantPopup)
            self.a_settings = tb.addWidget(sbtn)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        self.toolbar = tb

    def _build_ui(self):
        split = QSplitter()
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lt = QLabel("LI-RADS pregledi")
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
        self._set_form(LR.KIND_CTMR)
        mv.addWidget(self.scroll, 1)
        split.addWidget(mid)
        self.tabs = QTabWidget()
        self.text = QPlainTextEdit(readOnly=True)
        f = QFont("Consolas")
        f.setStyleHint(QFont.Monospace)
        f.setPointSize(9)
        self.text.setFont(f)
        self.tabs.addTab(self.text, "Izveštaj")
        self.missing_list = QListWidget()
        self.missing_list.itemActivated.connect(self._missing_clicked)
        self.missing_list.itemClicked.connect(self._missing_clicked)
        self.tabs.addTab(self.missing_list, "Nedostaje")
        self.map_panel = self._build_map_panel()
        self.tabs.addTab(self.map_panel, "Šema")
        self.path_tab = None
        if self._sees_pathology():                   # v0.145.0: the signed report of the case of each order
            self.path_tab = self._build_path_tab()
            self.tabs.addTab(self.path_tab, "Patologija")
        self.tabs.setMaximumWidth(560)
        split.addWidget(self.tabs)
        split.setSizes([220, 1000, 480])
        split.setStretchFactor(1, 1)
        self.setCentralWidget(split)
        self.status_label = QLabel()
        self.statusBar().addWidget(self.status_label, 1)

    def _build_map_panel(self) -> QWidget:
        """v0.144.0: the liver diagram – Couinaud segments, front view; a click places the selected observation (a new
        one when none is selected) and sets its segment; a click on a marker selects the observation. On screen only."""
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        self.place_btn = QPushButton("Postavi klikom")
        self.place_btn.setCheckable(True)
        self.place_btn.setChecked(True)
        self.place_btn.setToolTip("Klik na šemu upisuje mesto i segment izabrane opservacije; klik na oznaku bira "
                                  "opservaciju")
        self.place_btn.toggled.connect(lambda _on: self._placing())
        top.addWidget(self.place_btn)
        self.map_new_btn = QPushButton("Nova opservacija")
        self.map_new_btn.setToolTip("Dodaje novu opservaciju; sledeći klik na šemu upisuje njeno mesto i segment")
        self.map_new_btn.clicked.connect(self._map_new)
        top.addWidget(self.map_new_btn)
        self.map_pick_label = _hint()
        top.addWidget(self.map_pick_label, 1)
        v.addLayout(top)
        self.map = LiverMap()
        self.map.placed.connect(self._map_placed)
        self.map.picked.connect(lambda n: self.select_obs(n, show_map=False))
        v.addWidget(self.map, 1)
        leg = QHBoxLayout()
        self.map_legend = []
        for _i in range(4):
            sw = _badge()
            leg.addWidget(sw)
            self.map_legend.append(sw)
        leg.addStretch(1)
        v.addLayout(leg)
        hint = _hint("Šema je pogled spreda: desni režanj pacijenta je levo. Klik upisuje mesto i segment izabrane "
                     "opservacije (ako je segment već označen, ostali označeni segmenti ostaju); klik na oznaku bira "
                     "opservaciju u obrascu. Oznake su numerisane kao opservacije, boja prema kategoriji. "
                     "Šema se ne štampa.")
        hint.setWordWrap(True)
        v.addWidget(hint)
        return w

    def _editable(self) -> bool:
        return self.report.get("status") != "final" and LR.may_edit(self.user)

    def _placing(self):
        self.map.set_placing(self.place_btn.isChecked() and self._editable())
        self.map_new_btn.setEnabled(self._editable())

    def select_obs(self, n: int | None, show_map: bool = True):
        """The observation selected on the diagram: its marker ringed, its card titled and shown in the form."""
        card = self.form.card(n)
        self.selected = n if card is not None else None
        for c in self.form.cards:
            c.picked = c is card
            c.retitle()
        if card is not None:
            QTimer.singleShot(0, card, lambda: self.scroll.ensureWidgetVisible(card, 0, 40))
        if show_map:
            self.tabs.setCurrentWidget(self.map_panel)
        self._refresh()

    def _map_new(self):
        if not self._editable():
            return
        card = self.form.add_obs()
        self.select_obs(card.n)

    def _map_placed(self, x: float, y: float, seg: str):
        """A click on the liver: the selected observation (a new one when none is selected) takes the place; its
        segments become the clicked one, unless that segment is already ticked (then the others stay)."""
        if not self._editable():
            return
        card = self.form.card(self.selected)
        if card is None:
            card = self.form.add_obs()
        card.obs["pos"] = [round(x), round(y)]            # drawing units, whole numbers; never printed
        segs = LR.as_list((card.obs.get("values") or {}).get("segments"))
        if seg not in segs:
            card.rows["segments"].set_value([seg])
        card.collect()
        self.select_obs(card.n, show_map=False)
        self._changed()

    def _refresh_map(self, r: dict):
        try:
            ev = LR.evaluate(r)
        except Exception:                          # a half-filled form must never break the diagram
            ev = {}
        obs = r.get("observations") or []
        res = self._results or {}
        self.map.set_points([obs_point(r, o, ev, "\n".join(res.get(o.get("n")) or [])) for o in obs], self.selected)
        legend = {LR.KIND_US: (("US-1", "US-1"), ("US-2", "US-2"), ("US-3", "US-3")),
                  LR.KIND_TRA: (("LR-TR Nonviable", "Nonviable"), ("LR-TR Nonprogressing", "Nonprogressing"),
                                ("LR-TR Equivocal", "Equivocal"), ("LR-TR Viable", "Viable"))
                  }.get(LR.kind_of(r), (("LR-2", "LR-1/2"), ("LR-3", "LR-3"), ("LR-4", "LR-4"),
                                         ("LR-5", "LR-5/M/TIV")))
        for i, sw in enumerate(self.map_legend):
            if i < len(legend):
                set_badge(sw, *legend[i])
            sw.setVisible(i < len(legend))
        no_seg = [str(o.get("n")) for o in obs if not LR.as_list((o.get("values") or {}).get("segments"))]
        text = (f"Izabrana: opservacija {self.selected}" if self.selected
                else "Nijedna opservacija nije izabrana – klik dodaje novu")
        if not self._editable():
            text = "Izveštaj se ne menja – klik na oznaku bira opservaciju"
        if no_seg:
            text += f" · bez segmenta: {', '.join(no_seg)}"
        self.map_pick_label.setText(text)

    def _set_form(self, kind: str):
        """A form for the report kind (a report of another kind gets a new form)."""
        self.form = ReportForm(kind=kind)
        self.form.changed.connect(self._changed)
        self.form.order.connect(self.order_biopsy)
        self.scroll.setWidget(self.form)          # the old form is deleted by the scroll area

    # ---------------------------------------------------------------- v0.145.0: the liver biopsy order
    def _sees_pathology(self) -> bool:
        return ui_visible(self.user, "lirads_pathology")

    def _may_order(self) -> bool:
        return LRO.may_order(self.user) and ui_visible(self.user, "lirads_order")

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
        self.path_panel = PathologyPanel(self.db, LRO.LIRADS, self._names())
        v.addWidget(self.path_panel, 1)
        self._path_orders: list[dict] = []
        return w

    def _fill_path_pick(self, orders: list[dict]):
        keep = self.path_pick.currentData()
        self._path_orders = [o for o in orders if o["stage"] != "cancelled"]
        self.path_pick.blockSignals(True)
        self.path_pick.clear()
        for o in self._path_orders:
            self.path_pick.addItem(f"{o['number']} · opservacija {o.get('obs_n')} · biopsija jetre · "
                                   f"{LRO.STAGES.get(o['stage'], '')}", o["id"])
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
            self.path_panel.line.setText("Za ovaj pregled nema uputnica za biopsiju." if self.report.get("id")
                                         else "Sačuvajte izveštaj; uputnica za biopsiju je na svakoj opservaciji.")

    def _load_orders(self):
        """Under each observation card: its orders with their stage, and the diagnosis line of each signed case; the
        markers of the diagram; the picker of „Patologija”."""
        lines: dict = {}
        results: dict = {}
        orders: list[dict] = []
        rid = self.report.get("id")
        sees = self._sees_pathology()
        if rid is not None:
            try:
                orders = LRO.LiradsOrderStore(self.db.conn).of_report(rid)
                for o in orders:
                    text = LRO.stage_line(o)
                    if o["stage"] == "received":
                        from .. import order_links as L
                        text += " · " + L.order_case_text(self.db.conn, LRO.LIRADS, o["id"])
                    lines.setdefault(o.get("obs_n"), []).append(text)
                if sees:
                    results = LRO.results_of_report(self.db.conn, rid, getattr(self.db, "protocols", None))
            except storage.Errors:
                lines, results, orders = {}, {}, []
        self._results = results
        self.form.set_orders(lines, results)
        self._refresh_map(self.collect() if self.report.get("status") != "final" else self.report)
        if sees and self.path_tab is not None:
            self._fill_path_pick(orders)

    def _pick_order(self, orders: list[dict]):
        """An open order of the observation exists: which one to open, or a new one (None); False: nothing."""
        menu = QMenu(self)
        for o in orders:
            menu.addAction(f"Otvori {o['number']}").setData(o["id"])
        menu.addSeparator()
        new = menu.addAction("Nova uputnica…")
        chosen = menu.exec(QCursor.pos())
        if chosen is None:
            return False
        if chosen is new:
            return None
        return next((o for o in orders if o["id"] == chosen.data()), False)

    def order_biopsy(self, n: int):
        """„Uputnica za biopsiju…” on an observation card: the report is saved first (the order needs it), then the
        order dialog; with an open order of the observation the doctor picks it or a new one."""
        if not self._may_order():
            return
        if self.report.get("status") != "final" and (self.report.get("id") is None or self.dirty):
            if not self.save():
                return
        if self.report.get("id") is None:
            return
        from .lirads_orders import LiradsOrderDialog
        try:
            report = self.store.get(self.report["id"])
            mine = [o for o in LRO.LiradsOrderStore(self.db.conn).of_report(self.report["id"])
                    if o.get("obs_n") == n and o["stage"] in LRO.WAITING]
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return
        if report is None:
            return
        order = None
        if mine:
            order = self._pick_order(mine)
            if order is False:
                return
        dlg = LiradsOrderDialog(self.db, self.user, report, order=order, n=n, parent=self)
        dlg.exec()
        self._load_orders()

    def _build_header(self) -> QWidget:
        w = QWidget()
        g = QGridLayout(w)
        g.addWidget(QLabel("ID pacijenta:"), 0, 0)
        self.f_patient = QLineEdit(placeholderText="1–999999")
        self.f_patient.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,6}")))
        self.f_patient.setToolTip(LR.PATIENT_ID_RULE)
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
        g.addWidget(QLabel("Pravila:"), 1, 2)
        self.f_rules = QLabel(LR.EDITION)
        g.addWidget(self.f_rules, 1, 3)
        g.setColumnStretch(1, 1)
        g.setColumnStretch(3, 1)
        self.state_banner = QLabel()
        self.state_banner.setObjectName("banner")
        self.state_banner.setWordWrap(True)
        self.state_banner.hide()
        g.addWidget(self.state_banner, 2, 0, 1, 4)
        return w

    # ---------------------------------------------------------------- settings (the Administrator)
    def _show_risk(self) -> bool:
        return LR.risk_shown(self.db.setting)

    def _afp_setting(self) -> dict:
        try:
            return LR.afp_setting(self.db.setting)
        except storage.Errors:
            return LR.afp_setting(lambda _k: None)

    def set_risk(self, on: bool):
        try:
            LR.save_risk_setting(self.db.set_setting, self.user, on)
        except (LR.LiradsError, *storage.Errors) as e:
            QMessageBox.information(self, TITLE, str(e) if isinstance(e, LR.LiradsError) else DB_AWAY)
            return
        self._refresh()

    def edit_afp(self) -> bool:
        d = AfpDialog(self._afp_setting(), self)
        if d.exec() != QDialog.Accepted:
            return False
        try:
            LR.save_afp_setting(self.db.set_setting, self.user, *d.values())
        except LR.LiradsError as e:
            QMessageBox.warning(self, "Referentni opseg AFP", str(e))
            return False
        except TL.LabError as e:
            QMessageBox.warning(self, "Referentni opseg AFP", str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return False
        if self.report.get("status") != "final":
            afp = self.form.afp.collect() if self.form.afp is not None else None
            self.form.set_afp(LR.afp_row(afp, self._afp_setting()))
            self._refresh()
        return True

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
            it = QListWidgetItem(f"{r['patient_id']} · {LR.date_label(r['exam_date'])} · "
                                 f"{KIND_SHORT.get(r.get('kind') or LR.KIND_CTMR, '')}\n"
                                 f"{r.get('lr_max') or '—'} · {STATUS.get(r['status'], r['status'])}")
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
        try:
            stamp = self.store.stamp()
        except storage.Errors as e:                     # RCN1: told in the status line and logged, not swallowed
            dbguard.note(e, f"{self.windowTitle()}: spisak", self.status_label.setText,
                         "Baza trenutno nije dostupna – spisak pregleda se ne osvežava.")
            return
        if stamp != self._stamp:
            self.refresh_list()
        if self.report.get("id") is not None:          # v0.145.0: an order received or a case signed meanwhile
            try:
                orders = (LRO.LiradsOrderStore(self.db.conn).stamp(), LRO.stamp(self.db.conn))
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
        try:
            return [u for u in self.db.users.all() if u.active and u.role == "radiologist"]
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

    def new_exam(self, ask: bool = True, kind: str | None = None):
        if ask and not self._confirm_discard():
            return
        me = self.user.username if self.user is not None and self.user.role != "admin" else ""
        keep = self.f_patient.text().strip() if kind is not None and self.report.get("id") is None else ""
        self.load(LR.blank_of(kind or self.form.kind, keep, date.today().isoformat(), me))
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
        self.selected = None
        try:
            self.report = report
            self.f_patient.setText(report.get("patient_id") or "")
            try:
                d = date.fromisoformat(report.get("exam_date") or "")
                self.f_date.setDate(QDate(d.year, d.month, d.day))
            except ValueError:
                self.f_date.setDate(QDate.currentDate())
            self._fill_doctors(report.get("doctor"))
            self.f_rules.setText(LR.EDITIONS.get(report.get("rules") or LR.RULES, LR.EDITION))
            if LR.kind_of(report) != self.form.kind:
                self._set_form(LR.kind_of(report))
            self.form.load(report, self._afp_setting())
        finally:
            self._loading = False
        self.dirty = False
        self._results = {}
        self._apply_status()
        self._refresh()
        self._load_orders()
        self.refresh_list()

    def collect(self) -> dict:
        r = self.form.collect(self.report)
        d = self.f_date.date()
        return dict(r, patient_id=self.f_patient.text().strip(), exam_date=date(d.year(), d.month(), d.day()).isoformat(),
                    doctor=self.f_doctor.currentData() or self.report.get("doctor") or "")

    def _changed(self):
        if self._loading:
            return
        if self.report.get("status") != "final":
            self.dirty = True
        self._refresh()

    def _refresh(self):
        r = self.collect() if self.report.get("status") != "final" else self.report
        try:
            show_risk = self._show_risk()
        except storage.Errors:
            show_risk = False
        self.form.refresh(r, show_risk)
        text = r.get("report_text") if r.get("status") == "final" and r.get("report_text") \
            else LR.report_text(r, self._names())
        if self.text.toPlainText() != text:      # IW3: setting the same text again jumped the tab back to the top
            self.text.setPlainText(text)
        gaps = LR.missing(r) if r.get("status") != "final" else []
        self.missing_list.clear()
        for k, t in gaps:
            it = QListWidgetItem(t)
            it.setData(Qt.UserRole, k)
            self.missing_list.addItem(it)
        if not gaps:
            it = QListWidgetItem("Ništa ne nedostaje." if r.get("status") != "final" else "Izveštaj je potpisan.")
            it.setFlags(Qt.NoItemFlags)
            self.missing_list.addItem(it)
        self.tabs.setTabText(1, f"Nedostaje ({len(gaps)})" if gaps else "Nedostaje")
        self.form.mark_missing({k for k, _t in gaps})
        self._refresh_map(r)
        top = LR.highest(r)
        self.status_label.setText(
            f"{STATUS.get(r.get('status'), '')} · " + (f"najozbiljnija kategorija {top}" if top else "bez kategorije")
            + (" · nesačuvane izmene" if self.dirty else ""))

    def _apply_status(self):
        r = self.report
        final = r.get("status") == "final"
        may = LR.may_edit(self.user)
        ro = final or not may
        self.form.set_read_only(ro)
        for w in (self.f_patient, self.f_date, self.f_doctor):
            w.setEnabled(not ro)
        self.a_save.setEnabled(not ro)
        self.a_final.setEnabled(not ro)
        self.a_take.setEnabled(not ro and LR.kind_of(r) in (LR.KIND_CTMR, LR.KIND_TRA))
        self.a_add.setEnabled(not ro)
        self.a_reopen.setEnabled(final and LR.may_reopen(self.user, r))
        self.form.set_order_allowed(self._may_order())
        self._placing()
        if final:
            who = r.get("finalized_by") or ""
            self.state_banner.setText(f"Potpisan izveštaj ({self._names().get(who, who)}, "
                                      f"{(r.get('finalized_at') or '').replace('T', ' ')[:16]}) – samo čitanje.")
        self.state_banner.setVisible(final)

    def _add_obs(self):
        if self.report.get("status") == "final":
            return
        card = self.form.add_obs()
        QTimer.singleShot(0, card, lambda: self.scroll.ensureWidgetVisible(card, 0, 40))

    def _missing_clicked(self, item):
        key = item.data(Qt.UserRole) or ""
        if key.startswith("o") and "." in key:
            try:
                n = int(key[1:].split(".")[0])
            except ValueError:
                return
            card = self.form.card(n)
            if card is not None:
                row = card.rows.get(key.split(".", 1)[1])
                self.scroll.ensureWidgetVisible(row if row is not None and row.isVisible() else card, 0, 40)
        elif key in self.form.rows:
            self.scroll.ensureWidgetVisible(self.form.rows[key], 0, 40)
        elif key.startswith("summary.") and self.form.summary is not None:
            self.scroll.ensureWidgetVisible(self.form.summary, 0, 40)
        elif key == "patient_id":
            self.f_patient.setFocus()

    def take_previous(self) -> int:
        """„Preuzmi lezije”: observations of the last signed LI-RADS report of the same patient."""
        r = self.collect()
        if not LR.valid_patient_id(r.get("patient_id")):
            QMessageBox.information(self, "Preuzmi lezije", "Prvo upišite ID pacijenta.")
            return 0
        tra = LR.kind_of(r) == LR.KIND_TRA
        kinds = (LR.KIND_TRA, LR.KIND_CTMR) if tra else LR.KIND_CTMR
        try:
            prev = self.store.previous(r["patient_id"], r.get("id"), r.get("exam_date"), kind=kinds)
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return 0
        if prev is None:
            QMessageBox.information(self, "Preuzmi lezije", "Za ovog pacijenta nema ranijeg potpisanog LI-RADS "
                                    "izveštaja u BRPIS-u. Stariji pregledi porede se ručno"
                                    + (" (lečene lezije upišite ručno)." if tra else "."))
            return 0
        obs = LR.tra_observations_from(prev) if tra else LR.observations_from(prev, r.get("exam_date"))
        if not obs:
            QMessageBox.information(self, "Preuzmi lezije", f"Izveštaj od {LR.date_label(prev['exam_date'])} nema "
                                    + ("opservacija LR-4, LR-5 ili LR-M." if tra else "opservacija."))
            return 0
        if self.form.cards and QMessageBox.question(
                self, "Preuzmi lezije", "Zameniti sadašnje opservacije opservacijama iz izveštaja od "
                f"{LR.date_label(prev['exam_date'])}?") != QMessageBox.Yes:
            return 0
        self.form._loading = True
        try:
            for c in list(self.form.cards):
                self.form._drop(c)
            for o in obs:
                self.form.add_obs(o)
            self.form.no_obs.setChecked(False)
        finally:
            self.form._loading = False
        self._changed()
        self.statusBar().showMessage(f"Preuzeto {len(obs)} opservacija iz izveštaja od "
                                     f"{LR.date_label(prev['exam_date'])}.", 5000)
        return len(obs)

    def _confirm_discard(self) -> bool:
        if not self.dirty or self.report.get("status") == "final":
            return True
        b = QMessageBox.question(self, TITLE, "Izveštaj ima nesačuvane izmene. Sačuvati ih?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if b == QMessageBox.Save:
            return self.save()
        return b == QMessageBox.Discard

    def save(self, quiet: bool = False) -> bool:
        if not LR.may_edit(self.user) or self.report.get("status") == "final":
            return False
        try:
            stored = self.store.save(self.collect(), self.user)
        except LR.ConflictError as e:
            from . import lockguard
            if not (quiet and lockguard.quiet_mode(self)):    # no box to whoever is at a locked PC (LOCK1)
                self._conflict(str(e))
            return False
        except LR.LiradsError as e:
            if not quiet:
                QMessageBox.warning(self, "Sačuvaj", str(e))
            return False
        except storage.Errors:
            if not quiet:
                QMessageBox.information(self, "Sačuvaj", DB_AWAY)
            return False
        self.load(stored)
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
        if not LR.may_edit(self.user) or self.report.get("status") == "final":
            return
        r = self.collect()
        gaps = LR.missing(r)
        if gaps:
            self.tabs.setCurrentIndex(1)
            QMessageBox.warning(self, "Finalizuj", "Izveštaj nije potpun. Nedostaje:\n• "
                                + "\n• ".join(t for _k, t in gaps[:12]))
            return
        if self.user is not None and not confirm_password(self, self.db.users, self.user,
                                                          "Potpisivanje LI-RADS izveštaja"):
            return
        try:
            stored = self.store.finalize(r, self.user, self._names())
        except LR.ConflictError as e:
            self._conflict(str(e))
            return
        except LR.LiradsError as e:
            QMessageBox.warning(self, "Finalizuj", str(e))
            return
        except storage.Errors:
            QMessageBox.information(self, "Finalizuj", DB_AWAY)
            return
        self.load(stored)
        self.statusBar().showMessage("Izveštaj je potpisan.", 5000)

    def reopen(self):
        r = self.report
        if r.get("id") is None or not LR.may_reopen(self.user, r):
            return
        reason, ok = QInputDialog.getText(self, "Izmeni izveštaj", "Razlog izmene potpisanog izveštaja:")
        if not ok:
            return
        try:
            self.load(self.store.reopen(r["id"], self.user, reason))
        except LR.LiradsError as e:
            QMessageBox.warning(self, "Izmeni izveštaj", str(e))
        except storage.Errors:
            QMessageBox.information(self, "Izmeni izveštaj", DB_AWAY)

    # ---------------------------------------------------------------- print, PDF, copy
    def _html(self) -> str:
        r = self.collect() if self.report.get("status") != "final" else self.report
        return LR.report_html(r, self._names())

    def print_report(self):
        from PySide6.QtGui import QPageSize
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        from .lab_orders import _document
        printer = QPrinter(QPrinter.HighResolution)
        printer.setPageSize(QPageSize(QPageSize.A4))
        dlg = QPrintDialog(printer, self)
        dlg.setWindowTitle("Štampaj LI-RADS izveštaj")
        if dlg.exec() == QDialog.Accepted:
            _document(self._html()).print_(printer)

    def save_pdf(self):
        from .lab_orders import html_to_pdf
        r = self.collect()
        name = f"LI-RADS {r.get('patient_id') or 'izvestaj'} {r.get('exam_date')}.pdf"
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

    def closeEvent(self, e):
        from . import lockguard
        mode = lockguard.quiet_mode(self)          # its imaging window locks or restarts: no questions (LOCK1)
        if self.dirty and self.report.get("status") != "final":
            if mode:
                if not self.save(quiet=True):
                    if mode == lockguard.QUIET_LOCK:   # the draft could not be saved: it stays, so does the lock
                        e.ignore()
                        return
                    from . import update_ui        # U2: the forced update – kept on this PC, never dropped
                    update_ui.rescue(self)
                    self.dirty = False
            elif not self._confirm_discard():
                e.ignore()
                return
        self._list_timer.stop()
        e.accept()


class AfpDialog(QDialog):
    """„Referentni opseg AFP” (the Administrator): unit and limits; either limit may stay empty."""

    def __init__(self, setting: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Referentni opseg AFP")
        v = QVBoxLayout(self)
        v.addWidget(_hint("Opseg laboratorije čije se vrednosti upisuju. Promena važi za nove unose; sačuvani i "
                          "potpisani izveštaji zadržavaju opseg s kojim su sačuvani. Vrednost AFP ne menja LI-RADS "
                          "kategoriju."))
        form = QFormLayout()
        self.unit = QLineEdit(setting.get("unit") or "")
        self.low = QLineEdit(setting.get("low") or "")
        self.high = QLineEdit(setting.get("high") or "")
        form.addRow("Jedinica:", self.unit)
        form.addRow("Donja granica:", self.low)
        form.addRow("Gornja granica:", self.high)
        v.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText("Sačuvaj")
        bb.button(QDialogButtonBox.Cancel).setText("Otkaži")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def values(self) -> tuple[str, str, str]:
        return self.unit.text().strip(), self.low.text().strip(), self.high.text().strip()


def open_window(db, user, parent=None) -> LiradsWindow | None:
    """„LI-RADS…” of the imaging centre window: one window per parent (raised when already open)."""
    if not LR.may_edit(user):
        QMessageBox.information(parent, TITLE, "LI-RADS izveštaje piše radiolog specijalista (ili administrator).")
        return None
    w = getattr(parent, "_lirads_window", None) if parent is not None else None
    try:
        if w is not None and w.isVisible():
            w.raise_()
            w.activateWindow()
            return w
    except RuntimeError:                       # the Qt object is gone (closed with WA_DeleteOnClose)
        pass
    try:
        w = LiradsWindow(db, user, parent)
    except storage.Errors:
        QMessageBox.information(parent, TITLE, DB_AWAY)
        return None
    if parent is not None:
        parent._lirads_window = w
    w.show()
    return w
