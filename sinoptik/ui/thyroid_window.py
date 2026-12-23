"""The Nuklearna medicina window: ultrasound of the thyroid with EU-TIRADS and ACR TI-RADS (NM-2).

Bojan, 2 Dec 2026: "make EU-TIRADS and ACR-TIRADS forms like you did for BIRADS with graphical options and
descriptions and recommendations". The doctor's whole program (standalone=True; level „nuclear”, and a resident on a
PC whose workplace role is Nuklearna medicina); the administrator opens it from the reporting window. Same frame as
the BI-RADS window: on the left the examinations (searched by the patient ID), in the middle the report – patient ID,
date, doctor, the system printed – and its form, every field with its own comment and every scored option with its
pictogram and ACR points; on the right the thyroid and neck diagrams, the transverse view of the selected nodule, the
report text and what is still missing. Pure rules in thyroid.py (NM-1).

Decisions (Bojan's cards and the coordinator, 2 Dec 2026): a resident writes drafts, only a specialist or the
Administrator signs, and residents print nothing; the report prints EU-TIRADS (per report: EU, ACR or both), ACR
TI-RADS is calculated and shown beside it; when the two disagree on FNA the doctor ticks the final recommendation
(an ACR line on an EU-only report prints without its prefix); no malignancy-risk percentage and no MKB code; under
18 the paediatric note and the lines P1-P9 instead of adult size thresholds.
"""
from __future__ import annotations

from datetime import date, datetime

from PySide6.QtCore import QDate, QEvent, QObject, QRegularExpression, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QFont, QGuiApplication, QKeySequence, QRegularExpressionValidator
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDateEdit, QDialog, QFileDialog,
                               QFrame, QGridLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSplitter, QTabWidget, QToolBar,
                               QToolButton, QVBoxLayout, QWidget)

from .. import __version__, storage
from .. import order_links as L
from .. import thyroid as T
from .. import thyroid_cytology as C
from .. import thyroid_lab as TL
from .. import thyroid_orders as N
from ..auth import AUTO_LOCK_MINUTES, User, ui_visible
from . import appfilter
from . import mm_field, theme, tirads_icons
from .auth_dialogs import ChangePasswordDialog, LoginDialog, confirm_password
from .thyroid_lab import LabSection, open_ranges
from .thyroid_map import ThyroidMap, TransverseView, gland_point, node_point
from . import dbguard

TITLE = T.TITLE
CHOOSE = "— izaberite —"
LABEL_W, COMMENT_W = 210, 160
LIST_REFRESH_MS = 20_000
DB_AWAY = "Baza trenutno nije dostupna, pa izmena nije sačuvana. Pokušajte ponovo za nekoliko trenutaka."
STATUS = {"draft": "Nacrt", "final": "Potpisan"}
EU_BADGE, ACR_BADGE = "EU", "TR"


def _cols(options) -> int:
    longest = max((len(o.label) for o in options), default=10)
    return 1 if longest > 34 else 2 if longest > 18 else 3


def set_badge(lab: QLabel, prefix: str, cat: int | None) -> None:
    lab.setText(f"{prefix} {cat}" if cat else f"{prefix} –")
    group = T.group(cat)
    if lab.property("cat") != group:
        lab.setProperty("cat", group)
        lab.style().unpolish(lab)
        lab.style().polish(lab)


def _badge(prefix: str) -> QLabel:
    lab = QLabel(f"{prefix} –")
    lab.setObjectName("biradsBadge")
    lab.setProperty("cat", "none")
    return lab


# ------------------------------------------------------------------------------------------------ one field
class Choices(QWidget):
    """Radio buttons (a second click clears) or check boxes over thyroid.Opt; the value is the option id (a list of
    ids for a check field). With a pictogram field the option shows its drawing, and its ACR points when scored."""
    changed = Signal()

    def __init__(self, field: T.TField, parent=None):
        super().__init__(parent)
        self.field = field
        self.multi = field.kind == "check"
        g = QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(2)
        n = _cols(field.options)
        self.buttons: dict[str, QCheckBox | QRadioButton] = {}
        group = QButtonGroup(self)
        group.setExclusive(False)
        scored = field in T.SCORED
        for i, o in enumerate(field.options):
            text = o.label + (f"   +{o.acr}" if scored and o.acr is not None else "")
            b = QCheckBox(text) if self.multi else QRadioButton(text)
            ic = tirads_icons.icon(field.key, o.id)
            if ic is not None:
                b.setIcon(ic)
                b.setIconSize(tirads_icons.pixmap(field.key, o.id).size())
            if scored:
                b.setToolTip(f"ACR TI-RADS: {o.acr} {T.bodova(o.acr)}")
            group.addButton(b)
            self.buttons[o.id] = b
            g.addWidget(b, i // n, i % n)
            if o.legacy:
                b.hide()                         # an old value only: shown when a report has it (set_value)
            b.toggled.connect(lambda on, oid=o.id: self._toggled(oid, on))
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
        if self.multi:
            want = set(T.as_list(v))             # v0.124.0: a single id saved before (lobe, third) ticks its one box
        else:
            want = {v} if v else set()
        legacy = {o.id for o in self.field.options if o.legacy}
        for k, b in self.buttons.items():
            b.blockSignals(True)
            b.setChecked(k in want)
            b.blockSignals(False)
            if k in legacy:
                b.setVisible(k in want)


class FieldRow(QFrame):
    """Label (with the short definition) | value | comment; marked when missing (theme: QFrame#item[missing])."""
    changed = Signal()

    def __init__(self, field: T.TField, parent=None):
        super().__init__(parent)
        self.field = field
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
            h = QLabel(field.hint)
            h.setObjectName("hint")
            h.setWordWrap(True)
            h.setFixedWidth(LABEL_W)
            lv.addWidget(h)
        lv.addStretch(1)
        lay.addLayout(lv)
        self.edits: list = []
        self.widget = self._make()
        lay.addWidget(self.widget, 1)
        self.extra = QLabel()                    # e.g. „Prema merama: viši nego širi (AP/T = 1,2)”
        self.extra.setObjectName("hint")
        self.extra.setWordWrap(True)
        self.extra.hide()
        self.comment = QLineEdit(placeholderText="komentar…")
        self.comment.setFixedWidth(COMMENT_W)
        self.comment.setToolTip(f"Komentar uz „{field.label}” (ide u izveštaj u zagradi)")
        self.comment.textEdited.connect(lambda _t: self.changed.emit())
        lay.addWidget(self.comment, 0, Qt.AlignTop)

    def _make(self) -> QWidget:
        f = self.field
        if f.kind in ("radio", "check"):
            box = QWidget()
            v = QVBoxLayout(box)
            v.setContentsMargins(0, 0, 0, 0)
            w = Choices(f)
            w.changed.connect(self.changed)
            self.choices = w
            v.addWidget(w)
            return box
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        if f.kind == "combo":
            c = QComboBox()
            c.addItem(CHOOSE, "")
            for o in f.options:
                c.addItem(o.label, o.id)
            c.setMinimumWidth(300)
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
                e.setFixedWidth(64)
                e.textEdited.connect(lambda _t: self.changed.emit())
                self.edits.append(e)
                lay.addWidget(e)
                if f.kind == "mm3" and i < 2:
                    lay.addWidget(QLabel("×"))
            lay.addWidget(QLabel("mm"))
            lay.addStretch(1)
        elif f.kind == "num":
            e = QLineEdit(placeholderText="god.")
            e.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,3}")))
            e.setFixedWidth(64)
            e.textEdited.connect(lambda _t: self.changed.emit())
            self.edits = [e]
            lay.addWidget(e)
            lay.addStretch(1)
        return w

    def add_extra(self):
        self.widget.layout().addWidget(self.extra)

    def value(self):
        k = self.field.kind
        if k in ("radio", "check"):
            return self.choices.value()
        if k == "combo":
            return self.edits[0].currentData() or ""
        if k == "mm3":
            vals = [e.text().strip().replace(",", ".") for e in self.edits]
            return vals if any(vals) else []
        return self.edits[0].text().strip().replace(",", ".") if k == "mm" else self.edits[0].text().strip()

    def set_value(self, v):
        k = self.field.kind
        for e in self.edits:
            e.blockSignals(True)
        try:
            if k in ("radio", "check"):
                self.choices.set_value(v)
            elif k == "combo":
                c = self.edits[0]
                c.setCurrentIndex(max(0, c.findData(v or "")))
            elif k == "mm3":
                vals = list(v or []) + ["", "", ""]
                for e, x in zip(self.edits, vals):
                    e.setText(str(x))
            else:
                self.edits[0].setText("" if v is None else str(v))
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


MULTI_HINT = ("Koje čvorove opisati (EU-TIRADS): visokog rizika bez obzira na veličinu, srednjeg rizika > 5 mm, niskog "
              "rizika > 10 mm; kod više čvorova najmanje 3 najvažnija. ETA 2023: kod više od 3 čvora u režnju najveći i "
              "oni sa suspektnim obeležjima.")


PUNCTURED = "ACR TI-RADS: čvor je punktiran – dalji postupak prema citološkom nalazu."


def _set_extra(row, text: str) -> None:
    """The hint line under a row (FieldRow.add_extra): shown with text, hidden without."""
    row.extra.setText(text)
    row.extra.setVisible(bool(text))


def _sub(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("subHeader")
    return lab


def _collect_rows(rows: dict) -> tuple[dict, dict]:
    vals, coms = {}, {}
    for k, row in rows.items():
        val = row.value()
        if val not in ("", [], None):
            vals[k] = val
        if row.comment.text().strip():
            coms[k] = row.comment.text().strip()
    return vals, coms


class _ClickLabel(QLabel):
    def __init__(self, text, box: QCheckBox):
        super().__init__(text)
        self.box = box

    def mousePressEvent(self, e):
        if self.box.isEnabled() and e.button() == Qt.LeftButton:
            self.box.toggle()
        super().mousePressEvent(e)


def rec_line(text: str) -> tuple[QWidget, QCheckBox]:
    """A recommendation sentence to tick: a check box with a wrapping label (a long line must not widen the form;
    a QCheckBox never wraps). A click on the text ticks too."""
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(6)
    b = QCheckBox()
    b.setAccessibleName(text)
    b.setToolTip(text)
    lab = _ClickLabel(text, b)
    lab.setWordWrap(True)
    lab.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    lay.addWidget(b, 0, Qt.AlignTop)
    lay.addWidget(lab, 1)
    b.label = lab
    return w, b


# ------------------------------------------------------------------------------------------------ one nodule
class NoduleCard(QGroupBox):
    """One nodule: place and size, the five scored features (one set of ticks for both systems), what is not scored,
    the live ACR sum and EU category, the doctor's categories (changed only with a reason) and the recommendation
    lines to tick (the printed system's lines pre-ticked; under 18 the paediatric lines)."""
    changed = Signal()
    remove = Signal(object)
    show_on_map = Signal(object)
    fna = Signal(object)                 # NM-3: „Uputnica za punkciju (FNA)…”

    def __init__(self, nodule: dict, parent=None):
        super().__init__(parent)
        self.nodule = nodule
        self.report: dict = {}
        self.rows: dict[str, FieldRow] = {}
        self.rec_boxes: list[QCheckBox] = []
        self._filling = False
        v = QVBoxLayout(self)
        head = QHBoxLayout()
        self.toggle = QToolButton(text="▾")
        self.toggle.setAutoRaise(True)
        self.toggle.setToolTip("Sklopi / otvori čvor")
        self.toggle.clicked.connect(lambda: self.set_open(not self.body.isVisible()))
        head.addWidget(self.toggle)
        self.eu_badge, self.acr_badge = _badge(EU_BADGE), _badge(ACR_BADGE)
        head.addWidget(self.eu_badge)
        head.addWidget(self.acr_badge)
        self.summary = QLabel()
        self.summary.setObjectName("hint")
        head.addWidget(self.summary, 1)
        for text, sig, tip in (("Prikaži na šemi", self.show_on_map, "Označi ovaj čvor na šemi štitaste žlezde"),
                               ("Ukloni", self.remove, "Ukloni ovaj čvor iz nalaza")):
            b = QPushButton(text)
            b.setObjectName("labSmall")
            b.setToolTip(tip)
            b.clicked.connect(lambda _c=False, s=sig: s.emit(self))
            head.addWidget(b)
            if sig is self.show_on_map:
                self.map_btn = b
        self.fna_btn = QPushButton("Uputnica za punkciju (FNA)…")
        self.fna_btn.setObjectName("labSmall")
        self.fna_btn.setToolTip("Uputnica za citološku analizu ovog čvora (Betezda); nalaz se prvo čuva")
        self.fna_btn.clicked.connect(lambda: self.fna.emit(self))
        self.fna_btn.hide()
        head.insertWidget(head.count() - 1, self.fna_btn)
        v.addLayout(head)
        self.orders_line = QLabel()          # NM-3: the orders of this nodule and the pathology stage
        self.orders_line.setObjectName("hint")
        self.orders_line.setWordWrap(True)
        self.orders_line.hide()
        v.addWidget(self.orders_line)
        self.bt_box = QWidget()              # NM-4: the Betezda category of each signed cytology of this nodule
        self.bt_row = QHBoxLayout(self.bt_box)
        self.bt_row.setContentsMargins(0, 0, 0, 0)
        self.bt_row.addStretch(1)
        self.bt_box.hide()
        v.addWidget(self.bt_box)
        self._results: list[dict] = []
        self.bt_note = QLabel()                  # P4: what the sources advise after this Betezda result (not printed)
        self.bt_note.setObjectName("hint")
        self.bt_note.setWordWrap(True)
        self.bt_note.hide()
        v.addWidget(self.bt_note)
        self.body = QWidget()
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(2)
        vals, coms = nodule.setdefault("values", {}), nodule.setdefault("comments", {})
        for title, fields in (("Lokalizacija i veličina", T.NODULE_PLACE), ("Bodovana obeležja", T.SCORED),
                              ("Ostalo", T.NODULE_OTHER)):
            bl.addWidget(_sub(title))
            for f in fields:
                row = FieldRow(f)
                row.set_value(vals.get(f.key))
                row.set_comment(coms.get(f.key))
                row.changed.connect(self._row_changed)
                self.rows[f.key] = row
                bl.addWidget(row)
        self.rows["shape"].add_extra()
        self.rows["size_mm"].add_extra()         # v0.124.0: the volume in ml and mm³
        self.rows["prev_size_mm"].add_extra()    # the previous volume and the change in percent
        bl.addWidget(_sub("Kategorija"))
        self.acr_line = QLabel()
        self.acr_line.setWordWrap(True)
        self.eu_line = QLabel()
        self.eu_line.setWordWrap(True)
        bl.addWidget(self.eu_line)
        self.eu4_line = QLabel()                 # P7: EU-TIRADS 4 risk modifiers (on screen only, category unchanged)
        self.eu4_line.setObjectName("hint")
        self.eu4_line.setWordWrap(True)
        self.eu4_line.hide()
        bl.addWidget(self.eu4_line)
        bl.addWidget(self.acr_line)
        self.ata_line = QLabel()                 # v0.125.0 (RD2): the ATA 2015 pattern, on screen only, no score
        self.ata_line.setObjectName("hint")
        self.ata_line.setWordWrap(True)
        self.ata_line.hide()
        bl.addWidget(self.ata_line)
        g = QGridLayout()
        g.addWidget(QLabel("EU-TIRADS (lekar):"), 0, 0)
        self.eu_pick = QComboBox()
        self.eu_pick.addItem("kao izračunato", None)
        for k in (2, 3, 4, 5):
            self.eu_pick.addItem(T.eu_text(k), k)
        self.eu_pick.currentIndexChanged.connect(self._pick_changed)
        g.addWidget(self.eu_pick, 0, 1)
        self.eu_reason = QLineEdit(placeholderText="razlog promene izračunate kategorije")
        self.eu_reason.textEdited.connect(lambda _t: self._pick_changed())
        g.addWidget(self.eu_reason, 0, 2)
        g.addWidget(QLabel("ACR TI-RADS (lekar):"), 1, 0)
        self.acr_pick = QComboBox()
        self.acr_pick.addItem("kao izračunato", None)
        for k in (1, 2, 3, 4, 5):
            self.acr_pick.addItem(T.acr_text(k), k)
        self.acr_pick.currentIndexChanged.connect(self._pick_changed)
        g.addWidget(self.acr_pick, 1, 1)
        self.acr_reason = QLineEdit(placeholderText="razlog promene izračunatog nivoa")
        self.acr_reason.textEdited.connect(lambda _t: self._pick_changed())
        g.addWidget(self.acr_reason, 1, 2)
        g.setColumnStretch(2, 1)
        bl.addLayout(g)
        bl.addWidget(_sub("Preporuka (štiklirane rečenice idu u nalaz)"))
        self.differs = QLabel()
        self.differs.setObjectName("banner")
        self.differs.setWordWrap(True)
        self.differs.hide()
        bl.addWidget(self.differs)
        self.rec_box = QVBoxLayout()
        self.rec_box.setSpacing(1)
        bl.addLayout(self.rec_box)
        orow = QHBoxLayout()
        orow.addWidget(QLabel("Druga preporuka:"))
        self.rec_other = QLineEdit()
        self.rec_other.textEdited.connect(lambda _t: self._rec_changed())
        orow.addWidget(self.rec_other, 1)
        bl.addLayout(orow)
        v.addWidget(self.body)
        self._load_picks()

    # ---------------------------------------------------------------- state
    def _load_picks(self):
        f = self.nodule
        for combo, key in ((self.eu_pick, "final_eu"), (self.acr_pick, "final_acr")):
            combo.blockSignals(True)
            combo.setCurrentIndex(max(0, combo.findData(f.get(key))))
            combo.blockSignals(False)
        self.eu_reason.setText(f.get("eu_reason") or "")
        self.acr_reason.setText(f.get("acr_reason") or "")

    def _row_changed(self):
        self.collect()
        self.changed.emit()

    def _pick_changed(self, *_a):
        self.nodule["final_eu"] = self.eu_pick.currentData()
        self.nodule["final_acr"] = self.acr_pick.currentData()
        self.nodule["eu_reason"] = self.eu_reason.text().strip()
        self.nodule["acr_reason"] = self.acr_reason.text().strip()
        self.changed.emit()

    def _rec_changed(self):
        if self._filling:
            return
        self.nodule["rec_auto"] = False
        self.nodule["rec"] = [b.property("line") for b in self.rec_boxes if b.isChecked()] + (
            [self.rec_other.text().strip()] if self.rec_other.text().strip() else [])
        self.changed.emit()

    def collect(self) -> dict:
        hidden = {k: x for k, x in (self.nodule.get("values") or {}).items() if k.startswith("_")}
        self.nodule["values"], self.nodule["comments"] = _collect_rows(self.rows)
        self.nodule["values"].update(hidden)     # e.g. "_rules" of a report signed before v0.123.0
        return self.nodule

    # ---------------------------------------------------------------- the live part
    def refresh(self, report: dict, ev: dict, child: bool):
        """Badges, the ACR sum and EU line, the taller-than-wide / taller-than-long suggestion, the recommendations."""
        self.report = report
        f, v = self.nodule, self.nodule.get("values") or {}
        self.setTitle(f"Čvor {f.get('n')}")
        set_badge(self.eu_badge, EU_BADGE, ev.get("eu"))
        set_badge(self.acr_badge, ACR_BADGE, ev.get("acr"))
        self.summary.setText(", ".join(x for x in (T.place_text(v), T.size_text(v.get("size_mm"))) if x))
        tag = f" – {T.CHILD_TAG}" if child else ""
        self.eu_line.setText(T.eu_line(v) + tag + ("" if T.uses(report, "eu") else "  (ne štampa se)"))
        self.acr_line.setText(T.acr_sum_text(v) + tag + ("" if T.uses(report, "acr") else "  (prikaz, ne štampa se)"))
        ata = T.ata_line(v, child)
        self.ata_line.setText(ata)
        self.ata_line.setVisible(bool(ata))
        note = T.eu4_note(v) if ev.get("eu") == 4 else ""
        self.eu4_line.setText(note)
        self.eu4_line.setVisible(bool(note))
        _set_extra(self.rows["size_mm"], f"Zapremina: {T.volume_text(v.get('size_mm'))}"
                   if T.volume_text(v.get("size_mm")) else "")
        pvol = T.volume_text(v.get("prev_size_mm"))
        chg = T.change_text(T.volume_change(v.get("prev_size_mm"), v.get("size_mm")))
        _set_extra(self.rows["prev_size_mm"], f"Prethodna zapremina: {pvol}" + (f"; {chg}" if chg else "")
                   if pvol else "")
        sug = T.shape_suggestion(v)              # AP/T for both systems, AP/L for EU-TIRADS only
        if sug:
            self.rows["shape"].extra.setText(sug)
            self.rows["shape"].extra.show()
        else:
            self.rows["shape"].extra.hide()
        if ev.get("fna_differs"):
            self.differs.setText("Sistemi se razlikuju oko punkcije. Na ekranu su obe preporuke; štiklirajte konačnu "
                                 "preporuku – štampa se samo ona.")
            self.differs.show()
        else:
            self.differs.hide()
        self._fill_recs(report, ev, child)

    def _offered(self, ev: dict, child: bool) -> list[tuple[str, str]]:
        """(line as stored, line as shown) of every recommendation the doctor may tick. v0.125.0 (RD5): once the
        nodule has a signed Betezda result, the ACR TI-RADS size lines of a report that does not print ACR give way to
        PUNCTURED (ACR TI-RADS FAQ: management "at least partially guided by the biopsy results"); a report that prints
        ACR keeps its lines, so nothing printed changes."""
        if child:
            return [(T.PAED_LINES[k], f"{k}. {T.PAED_LINES[k]}") for k in T.PAED_LINES]
        out = []
        acr_away = bool(self._results) and not T.uses(getattr(self, "report", None) or {}, "acr")
        for name, recs in (("EU-TIRADS", ev.get("rec_eu") or []), ("ACR TI-RADS", ev.get("rec_acr") or [])):
            if name == "ACR TI-RADS" and acr_away:
                continue                         # PUNCTURED is shown under the Betezda badges
            for kind, text in recs:
                if kind != T.NOTE or "mikrokarcinom" in text:
                    out.append((f"{name}: {text}", f"{name}: {text}"))
                else:
                    out.append((None, f"{name}: {text}"))              # a note: shown, not ticked
        return out

    def _fill_recs(self, report: dict, ev: dict, child: bool):
        self._last = (report, ev, child)
        f = self.nodule
        offered = self._offered(ev, child)
        if f.get("rec_auto", True) and not child:
            f["rec"] = T.default_rec(report, f.get("n"))
        chosen = list(f.get("rec") or [])
        lines = [x for x, _s in offered if x]
        key = (tuple(s for _x, s in offered), tuple(chosen))
        if getattr(self, "_rec_key", None) == key:
            return
        self._rec_key = key
        self._filling = True
        try:
            while self.rec_box.count():
                old = self.rec_box.takeAt(0).widget()
                if old is not None:
                    old.hide()                         # not drawn at its old place until Qt deletes it
                    old.setParent(None)
                    old.deleteLater()
            self.rec_boxes = []
            for line, shown in offered:
                if line is None:
                    lab = QLabel(shown)
                    lab.setObjectName("hint")
                    lab.setWordWrap(True)
                    lab.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                    self.rec_box.addWidget(lab)
                    continue
                row, b = rec_line(shown)
                b.setProperty("line", line)
                b.setChecked(line in chosen)
                b.toggled.connect(lambda _on: self._rec_changed())
                self.rec_boxes.append(b)
                self.rec_box.addWidget(row)
            other = [x for x in chosen if x not in lines]
            self.rec_other.setText(other[0] if other else "")
        finally:
            self._filling = False

    def set_orders(self, lines: list[str]):
        self.orders_line.setText("\n".join(lines))
        self.orders_line.setVisible(bool(lines))

    def set_results(self, results: list[dict]):
        """NM-4: one badge per signed cytology („Betezda IV – Folikularna neoplazma”), coloured by its group."""
        while self.bt_row.count() > 1:
            w = self.bt_row.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        for res in results:
            lab = QLabel(C.bethesda_text(res))
            lab.setObjectName("bethesdaBadge")
            lab.setProperty("cat", C.bethesda_group(res))
            lab.setToolTip("Potpisan citološki nalaz (Betezda 2023) slučaja povezanog sa uputnicom ovog čvora")
            self.bt_row.insertWidget(self.bt_row.count() - 1, lab)
        self.bt_box.setVisible(bool(results))
        report = getattr(self, "report", None) or {}
        notes = C.management_notes(report, self.nodule, results)
        if results:                              # v0.125.0 (RD5): ACR TI-RADS does not manage biopsied nodules
            notes.append(PUNCTURED)
        self.bt_note.setText("\n".join(notes))
        self.bt_note.setVisible(bool(notes))
        if bool(results) != bool(self._results):
            self._rec_key = None                 # the ACR lines give way (or come back) at the next refresh
        self._results = list(results)
        if getattr(self, "_last", None) is not None:
            self._fill_recs(*self._last)

    def set_open(self, on: bool):
        self.body.setVisible(on)
        self.toggle.setText("▾" if on else "▸")

    def set_values(self, **values):
        for k, val in values.items():
            if k in self.rows:
                self.rows[k].set_value(val)
        self.collect()
        self.changed.emit()

    def set_missing(self, keys: set[str]):
        for k, row in self.rows.items():
            row.set_missing(k in keys)
        for w, k in ((self.eu_pick, "final_eu"), (self.acr_pick, "final_acr"), (self.eu_reason, "eu_reason"),
                     (self.acr_reason, "acr_reason")):
            theme.set_tone(w, "alarm" if k in keys else None)


class NodeCard(QGroupBox):
    """One cervical lymph node: level, side, size, its appearance and the assessment (calculated, the doctor may
    choose another)."""
    changed = Signal()
    remove = Signal(object)
    show_on_map = Signal(object)

    def __init__(self, node: dict, parent=None):
        super().__init__(parent)
        self.node = node
        self.rows: dict[str, FieldRow] = {}
        v = QVBoxLayout(self)
        head = QHBoxLayout()
        self.badge = QLabel()
        self.badge.setObjectName("biradsBadge")
        head.addWidget(self.badge)
        self.summary = QLabel()
        self.summary.setObjectName("hint")
        head.addWidget(self.summary, 1)
        for text, sig in (("Prikaži na šemi", self.show_on_map), ("Ukloni", self.remove)):
            b = QPushButton(text)
            b.setObjectName("labSmall")
            b.clicked.connect(lambda _c=False, s=sig: s.emit(self))
            head.addWidget(b)
        v.addLayout(head)
        vals, coms = node.setdefault("values", {}), node.setdefault("comments", {})
        for f in T.NODE_FIELDS:
            row = FieldRow(f)
            row.set_value(vals.get(f.key))
            row.set_comment(coms.get(f.key))
            row.changed.connect(self._row_changed)
            self.rows[f.key] = row
            v.addWidget(row)
        self.calc = QLabel()
        self.calc.setObjectName("hint")
        self.calc.setWordWrap(True)
        v.addWidget(self.calc)

    def _row_changed(self):
        self.collect()
        self.changed.emit()

    def collect(self) -> dict:
        hidden = {k: x for k, x in (self.node.get("values") or {}).items() if k.startswith("_")}
        self.node["values"], self.node["comments"] = _collect_rows(self.rows)
        self.node["values"].update(hidden)
        return self.node

    def refresh(self):
        v = self.node.get("values") or {}
        self.setTitle(f"Limfni čvor {self.node.get('n')}")
        cls = T.node_final(self.node)
        self.badge.setText(T.NODE_CLASSES.get(cls, "procena –"))
        grp = {"normal": "benign", "indeterminate": "probably", "suspicious": "malignant"}.get(cls, "none")
        if self.badge.property("cat") != grp:
            self.badge.setProperty("cat", grp)
            self.badge.style().unpolish(self.badge)
            self.badge.style().polish(self.badge)
        calc, why = T.node_class(v)
        self.calc.setText(f"Izračunato (ETA 2013): {T.NODE_CLASSES.get(calc, '—')} – {', '.join(why)}")
        lvl = next((o.label for o in T.LEVELS if o.id == v.get("level")), "")
        self.summary.setText(", ".join(x for x in (lvl, T.size_text(v.get("size_mm"))) if x))

    def set_missing(self, keys: set[str]):
        for k, row in self.rows.items():
            row.set_missing(k in keys)


# ------------------------------------------------------------------------------------------------ the form
class ReportForm(QWidget):
    changed = Signal()
    selected = Signal(int)
    node_selected = Signal(int)
    previous = Signal()
    fna = Signal(int)                    # NM-3: an FNA order for nodule n

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: dict[str, FieldRow] = {}
        self.cards: list[NoduleCard] = []
        self.node_cards: list[NodeCard] = []
        self._fna_allowed = False
        self.lab_ranges = TL.defaults           # the window gives the Administrator's list (thyroid_lab.ranges)
        v = QVBoxLayout(self)
        v.setSpacing(10)
        self.paed = QLabel(T.PAED_NOTE)
        self.paed.setObjectName("banner")
        self.paed.setWordWrap(True)
        self.paed.hide()
        v.addWidget(self.paed)
        for i, (key, title, fields) in enumerate(T.SECTIONS[:4]):
            v.addWidget(self._group(title, fields))
            if i == 0:                           # v0.124.0: hormones and antibodies, after the indication
                self.lab = LabSection()
                self.lab.changed.connect(self.changed)
                v.addWidget(self.lab)
        nb = QGroupBox("5. Čvorovi")
        nl = QVBoxLayout(nb)
        multi = QLabel(MULTI_HINT)               # P12: which nodules to describe (EU17, ETA23 Table 2)
        multi.setObjectName("hint")
        multi.setWordWrap(True)
        nl.addWidget(multi)
        self.cards_box = QVBoxLayout()
        nl.addLayout(self.cards_box)
        row = QHBoxLayout()
        self.add_btn = QPushButton("+ Dodaj čvor")
        self.add_btn.clicked.connect(lambda: self.add_nodule())
        self.prev_btn = QPushButton("Preuzmi čvorove iz prethodnog pregleda")
        self.prev_btn.setToolTip("Isti brojevi i mesta; prethodna veličina za procenu rasta. Obeležja se opisuju iznova.")
        self.prev_btn.clicked.connect(self.previous)
        self.no_nodules = QCheckBox("Bez čvorova")
        self.no_nodules.toggled.connect(self._no_nodules)
        for w in (self.add_btn, self.prev_btn, self.no_nodules):
            row.addWidget(w)
        row.addStretch(1)
        nl.addLayout(row)
        self.nodules_group = nb
        v.addWidget(nb)
        lb = QGroupBox("6. Limfni čvorovi vrata")
        ll = QVBoxLayout(lb)
        self.nodes_box = QVBoxLayout()
        ll.addLayout(self.nodes_box)
        # a suspicious lymph node: ONE recommendation of the report, naming the most suspicious nodule (coordinator,
        # 3 Dec 2026), pre-ticked once; the doctor may untick it
        self.node_rec_title = _sub("Preporuka (limfni čvorovi)")
        self.node_rec_title.hide()
        ll.addWidget(self.node_rec_title)
        self.node_rec_box = QVBoxLayout()
        self.node_rec_box.setSpacing(1)
        ll.addLayout(self.node_rec_box)
        self.node_rec_boxes: list[QCheckBox] = []
        self.node_rec_auto, self.node_rec, self._node_rec_key = True, [], None
        self.add_node_btn = QPushButton("+ Dodaj limfni čvor")
        self.add_node_btn.clicked.connect(lambda: self.add_node())
        self.nodes_clear = QCheckBox(T.NODES_CLEAR)          # P5: the neck examined, nothing suspicious (EU17 R6)
        self.nodes_clear.setToolTip("Štampa se: „" + T.NODES_CLEAR_TEXT + "” Uz čvor EU-TIRADS 4 ili 5 pregled "
                                    "limfnih čvorova je obavezan (EU-TIRADS 2017).")
        self.nodes_clear.toggled.connect(self._nodes_clear)
        lr = QHBoxLayout()
        lr.addWidget(self.add_node_btn)
        lr.addWidget(self.nodes_clear)
        lr.addStretch(1)
        ll.addLayout(lr)
        self.nodes_group = lb
        v.addWidget(lb)
        for key, title, fields in T.SECTIONS[4:]:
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
            if f.key in ("lobe_r_mm", "lobe_l_mm"):
                row.add_extra()
        return g

    def _node_rec_changed(self):
        self.node_rec_auto = False
        self.node_rec = [b.property("line") for b in self.node_rec_boxes if b.isChecked()]
        self.changed.emit()

    def _fill_node_rec(self, report: dict):
        chosen = T.node_rec_chosen(report)
        offered = T.node_recs(report) + [x for x in chosen if x not in T.node_recs(report)]
        key = (tuple(offered), tuple(chosen))
        if key == self._node_rec_key:
            return
        self._node_rec_key = key
        for b in self.node_rec_boxes:
            row = b.parentWidget()
            row.hide()
            row.setParent(None)
            row.deleteLater()
        self.node_rec_boxes = []
        for line in offered:
            row, b = rec_line(line)
            b.setProperty("line", line)
            b.setChecked(line in chosen)
            b.toggled.connect(lambda _on: self._node_rec_changed())
            self.node_rec_boxes.append(b)
            self.node_rec_box.addWidget(row)
        self.node_rec_title.setVisible(bool(offered))

    def _no_nodules(self, on: bool):
        if on and self.cards:
            self.no_nodules.blockSignals(True)
            self.no_nodules.setChecked(False)
            self.no_nodules.blockSignals(False)
            QMessageBox.information(self, "Čvorovi", "Nalaz ima čvorove: prvo ih uklonite.")
            return
        self.changed.emit()

    def _nodes_clear(self, on: bool):
        if on and self.node_cards:
            self.nodes_clear.blockSignals(True)
            self.nodes_clear.setChecked(False)
            self.nodes_clear.blockSignals(False)
            QMessageBox.information(self, "Limfni čvorovi", "Nalaz ima limfne čvorove: prvo ih uklonite.")
            return
        self.changed.emit()

    # ---------------------------------------------------------------- nodules and nodes
    def _card(self, nodule: dict) -> NoduleCard:
        card = NoduleCard(nodule)
        card.changed.connect(self.changed)
        card.remove.connect(self.remove_nodule)
        card.show_on_map.connect(lambda c: self.selected.emit(c.nodule["n"]))
        card.fna.connect(lambda c: self.fna.emit(c.nodule["n"]))
        card.fna_btn.setVisible(self._fna_allowed)
        self.cards.append(card)
        self.cards_box.addWidget(card)
        return card

    def add_nodule(self, values: dict | None = None) -> NoduleCard:
        if self.no_nodules.isChecked():
            self.no_nodules.setChecked(False)
        f = T.new_nodule(len(self.cards) + 1)
        f["values"] = dict(values or {})
        for c in self.cards:
            c.set_open(False)
        card = self._card(f)
        self.changed.emit()
        self.selected.emit(f["n"])
        return card

    def remove_nodule(self, card: NoduleCard):
        if QMessageBox.question(self, "Ukloni čvor", f"Ukloniti čvor {card.nodule['n']} iz nalaza?") != QMessageBox.Yes:
            return
        self.cards.remove(card)
        card.setParent(None)
        card.deleteLater()
        T.renumber([c.nodule for c in self.cards])
        self.changed.emit()

    def _node_card(self, node: dict) -> NodeCard:
        card = NodeCard(node)
        card.changed.connect(self.changed)
        card.remove.connect(self.remove_node)
        card.show_on_map.connect(lambda c: self.node_selected.emit(c.node["n"]))
        self.node_cards.append(card)
        self.nodes_box.addWidget(card)
        return card

    def add_node(self, values: dict | None = None) -> NodeCard:
        if self.nodes_clear.isChecked():
            self.nodes_clear.setChecked(False)
        x = T.new_node(len(self.node_cards) + 1)
        x["values"] = dict(values or {})
        card = self._node_card(x)
        self.changed.emit()
        self.node_selected.emit(x["n"])
        return card

    def remove_node(self, card: NodeCard):
        if QMessageBox.question(self, "Ukloni limfni čvor", f"Ukloniti limfni čvor {card.node['n']}?") \
                != QMessageBox.Yes:
            return
        self.node_cards.remove(card)
        card.setParent(None)
        card.deleteLater()
        T.renumber([c.node for c in self.node_cards])
        self.changed.emit()

    def set_fna_allowed(self, on: bool):
        self._fna_allowed = on
        for c in self.cards:
            c.fna_btn.setVisible(on)

    def set_orders(self, lines: dict, results: dict | None = None):
        """{nodule n: [lines]} under each nodule card; NM-4: {nodule n: [Betezda results]} as badges."""
        for c in self.cards:
            c.set_orders(lines.get(c.nodule.get("n")) or [])
            c.set_results((results or {}).get(c.nodule.get("n")) or [])

    def card(self, n: int | None) -> NoduleCard | None:
        return next((c for c in self.cards if c.nodule.get("n") == n), None)

    def node_card(self, n: int | None) -> NodeCard | None:
        return next((c for c in self.node_cards if c.node.get("n") == n), None)

    def set_nodules(self, nodules: list[dict]):
        for card in self.cards:
            card.setParent(None)
            card.deleteLater()
        self.cards = []
        for f in T.renumber([dict(x) for x in nodules]):
            self._card(f).set_open(len(nodules) <= 2)

    # ---------------------------------------------------------------- load / collect
    def load(self, report: dict):
        a, c = report.get("answers") or {}, report.get("comments") or {}
        for k, row in self.rows.items():
            row.set_value(a.get(k))
            row.set_comment(c.get(k))
        self.set_nodules(report.get("nodules") or [])
        for card in self.node_cards:
            card.setParent(None)
            card.deleteLater()
        self.node_cards = []
        for x in T.renumber([dict(x) for x in report.get("nodes") or []]):
            self._node_card(x)
        self.no_nodules.blockSignals(True)
        self.no_nodules.setChecked(bool(report.get("no_nodules")) and not self.cards)
        self.no_nodules.blockSignals(False)
        self.nodes_clear.blockSignals(True)
        self.nodes_clear.setChecked(bool(report.get("nodes_clear")) and not self.node_cards)
        self.nodes_clear.blockSignals(False)
        self.node_rec_auto = report.get("node_rec_auto", True) is not False
        self.node_rec = list(report.get("node_rec") or [])
        self._node_rec_key = None
        self.lab.set_rows(TL.form_rows(report.get("lab"), self.lab_ranges()))

    def collect(self, report: dict) -> dict:
        report["answers"], report["comments"] = _collect_rows(self.rows)
        report["nodules"] = [c.collect() for c in self.cards]
        report["nodes"] = [c.collect() for c in self.node_cards]
        report["no_nodules"] = self.no_nodules.isChecked() and not self.cards
        report["nodes_clear"] = self.nodes_clear.isChecked() and not self.node_cards
        report["lab"] = self.lab.rows()
        report["node_rec_auto"] = self.node_rec_auto
        report["node_rec"] = list(self.node_rec) if not self.node_rec_auto else T.node_recs(report)
        return report

    def refresh(self, report: dict):
        ev = T.evaluate(report)
        child = ev.get("child")
        self.paed.setVisible(bool(child))
        self.lab.set_hints(T.lab_hints(report))         # v0.125.0: TSH and calcitonin hints, on screen only
        a = report.get("answers") or {}
        # v0.127.0 (coordinator 9 Dec 2026): the trimester only with „Trudnoća” ticked
        self.rows["trimester"].setVisible(T.pregnant(report))
        for key in ("lobe_r_mm", "lobe_l_mm"):           # v0.124.0: lobe volume in ml and mm³
            vol = T.volume_text(a.get(key))
            _set_extra(self.rows[key], f"Zapremina: {vol}" if vol else "")
        for c in self.cards:
            c.refresh(report, ev.get(c.nodule.get("n")) or {}, bool(child))
        for c in self.node_cards:
            c.refresh()
        self._fill_node_rec(report)

    def set_read_only(self, ro: bool):
        for w in self.findChildren(QWidget):
            if isinstance(w, (QLineEdit, QComboBox, QCheckBox, QRadioButton, QPushButton)):
                w.setEnabled(not ro)
        for c in self.cards:
            c.toggle.setEnabled(True)
            c.map_btn.setEnabled(True)
            c.fna_btn.setEnabled(True)          # NM-3: a signed report is ordered from too

    def mark_missing(self, keys: set[str]):
        for k, row in self.rows.items():
            row.set_missing(k in keys)
        for c in self.cards:
            n = c.nodule.get("n")
            c.set_missing({k.split(".", 1)[1] for k in keys if k.startswith(f"n{n}.")})
        for c in self.node_cards:
            n = c.node.get("n")
            c.set_missing({k.split(".", 1)[1] for k in keys if k.startswith(f"l{n}.")})


# ------------------------------------------------------------------------------------------------ the window
class _Activity(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.Wheel):
            self.window.last_activity = datetime.now()
        return False


class ThyroidWindow(QMainWindow):
    RESCUE_KIND = "thyroid"           # U2: a draft that cannot be saved quietly is kept on this PC (update_ui.rescue)

    def __init__(self, db, user: User | None, standalone: bool = True, parent=None, backups=None):
        super().__init__(parent)
        if parent is not None:
            self.setWindowFlag(Qt.Window, True)
        self.db, self.user, self.standalone, self.backups = db, user, standalone, backups
        self.store = T.NmStore(db.conn)
        self.report: dict = T.blank()
        self.form: ReportForm | None = None
        self.dirty = False
        self.selected: int | None = None
        self.selected_node: int | None = None
        self._loading = False
        self._locked = False
        self._stamp = None
        self._cyto_stamp = None                     # NM-4: the signed cytology of the department's orders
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
            from . import live as live_ui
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
        self.a_save = act("Sačuvaj", lambda: self.save(), "Ctrl+S")
        self.a_final = act("Finalizuj", self.finalize, "Ctrl+Shift+F",
                           tip="Potpisuje nalaz (traži se vaša BRPIS lozinka); potpisuje specijalista, "
                               "specijalizant piše nacrt")
        self.a_reopen = act("Izmeni nalaz", self.reopen,
                            tip=f"Potpisan nalaz menja lekar koji ga je potpisao (do {T.REOPEN_DAYS} dana) ili "
                                "administrator, uz razlog")
        tb.addSeparator()
        pmenu = QMenu(self)
        pmenu.addAction("Štampaj nalaz…", self.print_report)
        pmenu.addAction("Sačuvaj nalaz kao PDF…", self.save_pdf)
        self.print_btn = QToolButton(text="Štampa ▾")
        self.print_btn.setMenu(pmenu)
        self.print_btn.setPopupMode(QToolButton.InstantPopup)
        self.a_print = tb.addWidget(self.print_btn)
        self.a_print.setVisible(ui_visible(self.user, "nm_print"))         # residents print nothing
        self.a_copy = act("Kopiraj nalaz", self.copy_report, "Ctrl+Shift+C")
        self.a_ranges = act("Referentni opsezi…", self.edit_ranges,
                            tip="Referentni opsezi laboratorije za hormone i antitela (samo administrator)")
        self.a_ranges.setVisible(TL.may_edit(self.user))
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
        self.map_panel = self._build_map_panel()
        self.tabs.addTab(self.map_panel, "Šema")
        self.text = QPlainTextEdit(readOnly=True)
        self.text.setFont(QFont("Consolas", 9))
        self.tabs.addTab(self.text, "Nalaz")
        self.missing_list = QListWidget()
        self.missing_list.itemActivated.connect(self._missing_clicked)
        self.missing_list.itemClicked.connect(self._missing_clicked)
        self.tabs.addTab(self.missing_list, "Nedostaje")
        self.cyto_tab = self._build_cyto_tab()
        self.tabs.addTab(self.cyto_tab, "Citologija")
        self.tabs.setTabVisible(self.tabs.indexOf(self.cyto_tab), self._sees_cytology())
        self.tabs.setMaximumWidth(560)
        split.addWidget(self.tabs)
        split.setSizes([220, 1060, 500])
        split.setStretchFactor(1, 1)
        self.setCentralWidget(split)
        self.status_label = QLabel()
        self.statusBar().addWidget(self.status_label, 1)
        self.form = ReportForm()
        self.form.lab_ranges = self._lab_ranges        # v0.124.0: the Administrator's reference ranges
        self.form.changed.connect(self._changed)
        self.form.selected.connect(self.select_nodule)
        self.form.node_selected.connect(self.select_node)
        self.form.previous.connect(self.take_previous)
        self.form.fna.connect(self.order_fna)
        self.form.set_fna_allowed(N.may_order(self.user) and ui_visible(self.user, "nm_order"))
        self.scroll.setWidget(self.form)

    def _sees_cytology(self) -> bool:
        return C.may_view_cytology(self.user) and ui_visible(self.user, "nm_cytology")

    def _build_cyto_tab(self) -> QWidget:
        """NM-4 „Citologija”: the signed Betezda report of the case linked to an FNA order of this examination."""
        from .pathology_panel import PathologyPanel
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 4, 4, 4)
        row = QHBoxLayout()
        row.addWidget(QLabel("Uputnica:"))
        self.cyto_pick = QComboBox()
        self.cyto_pick.currentIndexChanged.connect(self._cyto_picked)
        row.addWidget(self.cyto_pick, 1)
        v.addLayout(row)
        self.cyto_panel = PathologyPanel(self.db, L.NM, self._names(),
                                         title="Citologija – potpisan izveštaj (samo čitanje)")
        v.addWidget(self.cyto_panel, 1)
        self._cyto_orders: list[dict] = []
        return w

    def _fill_cyto_pick(self, orders: list[dict]):
        """The orders of the report in the picker of „Citologija”; the one shown stays chosen."""
        keep = self.cyto_pick.currentData()
        self._cyto_orders = [o for o in orders if o["stage"] != "cancelled"]
        self.cyto_pick.blockSignals(True)
        self.cyto_pick.clear()
        for o in self._cyto_orders:
            self.cyto_pick.addItem(f"{o['number']} · čvor {o.get('nodule_n')} · {N.STAGES.get(o['stage'], '')}",
                                   o["id"])
        i = self.cyto_pick.findData(keep) if keep is not None else -1
        self.cyto_pick.setCurrentIndex(i if i >= 0 else (0 if self._cyto_orders else -1))
        self.cyto_pick.blockSignals(False)
        self.cyto_pick.setEnabled(bool(self._cyto_orders))
        self._cyto_picked()

    def _cyto_picked(self, _i=None):
        i = self.cyto_pick.currentIndex()
        o = self._cyto_orders[i] if 0 <= i < len(self._cyto_orders) else None
        if o is not None or self.cyto_panel.order is not None:
            self.cyto_panel.set_order(o)
        if o is None:
            self.cyto_panel.line.setText("Za ovaj pregled nema uputnica za punkciju." if self.report.get("id")
                                         else "Sačuvajte nalaz; uputnice za punkciju su pri čvorovima.")

    def _build_header(self) -> QWidget:
        w = QWidget()
        g = QGridLayout(w)
        g.addWidget(QLabel("ID pacijenta:"), 0, 0)
        self.f_patient = QLineEdit(placeholderText="1–999999")
        self.f_patient.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,6}")))
        self.f_patient.setToolTip(T.PATIENT_ID_RULE)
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
        g.addWidget(QLabel("Sistem u nalazu:"), 1, 2)
        self.f_systems = QComboBox()
        for k, label in T.SYSTEMS.items():
            self.f_systems.addItem(label, k)
        self.f_systems.setToolTip("Šta se štampa. Oba sistema se uvek računaju i prikazuju na ekranu; odeljenje "
                                  "izveštava EU-TIRADS.")
        self.f_systems.currentIndexChanged.connect(lambda _i: self._changed())
        g.addWidget(self.f_systems, 1, 3)
        g.setColumnStretch(1, 1)
        g.setColumnStretch(3, 1)
        self.state_banner = QLabel()
        self.state_banner.setObjectName("banner")
        self.state_banner.setWordWrap(True)
        self.state_banner.hide()
        g.addWidget(self.state_banner, 2, 0, 1, 4)
        return w

    def _build_map_panel(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        self.place_btn = QPushButton("Postavi klikom")
        self.place_btn.setCheckable(True)
        self.place_btn.setToolTip("Klik na šemu upisuje režanj i trećinu izabranog čvora (na šemi vrata: nivo i "
                                  "stranu limfnog čvora); klik na oznaku bira čvor")
        self.place_btn.toggled.connect(self._placing)
        top.addWidget(self.place_btn)
        top.addStretch(1)
        v.addLayout(top)
        self.map_tabs = QTabWidget()
        self.map = ThyroidMap("gland")
        self.map.placed.connect(self._map_placed)
        self.map.extended.connect(self._map_extended)
        self.map.picked.connect(self.select_nodule)
        self.neck = ThyroidMap("neck")
        self.neck.placed.connect(self._neck_placed)
        self.neck.picked.connect(self.select_node)
        self.map_tabs.addTab(self.map, "Štitasta žlezda")
        self.map_tabs.addTab(self.neck, "Limfni čvorovi vrata")
        self.map_tabs.currentChanged.connect(lambda _i: self._placing(self.place_btn.isChecked()))
        v.addWidget(self.map_tabs, 3)
        self.transverse = TransverseView()
        v.addWidget(self.transverse, 1)
        leg = QHBoxLayout()
        for k in (2, 3, 4, 5):
            sw = QLabel(f"EU {k}")
            sw.setObjectName("biradsBadge")
            sw.setProperty("cat", T.group(k))
            leg.addWidget(sw)
        leg.addStretch(1)
        v.addLayout(leg)
        hint = QLabel("Šema je pogled spreda: desni režanj pacijenta je levo. Krug = čvor (veličina prema najvećem "
                      "promeru), prsten = cista; boja prema kategoriji sistema koji se štampa. Ctrl + klik dodaje (ili uklanja) "
                      "deo žlezde izabranom čvoru: dve trećine, ceo režanj ili cela žlezda.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        return w

    # ---------------------------------------------------------------- laboratory (v0.124.0)
    def _lab_ranges(self) -> list[dict]:
        try:
            return TL.ranges(self.db.setting)
        except storage.Errors:
            return TL.defaults()

    def edit_ranges(self):
        """The Administrator's „Referentni opsezi (hormoni i antitela)”; the rows not filled yet take the new list,
        filled rows keep the range they were entered with."""
        try:
            saved = open_ranges(self.db, self.user, self)
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return
        if saved and self.report.get("status") != "final":
            rows = [r for r in self.form.lab.rows() if TL.filled(r)]
            self.form.lab.set_rows(TL.form_rows(rows, self._lab_ranges()))
            self._refresh()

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
        bt: dict = {}
        if self._sees_cytology():
            try:
                self._cyto_stamp = C.stamp(self.db.conn)
                bt = C.results_of_reports(self.db.conn, [r["id"] for r in rows])
            except storage.Errors:
                bt = {}
        self.list.blockSignals(True)
        self.list.clear()
        for r in rows:
            cats = " · ".join(x for x in (f"EU {r['eu_max']}" if r.get("eu_max") else "",
                                          f"TR{r['acr_max']}" if r.get("acr_max") else "",
                                          ", ".join(f"Betezda {b['roman']}" for b in bt.get(r["id"], []))) if x) or "—"
            it = QListWidgetItem(f"{r['patient_id']} · {T.date_label(r['exam_date'])}\n{cats} · "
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
        cyto = None
        if self._sees_cytology():                   # NM-4: a case signed meanwhile shows its Betezda category
            try:
                cyto = C.stamp(self.db.conn)
            except storage.Errors:
                cyto = self._cyto_stamp
        if stamp != self._stamp or cyto != self._cyto_stamp:
            self.refresh_list()
        if cyto is not None and self.report.get("id") is not None:
            self._load_orders()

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
            return [u for u in self.db.users.all() if u.active and u.role in ("nuclear", "resident")
                    and (u.role == "nuclear" or u.username == getattr(self.user, "username", None))]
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

    def new_exam(self, ask: bool = True):
        if ask and not self._confirm_discard():
            return
        me = self.user.username if self.user is not None and self.user.can(T.PERM_EDIT) \
            and self.user.role != "admin" else ""
        self.load(T.blank("", date.today().isoformat(), me))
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
            self.f_systems.setCurrentIndex(max(0, self.f_systems.findData(report.get("systems") or T.DEFAULT_SYSTEMS)))
            self.form.load(report)
            self.selected = (report.get("nodules") or [{}])[0].get("n")
            self.selected_node = None
        finally:
            self._loading = False
        self.dirty = False
        self._apply_status()
        self._refresh()
        self._load_orders()
        self.refresh_list()

    # ---------------------------------------------------------------- NM-3: the FNA orders of the report
    def _load_orders(self):
        """Under each nodule card: its orders with their stage and what cytology has („Citologija u radu …”), and
        NM-4: the Betezda badge of each signed case; the picker of „Citologija”."""
        lines: dict = {}
        results: dict = {}
        orders: list[dict] = []
        rid = self.report.get("id")
        sees = self._sees_cytology()
        if rid is not None:
            try:
                orders = N.NmOrderStore(self.db.conn).of_report(rid)
                for o in orders:
                    text = N.stage_line(o)
                    if o["stage"] != "cancelled" and sees:
                        info = C.cytology(self.db.conn, o["id"])
                        if info["cyto_line"]:
                            text += " · " + info["cyto_line"]
                        if info["bethesda"]:
                            results.setdefault(o.get("nodule_n"), []).append(info["bethesda"])
                    lines.setdefault(o.get("nodule_n"), []).append(text)
            except storage.Errors:
                lines, results, orders = {}, {}, []
        self.form.set_orders(lines, results)
        if sees:
            self._fill_cyto_pick(orders)

    def order_fna(self, n: int):
        """„Uputnica za punkciju (FNA)…” on a nodule card: the report is saved first (the order needs it), then the
        order dialog; an open order of the same nodule is shown instead of a new one."""
        if not N.may_order(self.user):
            return
        if self.report.get("status") != "final" and (self.report.get("id") is None or self.dirty):
            if not self.save():
                return
        if self.report.get("id") is None:
            return
        from .thyroid_orders import NmOrderDialog
        try:
            store = N.NmOrderStore(self.db.conn)
            report = self.store.get(self.report["id"])
            mine = [o for o in store.of_report(self.report["id"]) if o.get("nodule_n") == n
                    and o["stage"] in ("ordered", "punctured")]
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return
        dlg = NmOrderDialog(self.db, self.user, report, order=mine[0] if mine else None, n=n, parent=self)
        dlg.exec()
        self._load_orders()

    def collect(self) -> dict:
        r = self.report
        r["patient_id"] = self.f_patient.text().strip()
        d = self.f_date.date()
        r["exam_date"] = date(d.year(), d.month(), d.day()).isoformat()
        r["doctor"] = self.f_doctor.currentData() or ""
        r["systems"] = self.f_systems.currentData() or T.DEFAULT_SYSTEMS
        self.form.collect(r)
        return r

    def _changed(self):
        if self._loading:
            return
        self.dirty = True
        self._refresh()

    def _refresh(self):
        """Cards, text, what is missing, the diagrams and the status line – after every change."""
        r = self.collect()
        self.form.refresh(r)
        self.form.collect(r)                         # the recommendation lines pre-ticked just now
        names = self._names()
        shown = r.get("report_text") if r.get("status") == "final" and r.get("report_text") else T.report_text(r, names)
        if self.text.toPlainText() != shown:
            self.text.setPlainText(shown)
        gaps = T.missing(r) if r.get("status") != "final" else []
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
        self.map.set_points([gland_point(r, f) for f in r.get("nodules") or []], self.selected)
        self.neck.set_points([node_point(x) for x in r.get("nodes") or []], self.selected_node)
        sel = next((f for f in r.get("nodules") or [] if f.get("n") == self.selected), None)
        self.transverse.set_nodule(self.selected if sel else None, (sel or {}).get("values", {}).get("size_mm"))
        self.status_label.setText(f"Nedostaje obaveznih elemenata: {len(gaps)}   Status: "
                                  f"{STATUS.get(r.get('status'), '')}" + ("   (izmene nisu sačuvane)" if self.dirty
                                                                           else ""))

    def _apply_status(self):
        r = self.report
        final = r.get("status") == "final"
        edit = T.may_edit(self.user) and not self._locked
        for w in (self.f_patient, self.f_date, self.f_doctor, self.f_systems):
            w.setEnabled(edit and not final)
        self.form.set_read_only(final or not edit)
        self.a_new.setEnabled(edit)
        self.a_save.setEnabled(edit and not final)
        self.a_final.setEnabled(edit and not final and T.may_sign(self.user))
        self.a_final.setVisible(T.may_sign(self.user))
        self.a_reopen.setVisible(final)
        self.a_reopen.setEnabled(final and T.may_reopen(self.user, r))
        self.place_btn.setEnabled(edit and not final)
        if final:
            when = r.get("finalized_at") or ""
            try:
                when = f"{datetime.fromisoformat(when):%d.%m.%Y. %H:%M}"
            except ValueError:
                pass
            self.state_banner.setText(f"Potpisan nalaz ({self._names().get(r.get('finalized_by'), r.get('finalized_by'))}"
                                      f", {when}) – samo za čitanje.")
            self.state_banner.show()
        elif not T.may_sign(self.user) and edit:
            self.state_banner.setText("Specijalizant piše nacrt; nalaz potpisuje specijalista nuklearne medicine.")
            self.state_banner.show()
        else:
            self.state_banner.hide()
        if final and self.place_btn.isChecked():
            self.place_btn.setChecked(False)

    # ---------------------------------------------------------------- the diagrams
    def _show_in_form(self, widget, x: int = 0, y: int = 40):
        """Scroll the form to a widget after the layout has caught up (a card just opened has no geometry yet)."""
        def go():
            try:
                self.scroll.ensureWidgetVisible(widget, x, y)
            except RuntimeError:                   # the card was removed meanwhile
                pass
        if widget is not None:
            QTimer.singleShot(0, self, go)

    def select_nodule(self, n: int | None):
        self.selected = n
        for i, o in enumerate(getattr(self, "_cyto_orders", [])):     # NM-4: „Citologija” follows the nodule
            if o.get("nodule_n") == n:
                self.cyto_pick.setCurrentIndex(i)
                break
        card = self.form.card(n)
        if card is not None:
            card.set_open(True)
            self._show_in_form(card, 0, 40)
        self.tabs.setCurrentWidget(self.map_panel)
        self.map_tabs.setCurrentIndex(0)
        self._refresh()

    def select_node(self, n: int | None):
        self.selected_node = n
        card = self.form.node_card(n)
        if card is not None:
            self._show_in_form(card, 0, 40)
        self.tabs.setCurrentWidget(self.map_panel)
        self.map_tabs.setCurrentIndex(1)
        self._refresh()

    def _placing(self, on: bool):
        self.map.set_placing(on and self.map_tabs.currentIndex() == 0)
        self.neck.set_placing(on and self.map_tabs.currentIndex() == 1)

    def _map_placed(self, lobe: str, third: str):
        if self.report.get("status") == "final":
            return
        card = self.form.card(self.selected)
        if card is None:
            card = self.form.add_nodule()
        card.set_values(lobe=[lobe], third=[third] if lobe != "isthmus" and third else [])
        self.selected = card.nodule["n"]
        self._show_in_form(card, 0, 40)
        self._refresh()

    def _map_extended(self, lobe: str, third: str):
        """Ctrl+click (v0.124.0): adds the lobe and the third to the selected nodule's ticks (or takes the part away
        when it is already the nodule's), so one nodule can cover two thirds, a whole lobe or the whole gland."""
        if self.report.get("status") == "final":
            return
        card = self.form.card(self.selected)
        if card is None:
            self._map_placed(lobe, third)
            return
        v = card.collect().get("values") or {}
        lobes, thirds = T.lobes_of(v), T.thirds_of(v)
        part = (lobe, third if lobe != "isthmus" else "")
        if part in T.place_parts(v) and len(T.place_parts(v)) > 1:
            if lobe != "isthmus" and len(thirds) > 1:
                thirds = [t for t in thirds if t != third]
            elif len(lobes) > 1:
                lobes = [x for x in lobes if x != lobe]
        else:
            lobes = lobes + [lobe] if lobe not in lobes else lobes
            if lobe != "isthmus" and third and third not in thirds:
                thirds = thirds + [third]
        card.set_values(lobe=T.lobes_of({"lobe": lobes}), third=T.thirds_of({"third": thirds}))
        self._show_in_form(card, 0, 40)
        self._refresh()

    def _neck_placed(self, level: str, side: str):
        if self.report.get("status") == "final":
            return
        card = self.form.node_card(self.selected_node)
        if card is None:
            card = self.form.add_node()
        for k, val in (("level", level), ("side", side)):
            card.rows[k].set_value(val)
        card.collect()
        self.selected_node = card.node["n"]
        self._changed()

    def _missing_clicked(self, item):
        key = item.data(Qt.UserRole)
        if not key:
            return
        if key[0] in "nl" and "." in key:
            try:
                n = int(key[1:].split(".", 1)[0])
            except ValueError:
                return
            card = self.form.card(n) if key[0] == "n" else self.form.node_card(n)
            if card is not None:
                if key[0] == "n":
                    card.set_open(True)
                row = card.rows.get(key.split(".", 1)[1])
                self._show_in_form(row or card, 0, 60)
            return
        row = self.form.rows.get(key)
        target = row or {"nodules": self.form.nodules_group, "nodes": self.form.nodes_group}.get(key)
        if target is not None:
            self._show_in_form(target, 0, 60)
        if key == "patient_id":
            self.f_patient.setFocus()

    def take_previous(self):
        """„Preuzmi čvorove iz prethodnog pregleda” of the same patient (the newest signed one before this)."""
        r = self.collect()
        try:
            prev = [x for x in self.store.of_patient(r.get("patient_id")) if x.get("id") != r.get("id")
                    and x.get("status") == "final" and (x.get("exam_date") or "") <= r.get("exam_date", "")]
        except (T.ThyroidError, *storage.Errors):
            prev = []
        if not prev:
            QMessageBox.information(self, TITLE, "Za ovog pacijenta nema ranijeg potpisanog nalaza.")
            return
        if self.form.cards and QMessageBox.question(
                self, TITLE, "Zameniti čvorove ovog nalaza čvorovima iz prethodnog pregleda?") != QMessageBox.Yes:
            return
        self.form.no_nodules.setChecked(False)
        self.form.set_nodules(T.nodules_from(prev[0], r.get("exam_date")))
        self.statusBar().showMessage(f"Preuzeti čvorovi iz pregleda {T.date_label(prev[0]['exam_date'])}.", 6000)
        self._changed()

    # ---------------------------------------------------------------- actions
    def _confirm_discard(self) -> bool:
        if not self.dirty or self.report.get("status") == "final":
            return True
        b = QMessageBox.question(self, TITLE, "Nalaz ima nesačuvane izmene. Sačuvati ih?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if b == QMessageBox.Save:
            return self.save()
        return b == QMessageBox.Discard

    def save(self, quiet: bool = False) -> bool:
        if not T.may_edit(self.user) or self._locked or self.report.get("status") == "final":
            return False
        r = self.collect()
        try:
            stored = self.store.save(r, self.user)
        except T.ConflictError as e:
            if not quiet:                        # U2: no box while locking, closing for an update or an account
                self._conflict(str(e))
            return False
        except T.ThyroidError as e:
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
            self.select_nodule(sel)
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
        if not T.may_sign(self.user) or self.report.get("status") == "final":
            return
        r = self.collect()
        gaps = T.missing(r)
        if gaps:
            self.tabs.setCurrentWidget(self.missing_list)
            QMessageBox.warning(self, "Finalizuj", "Nalaz nije potpun. Nedostaje:\n• "
                                + "\n• ".join(t for _k, t in gaps[:12]))
            return
        if self.user is not None and not confirm_password(self, self.db.users, self.user,
                                                          "Potpisivanje nalaza ultrazvuka štitaste žlezde"):
            return
        try:
            stored = self.store.finalize(r, self.user, self._names())
        except T.ConflictError as e:
            self._conflict(str(e))
            return
        except T.ThyroidError as e:
            QMessageBox.warning(self, "Finalizuj", str(e))
            return
        except storage.Errors:
            QMessageBox.information(self, "Finalizuj", DB_AWAY)
            return
        self.load(stored)
        self.statusBar().showMessage("Nalaz je potpisan.", 5000)

    def reopen(self):
        r = self.report
        if r.get("id") is None or not T.may_reopen(self.user, r):
            return
        reason, ok = QInputDialog.getText(self, "Izmeni nalaz", "Razlog izmene potpisanog nalaza:")
        if not ok:
            return
        try:
            self.load(self.store.reopen(r["id"], self.user, reason))
        except T.ThyroidError as e:
            QMessageBox.warning(self, "Izmeni nalaz", str(e))
        except storage.Errors:
            QMessageBox.information(self, "Izmeni nalaz", DB_AWAY)

    def _html(self) -> str:
        return T.report_html(self.collect(), self._names())

    def print_report(self):
        from PySide6.QtGui import QPageSize
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter

        from .lab_orders import _document
        if not T.may_print(self.user):
            return
        printer = QPrinter(QPrinter.HighResolution)
        printer.setPageSize(QPageSize(QPageSize.A4))
        dlg = QPrintDialog(printer, self)
        dlg.setWindowTitle("Štampaj nalaz ultrazvuka štitaste žlezde")
        if dlg.exec() == QDialog.Accepted:
            _document(self._html()).print_(printer)

    def save_pdf(self):
        from .lab_orders import html_to_pdf
        if not T.may_print(self.user):
            return
        r = self.collect()
        name = f"Stitasta zlezda {r.get('patient_id') or 'nalaz'} {r.get('exam_date')}.pdf"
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
        if self._locked or self.user is None or not self.standalone:
            return
        self._locked = True
        d = LoginDialog(self.db.users, self, "Zaključano", locked_user=self.user)
        ok = d.exec()
        self._locked = False
        self.last_activity = datetime.now()
        if not ok:
            if self.dirty and not self.save(quiet=True):
                from . import update_ui              # U2: „Zatvori program” on the lock screen – kept on this PC
                update_ui.rescue(self)
            self.dirty = False
            self._locked = True
            self.close()

    def _save_for_close(self) -> bool:
        was, self._locked = self._locked, False      # save() refuses while locked – this is the program's own
        try:
            return self.save(quiet=True)
        finally:
            self._locked = was

    def closeEvent(self, e):
        from . import lockguard
        mode = lockguard.quiet_mode(self)    # LK1: locked, closed by the locked reporting window, or restarting
        if self.dirty and self.report.get("status") != "final":
            if mode:                         # no question to whoever is at the PC; saved, or kept on this PC
                if not lockguard.keep_or_refuse(self, mode, self._save_for_close):
                    e.ignore()               # kept nowhere: nothing is thrown away, the window stays (locked)
                    return
            elif not self._confirm_discard():
                e.ignore()
                return
        self._list_timer.stop()
        if getattr(self, "_activity", None) is not None:
            QApplication.instance().removeEventFilter(self._activity)
        super().closeEvent(e)
