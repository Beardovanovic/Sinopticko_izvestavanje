"""Dynamic form built from a Protocol definition."""
from __future__ import annotations

import itertools
from html import escape

from PySide6.QtCore import Qt, Signal, QRegularExpression
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFrame, QGroupBox, QHBoxLayout, QLabel,
    QApplication, QLineEdit, QPlainTextEdit, QPushButton, QRadioButton, QScrollArea, QToolButton,
    QVBoxLayout, QWidget,
)

from . import theme
from .. import cyto_link, gross
from ..engine import CHOICE, EXCLUDED_KEY, MULTI, NUMBER, TEXT, Item, Protocol

DICTATION_ITEMS = ("gross_description",)   # polja sa diktiranjem (Makroskopski opis)
WORDING_ITEMS = ("gross_description", "micro_description")   # „Predlog…” iz potpisanih tekstova (v0.50)
COMBO_THRESHOLD = 8           # choices with more options use a drop-down
_NUM_RE = QRegularExpression(r"^\d{0,5}([.,]\d{0,2})?$")
_INT_RE = QRegularExpression(r"^\d{0,5}$")
# Optimisation review, finding 5: the main window loads the next case of the same protocol into the form it already
# has (ProtocolForm.reuse) instead of building a new one. A protocol listed here is always built anew; the reason
# is kept with it (tests/test_form_reuse.py checks every other protocol: reused form = new form, widget by widget).
NO_REUSE: dict[str, str] = {}
_GENERATION = itertools.count(1)     # one number per case loaded into a form (fixation.py tells loads apart by it)


def _repolish(w) -> None:
    w.style().unpolish(w)
    w.style().polish(w)


class _ClickLabel(QLabel):
    """Word-wrapping label that toggles its radio button / check box when clicked."""

    def __init__(self, text, button):
        super().__init__(text)
        self.button = button
        self.setWordWrap(True)
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, e):
        if self.button.isEnabled():
            if isinstance(self.button, QRadioButton):
                self.button.setChecked(True)
            else:
                self.button.toggle()
        super().mousePressEvent(e)


def _opt_text(o):
    """Option label; an autopsy 'Unremarkable' option also shows what it stands for (in grey)."""
    if not o.define:
        return o.label
    return lambda t: f"{escape(o.label)} <span style='color:{t['muted']}'>({escape(o.define)})</span>"


def _option_row(button, text):
    row = QHBoxLayout()
    row.setSpacing(4)
    row.addWidget(button, 0, Qt.AlignTop)
    lab = _ClickLabel("" if callable(text) else text, button)
    if callable(text):                       # v0.55: a text with a colour follows „Izgled”
        theme.bind_html(lab, text)
    row.addWidget(lab, 1)
    return row


def _row_widgets(row) -> list:
    return [row.itemAt(i).widget() for i in range(row.count()) if row.itemAt(i).widget() is not None]


def _input_edit(kind: str, unit: str | None) -> QLineEdit:
    e = QLineEdit()
    if kind == "number":
        e.setValidator(QRegularExpressionValidator(_NUM_RE, e))
        e.setMaximumWidth(110)
    elif kind == "integer":
        e.setValidator(QRegularExpressionValidator(_INT_RE, e))
        e.setMaximumWidth(80)
    else:
        e.setMinimumWidth(160)
        e.setMaximumWidth(320)
    e.setPlaceholderText(unit or ("broj" if kind in ("number", "integer") else "navesti…"))
    return e


class ItemWidget(QFrame):
    changed = Signal()
    noteRequested = Signal(str)
    wordingRequested = Signal(str)
    dictationCaptured = Signal(str, object)    # v0.51: item id, the final dictation pass (for learning)
    trainRequested = Signal()                  # v0.51: „Treniraj…”

    def __init__(self, item: Item, answers: dict, parent=None, box: int = 1):
        """box > 1: the item in the box of the range's box-th number (Makroskopski opis per number), bound to that
        number's dict; dictation and „Predlog…” there too (v0.82) under the key "item#box" (gross.box_key), and
        „u izveštaju” is set once, in the first number's box."""
        super().__init__(parent)
        self.item = item
        self.answers = answers
        self.box = box
        self.key = gross.box_key(item.id, box)
        self._loading = False
        self._first = box <= 1
        self.inputs: dict[str, QLineEdit] = {}
        self._retired: dict[str, list] = {}      # retired option id -> its widgets (combo: [row index]), see load()
        self.setObjectName("item")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(3)

        head = QHBoxLayout()
        title = QLabel()
        theme.bind_html(title, lambda t: item.label + (f"  <span style='color:{t['required']}'>*</span>"
                                                       if item.required else ""))
        title.setTextFormat(Qt.RichText)
        title.setWordWrap(True)
        title.setObjectName("itemTitle")
        head.addWidget(title, 1)
        self.in_report = QCheckBox("u izveštaju")
        self.in_report.setObjectName("inReport")
        self.in_report.setChecked(True)
        self.in_report.setToolTip("Prikaži ovaj parametar u izveštaju (podaci se čuvaju u svakom slučaju)")
        self.in_report.toggled.connect(self._on_report_toggle)
        head.addWidget(self.in_report)
        self._title = title
        if item.note:
            nb = QToolButton(text=f"ⓘ Napomena {item.note}")
            nb.setObjectName("noteButton")
            nb.setToolTip("Prikaži objašnjenje iz CAP protokola")
            nb.setAutoRaise(True)
            nb.setCursor(Qt.PointingHandCursor)
            nb.clicked.connect(lambda: self.noteRequested.emit(item.note))
            head.addWidget(nb)
        if item.type == CHOICE:
            clear = QToolButton(text="✕")
            clear.setToolTip("Poništi odgovor")
            clear.setAutoRaise(True)
            clear.clicked.connect(self._clear)
            head.addWidget(clear)
        lay.addLayout(head)

        if item.hint:
            h = QLabel(item.hint)
            h.setObjectName("hint")
            h.setWordWrap(True)
            lay.addWidget(h)

        body = QVBoxLayout()
        body.setContentsMargins(14, 0, 0, 0)
        lay.addLayout(body)
        if not self._first:
            self.in_report.hide()
        if item.type == "header":
            title.setObjectName("subHeader")
            self.in_report.hide()
        else:
            getattr(self, f"_build_{item.type}")(body)

        if item.staging_note:
            sn = QLabel("AJCC / UICC: " + item.staging_note)
            sn.setObjectName("stagingNote")
            sn.setWordWrap(True)
            sn.setContentsMargins(14, 2, 0, 0)
            sn.setToolTip("Razlika između izdanja TNM koje koristi CAP i najnovijeg AJCC / UICC TNM 9")
            lay.addWidget(sn)

        if item.who_note:
            wn = QLabel("SZO: " + item.who_note)
            wn.setObjectName("whoNote")
            wn.setWordWrap(True)
            wn.setContentsMargins(14, 2, 0, 0)
            wn.setToolTip("Razlika između vrednosti u protokolu i najnovijeg izdanja SZO klasifikacije tumora (Blue Books)")
            lay.addWidget(wn)

        # suggestion bar
        self.sugg = QWidget()
        sl = QHBoxLayout(self.sugg)
        sl.setContentsMargins(14, 2, 0, 0)
        self.sugg_label = QLabel()
        self.sugg_label.setObjectName("suggestion")
        self.sugg_label.setWordWrap(True)
        self.sugg_btn = QPushButton("Primeni")
        self.sugg_btn.setMaximumWidth(90)
        self.sugg_btn.clicked.connect(self._apply_suggestion)
        sl.addWidget(self.sugg_label, 1)
        sl.addWidget(self.sugg_btn)
        self.sugg.hide()
        lay.addWidget(self.sugg)
        self.warn = QLabel()
        self.warn.setObjectName("checkWarning")
        self.warn.setWordWrap(True)
        self.warn.setContentsMargins(14, 2, 0, 0)
        self.warn.hide()
        lay.addWidget(self.warn)
        self._suggested = None

    # ---------------------------------------------------------------- builders
    def _build_choice(self, body):
        it = self.item
        if len(it.options) >= COMBO_THRESHOLD:
            self.combo = QComboBox()
            self.combo.addItem("— odaberite —", None)
            for o in it.options:
                self.combo.addItem(o.label, o.id)
                if o.define:
                    self.combo.setItemData(self.combo.count() - 1, o.define, Qt.ToolTipRole)
                if o.retired:
                    self._retired[o.id] = [self.combo.count() - 1]
            self.combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.combo.setMinimumContentsLength(30)
            self.combo.currentIndexChanged.connect(self._on_change)
            body.addWidget(self.combo)
            for o in it.options:
                if o.input:
                    e = _input_edit(o.input, o.unit)
                    e.textChanged.connect(self._on_change)
                    self.inputs[o.id] = e
                    row = QHBoxLayout()
                    row.addWidget(QLabel(o.label + ":"))
                    row.addWidget(e)
                    row.addStretch()
                    w = QWidget()
                    w.setLayout(row)
                    w.setObjectName(f"row_{o.id}")
                    e._row = w
                    body.addWidget(w)
        else:
            self.combo = None
            self.group = QButtonGroup(self)
            self.radios = {}
            for o in it.options:
                rb = QRadioButton()
                self.group.addButton(rb)
                self.radios[o.id] = rb
                rb.toggled.connect(self._on_change)
                row = _option_row(rb, _opt_text(o))
                if o.input:
                    e = _input_edit(o.input, o.unit)
                    e.textChanged.connect(self._on_change)
                    e.textEdited.connect(lambda _t, r=rb: r.setChecked(True))
                    self.inputs[o.id] = e
                    row.addWidget(e)
                    if o.unit:
                        row.addWidget(QLabel(o.unit))
                body.addLayout(row)
                if o.retired:
                    self._retired[o.id] = _row_widgets(row)

    def _build_multi(self, body):
        self.checks = {}
        for o in self.item.options:
            cb = QCheckBox()
            cb.toggled.connect(self._on_change)
            self.checks[o.id] = cb
            row = _option_row(cb, _opt_text(o))
            if o.input:
                e = _input_edit(o.input, o.unit)
                e.textChanged.connect(self._on_change)
                e.textEdited.connect(lambda _t, c=cb: c.setChecked(True))
                self.inputs[o.id] = e
                row.addWidget(e)
            body.addLayout(row)
            if o.retired:
                self._retired[o.id] = _row_widgets(row)

    def _build_number(self, body):
        row = QHBoxLayout()
        self.edit = _input_edit("number", self.item.unit)
        self.edit.textChanged.connect(self._on_change)
        row.addWidget(self.edit)
        if self.item.unit:
            row.addWidget(QLabel(self.item.unit))
        row.addStretch()
        body.addLayout(row)

    def _build_text(self, body):
        long = any(k in self.item.id for k in ("comment", "findings", "additional", "other_biomarkers",
                                               "gross_description", "gross_cassettes", "micro_description"))
        if long:
            self.edit = QPlainTextEdit()
            self.edit.setFixedHeight(64)
            self.edit.textChanged.connect(self._on_change)
            from .spell import attach as spell_check
            spell_check(self.edit)                                    # P16: offline spell check
            if self.item.id in DICTATION_ITEMS:                       # mikrofon iznad polja (v0.28)
                from .dictation import DictationBar
                self.edit.setFixedHeight(150 if self._first else 120)
                self.dictation = DictationBar(self.edit, self)
                self.dictation.captured.connect(lambda d: self.dictationCaptured.emit(self.key, d))
                self.dictation.trainRequested.connect(self.trainRequested)
                body.addWidget(self.dictation)
            if self.item.id in WORDING_ITEMS:                         # v0.50: proposal from the signed texts
                self.wording_btn = QToolButton(text="✎ Predlog…")
                self.wording_btn.setObjectName("wordingButton")
                self.wording_btn.setToolTip("Predlog teksta iz potpisanih izveštaja (vaš stil ili odeljenje)")
                self.wording_btn.setCursor(Qt.PointingHandCursor)
                self.wording_btn.clicked.connect(lambda: self.wordingRequested.emit(self.key))
                if getattr(self, "dictation", None) is not None:
                    self.dictation.layout().addWidget(self.wording_btn)
                else:
                    row = QHBoxLayout()
                    row.addStretch()
                    row.addWidget(self.wording_btn)
                    body.addLayout(row)
                if self.item.id != "gross_description":
                    self.edit.setFixedHeight(120)
                from .phrases import attach_menu                      # P18: „Sačuvaj kao frazu…” (right click)
                attach_menu(self)
        else:
            self.edit = QLineEdit()
            self.edit.textChanged.connect(self._on_change)
        body.addWidget(self.edit)

    # ------------------------------------------------------------- read/write
    def _text(self, w):
        return w.toPlainText() if isinstance(w, QPlainTextEdit) else w.text()

    def _on_change(self, *_):
        if self._loading or self.item.type == "header":
            return
        it, a = self.item, self.answers
        for k in [k for k in a if k.startswith(it.id + ":")]:
            del a[k]
        if it.type == CHOICE:
            if self.combo is not None:
                val = self.combo.currentData()
            else:
                val = next((oid for oid, rb in self.radios.items() if rb.isChecked()), None)
            if val:
                a[it.id] = val
            else:
                a.pop(it.id, None)
            for oid, e in self.inputs.items():
                if hasattr(e, "_row"):
                    e._row.setVisible(oid == val)
                if oid == val and e.text().strip():
                    a[f"{it.id}:{oid}"] = e.text().strip()
        elif it.type == MULTI:
            vals = [oid for oid, cb in self.checks.items() if cb.isChecked()]
            if vals:
                a[it.id] = vals
            else:
                a.pop(it.id, None)
            for oid, e in self.inputs.items():
                if oid in vals and e.text().strip():
                    a[f"{it.id}:{oid}"] = e.text().strip()
        else:
            t = self._text(self.edit).strip()
            if t:
                a[it.id] = t.replace(",", ".") if it.type == NUMBER else t
            else:
                a.pop(it.id, None)
        self.changed.emit()

    def _on_report_toggle(self, on: bool):
        ex = [i for i in (self.answers.get(EXCLUDED_KEY) or []) if i != self.item.id]
        if not on:
            ex.append(self.item.id)
        if ex:
            self.answers[EXCLUDED_KEY] = ex
        else:
            self.answers.pop(EXCLUDED_KEY, None)
        self._style_excluded(not on)
        if not self._loading:
            self.changed.emit()

    def _style_excluded(self, excluded: bool):
        self._title.setProperty("excluded", excluded)
        self._title.style().unpolish(self._title)
        self._title.style().polish(self._title)

    def load(self):
        self._loading = True
        it, a = self.item, self.answers
        val = a.get(it.id)
        excluded = it.id in (a.get(EXCLUDED_KEY) or [])
        if self._first:                  # a further number's box: „u izveštaju” of the first box counts
            self.in_report.setChecked(not excluded)
            self._style_excluded(excluded)
        if it.type == "header":
            self._loading = False
            return
        try:
            if it.type == CHOICE:
                if self.combo is not None:
                    idx = self.combo.findData(val) if val else 0
                    self.combo.setCurrentIndex(max(idx, 0))
                else:
                    self.group.setExclusive(False)
                    for oid, rb in self.radios.items():
                        rb.setChecked(oid == val)
                    self.group.setExclusive(True)
                for oid, e in self.inputs.items():
                    e.setText(str(a.get(f"{it.id}:{oid}", "")))
                    if hasattr(e, "_row"):
                        e._row.setVisible(oid == val)
            elif it.type == MULTI:
                vals = val or []
                for oid, cb in self.checks.items():
                    cb.setChecked(oid in vals)
                for oid, e in self.inputs.items():
                    e.setText(str(a.get(f"{it.id}:{oid}", "")))
            else:
                t = "" if val is None else str(val)
                if it.type == NUMBER:
                    t = t.replace(".", ",")
                if isinstance(self.edit, QPlainTextEdit):
                    self.edit.setPlainText(t)
                else:
                    self.edit.setText(t)
            self._show_retired(val)
        finally:
            self._loading = False

    def _show_retired(self, val) -> None:
        """A retired option (engine.Option.retired) is offered only to a case that already holds it."""
        if not self._retired:
            return
        held = {o.id for o in self.item.offered(val)}
        combo = getattr(self, "combo", None)
        for oid, ws in self._retired.items():
            if combo is not None:
                combo.view().setRowHidden(ws[0], oid not in held)
            else:
                for w in ws:
                    w.setVisible(oid in held)

    def reset(self, answers: dict) -> None:
        """Back to the state of a newly built widget, now bound to `answers` (form reuse, finding 5); load() then
        fills in the new case exactly as in a new widget. Values themselves are all written again by load()."""
        self.answers = answers
        self.in_report.blockSignals(True)           # silently: its toggle would write into the new case's answers
        self.in_report.setChecked(True)
        self.in_report.blockSignals(False)
        if not self._first and self._title.property("excluded") is not None:   # the first box: load() sets it
            self._title.setProperty("excluded", None)
            _repolish(self._title)
        self._suggested = None
        self.sugg.hide()
        self.sugg_label.clear()
        if self.sugg_label.property("conflict") is not None:
            self.sugg_label.setProperty("conflict", None)
            _repolish(self.sugg_label)
        self.warn.hide()
        self.warn.clear()
        if self.property("missing") is not None:
            self.setProperty("missing", None)
            _repolish(self)
        if not self.isEnabled():
            self.setEnabled(True)
        if getattr(self, "wording_btn", None) is not None:
            self.wording_btn.setVisible(True)
        bar = getattr(self, "dictation", None)
        if bar is not None:
            bar.reset()
        edit = getattr(self, "edit", None)
        if isinstance(edit, QPlainTextEdit):
            spell = getattr(edit, "_spell", None)
            if spell is not None:
                spell.forget()
            edit.setReadOnly(False)

    def scroll_home(self) -> None:
        """Text fields scrolled to the start, as in a new widget (after load())."""
        edit = getattr(self, "edit", None)
        if isinstance(edit, QPlainTextEdit):
            edit.verticalScrollBar().setValue(0)
            edit.horizontalScrollBar().setValue(0)

    def _clear(self):
        if self.combo is not None:
            self.combo.setCurrentIndex(0)
        else:
            self.group.setExclusive(False)
            for rb in self.radios.values():
                rb.setChecked(False)
            self.group.setExclusive(True)
        self._on_change()

    # ------------------------------------------------------------ suggestions
    def set_suggestion(self, sugg):
        self._suggested = sugg
        if not sugg or Protocol.same_answer(self.item, self.answers.get(self.item.id), sugg[0]):
            self.sugg.hide()
            return
        if self.item.type == NUMBER:
            shown = str(sugg[0]).replace(".", ",") + (f" {self.item.unit}" if self.item.unit else "")
        elif self.item.type == TEXT:
            shown = str(sugg[0])
        else:
            shown = self.item.option(sugg[0]).label
        conflict = self.item.id in self.answers
        self.sugg_label.setProperty("conflict", conflict)
        self.sugg_label.style().unpolish(self.sugg_label)
        self.sugg_label.style().polish(self.sugg_label)
        if conflict:
            self.sugg_label.setText(f"⚠ Uneti odgovor odstupa od izračunatog: <b>{escape(shown)}</b> — {escape(sugg[1])}")
        else:
            self.sugg_label.setText(f"Predlog: <b>{escape(shown)}</b> — {escape(sugg[1])}")
        self.sugg.show()
        self.sugg_label.updateGeometry()
        self.sugg.updateGeometry()

    def set_warning(self, text: str | None):
        if text:
            self.warn.setText("⚠ " + text)
            self.warn.show()
        else:
            self.warn.hide()

    def _apply_suggestion(self):
        if not self._suggested:
            return
        self.answers[self.item.id] = self._suggested[0]
        self.load()
        self._on_change()

    def set_missing(self, missing: bool):
        self.setProperty("missing", missing)
        self.style().unpolish(self)
        self.style().polish(self)


class ProtocolForm(QScrollArea):
    changed = Signal()
    noteRequested = Signal(str)
    wordingRequested = Signal(str)
    dictationCaptured = Signal(str, object)    # v0.51: item id, the final dictation pass (for learning)
    trainRequested = Signal()                  # v0.51: „Treniraj…”

    def __init__(self, protocol: Protocol, answers: dict, parent=None):
        super().__init__(parent)
        self.protocol = protocol
        self.answers = answers
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setSpacing(10)
        self.widgets: dict[str, ItemWidget] = {}
        self.boxes = []
        self.filter: set[str] | None = None        # v0.23: only these items (e.g. the gross view)
        # a range of numbers (11123-11128/26): one Makroskopski opis per number, each under its number (set_numbers)
        own = gross.part_ids(protocol)
        self._numbers: list[str] = []
        self._gross_layout = None
        self._first_head = None
        self.part_blocks: list[QWidget] = []
        self.part_widgets: list[ItemWidget] = []
        self._read_only = False
        self._wording_on = self._training_on = self._dictation_on = None   # as last set (set_*_visible)
        for sec in protocol.sections:
            box = QGroupBox(sec.title.upper().replace("PTNM", "pTNM"))
            bl = QVBoxLayout(box)
            bl.setSpacing(2)
            if sec.id == gross.SECTION_ID and own:
                self._gross_layout = bl
                self._first_head = QLabel()
                self._first_head.setObjectName("subHeader")
                self._first_head.hide()
            for it in sec.items:
                if self._first_head is not None and it.id in own and bl.indexOf(self._first_head) < 0:
                    bl.addWidget(self._first_head)
                w = ItemWidget(it, answers)
                w.changed.connect(self._changed)
                w.noteRequested.connect(self.noteRequested)
                w.wordingRequested.connect(self.wordingRequested)
                w.dictationCaptured.connect(self.dictationCaptured)
                w.trainRequested.connect(self.trainRequested)
                bl.addWidget(w)
                self.widgets[it.id] = w
            lay.addWidget(box)
            self.boxes.append((sec, box))
        lay.addStretch()
        self.inner_lay = lay
        self.extras: list[QWidget] = []              # v0.49: sections of the case (Imunohistohemija)
        self.setWidget(inner)
        self.case_lookup = self._window_cases        # serous fluid cytology of the same patient (cyto_link)
        self.cyto_status = None
        self.generation = next(_GENERATION)
        self.shape = None                            # what the main window built it for (main_window._form_shape)
        for it in protocol.items():
            if cyto_link.is_target(protocol.id, it.id):
                self._add_cytology_link(self.widgets[it.id])
        for w in self.widgets.values():
            w.load()
        self.refresh()

    # ------------------------------------------------ reuse for the next case (optimisation review, finding 5)
    def busy(self) -> bool:
        """A dictation is being recorded, transcribed or played back in the form: it is not reused (as before, a
        new form is built and this one goes away)."""
        return any(bar.busy() for bar in self.dictation_bars())

    def reusable(self) -> bool:
        return self.protocol.id not in NO_REUSE and not self.busy()

    def reuse(self, answers: dict) -> None:
        """Loads another case into this form instead of building a new one. First every widget goes back to the
        state of a newly built form (no range boxes, no sections of the case, no filter, editable, no
        suggestions, warnings or marks, no dictation, empty undo history, scrolled to the top, no focus), so that
        nothing of the previous case can stay; then the answers are loaded exactly as the constructor loads them.
        tests/test_form_reuse.py compares the result with a new form for every protocol."""
        if not self.reusable():
            raise RuntimeError(f"obrazac {self.protocol.id} se ne koristi ponovo")
        fw = QApplication.focusWidget()
        if fw is not None and self.isAncestorOf(fw):
            fw.clearFocus()
        self.answers = answers
        for blk in self.part_blocks:
            blk.setParent(None)
            blk.deleteLater()
        self.part_blocks, self.part_widgets = [], []
        self._numbers = []
        if self._first_head is not None:
            self._first_head.clear()
            self._first_head.hide()
        for w in self.extras:
            w.setParent(None)
            w.deleteLater()
        self.extras = []
        self.filter = None
        self._read_only = False
        self._wording_on = self._training_on = self._dictation_on = None
        self.case_lookup = self._window_cases
        if self.cyto_status is not None:
            self.cyto_status.clear()
        for w in self.widgets.values():
            w.reset(answers)
        for w in self.widgets.values():
            w.load()
            w.scroll_home()
        self.refresh()
        self.verticalScrollBar().setValue(0)
        self.horizontalScrollBar().setValue(0)
        self.generation = next(_GENERATION)

    # ------------------------------------------------ serous fluid cytology -> CAP gyn fluid field
    def _add_cytology_link(self, w: "ItemWidget") -> None:
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(14, 2, 0, 0)
        btn = QToolButton(text="Preuzmi iz citologije")
        btn.setObjectName("cytologyLink")
        btn.setToolTip("Predlog odgovora iz citološkog nalaza serozne tečnosti (peritonealna tečnost ili ispirak) "
                       "istog pacijenta; primenjuje se tek kada ga prihvatite")
        btn.clicked.connect(self.take_cytology)
        self.cyto_status = QLabel()
        self.cyto_status.setObjectName("hint")
        self.cyto_status.setWordWrap(True)
        rl.addWidget(btn)
        rl.addWidget(self.cyto_status, 1)
        w.layout().insertWidget(w.layout().indexOf(w.sugg), row)
        self.cyto_button = btn

    def _window_cases(self) -> list[dict]:
        """Other cases of the patient of the open case, newest first, with their answers. Read from the main
        window (db, patient ID field, open case, user); an empty list when the form is shown elsewhere."""
        win = self.window()
        db, f_pid = getattr(win, "db", None), getattr(win, "f_pid", None)
        pid = f_pid.text().strip() if f_pid is not None else ""
        if db is None or not pid:
            return []
        rows = db.patient_cases(pid, getattr(win, "case_id", None), user=getattr(win, "user", None))
        out = []
        for r in rows:
            if r.get("protocol_id") == cyto_link.SEROUS:
                full = db.get(r["id"]) or {}
                out.append({**r, "answers": full.get("answers") or {}})
        return out

    def take_cytology(self) -> bool:
        """Stores the patient's newest peritoneal serous fluid cytology under cyto_link.FLUID_KEY, so that the
        fluid field shows it as a suggestion. Nothing is answered here."""
        case = cyto_link.peritoneal_case(self.case_lookup())
        if not case:
            self.cyto_status.setText("Nema citološkog nalaza peritonealne tečnosti ili ispirka za ovog pacijenta.")
            return False
        self.answers[cyto_link.FLUID_KEY] = cyto_link.record(case)
        self.cyto_status.setText(f"Preuzet citološki nalaz {case.get('case_number') or ''}; "
                                 "predlog je ispod polja.")
        self._changed()
        return True

    def _changed(self):
        self.refresh()
        self.changed.emit()

    def set_numbers(self, numbers) -> None:
        """The numbers of the case: for a range one more box of the Makroskopski opis for every number after the
        first, each headed with its number, bound to its dict in answers (gross.sync_parts). One number: none."""
        numbers = list(numbers or [])
        if self._gross_layout is None or numbers == self._numbers:
            return
        self._numbers = numbers
        shown = gross.sync_parts(self.answers, numbers)
        for blk in self.part_blocks:
            blk.setParent(None)
            blk.deleteLater()
        self.part_blocks, self.part_widgets = [], []
        self._first_head.setText(numbers[0] if len(numbers) > 1 else "")
        self._first_head.setVisible(len(numbers) > 1)
        once_after = [self.widgets[i] for i in gross.ONCE_IDS if i in self.widgets
                      and self._gross_layout.indexOf(self.widgets[i]) > self._gross_layout.indexOf(self._first_head)]
        at = min((self._gross_layout.indexOf(w) for w in once_after), default=self._gross_layout.count())
        items = gross.part_items(self.protocol)
        for i, part in enumerate(shown):
            blk = QWidget()
            bl = QVBoxLayout(blk)
            bl.setContentsMargins(0, 8, 0, 0)
            bl.setSpacing(2)
            head = QLabel(numbers[i + 1])
            head.setObjectName("subHeader")
            bl.addWidget(head)
            blk._items = []
            for it in items:
                w = ItemWidget(it, part, box=i + 2)
                w.changed.connect(self._changed)
                w.noteRequested.connect(self.noteRequested)
                w.wordingRequested.connect(self.wordingRequested)
                w.dictationCaptured.connect(self.dictationCaptured)
                w.trainRequested.connect(self.trainRequested)
                w.load()
                self._apply_tools(w)
                w.setEnabled(not self._read_only)
                bl.addWidget(w)
                blk._items.append(w)
                self.part_widgets.append(w)
            self._gross_layout.insertWidget(at + i, blk)
            self.part_blocks.append(blk)
        self.refresh()

    def refresh(self):
        p, a = self.protocol, self.answers
        missing = {it.id for it in p.missing_required(a)}
        sugg = p.suggestions(a)
        warns = p.warnings(a)
        for blk in self.part_blocks:                 # the boxes of further numbers follow the first box's items
            any_visible = False
            for w in blk._items:
                vis = p.is_visible(w.item, a) and (self.filter is None or w.item.id in self.filter)
                w.setVisible(vis)
                any_visible |= vis
            blk.setVisible(any_visible)
        for sec, box in self.boxes:
            sec_visible = p.is_visible(sec, a)
            any_visible = False
            for it in sec.items:
                vis = sec_visible and p.is_visible(it, a) and (self.filter is None or it.id in self.filter)
                w = self.widgets[it.id]
                w.setVisible(vis)
                any_visible |= vis
                if vis:
                    w.set_missing(it.id in missing)
                    w.set_suggestion(sugg.get(it.id))
                    w.set_warning(warns.get(it.id))
            box.setVisible(any_visible)

    def set_filter(self, ids: set[str] | None):
        self.filter = ids
        self.refresh()
        for w in self.extras:                      # a view of a few items (Makroskopija, ex tempore) has none
            w.setProperty("filtered", ids is not None)
            if ids is not None:
                w.hide()

    def add_section(self, widget: QWidget, before: tuple = ()) -> None:
        """A section that belongs to the case and not to the protocol (v0.49): right after the protocol's own
        sections – before the first section whose id is in `before` (the codes the program adds), else last."""
        at = next((self.inner_lay.indexOf(box) for sec, box in self.boxes if sec.id in before),
                  self.inner_lay.count() - 1)
        self.inner_lay.insertWidget(at, widget)
        self.extras.append(widget)

    def apply_all_suggestions(self) -> tuple[int, int]:
        """Fill every unanswered item that has a suggestion (repeats so chained
        values, e.g. mitotic score -> Nottingham grade, resolve). Answers the
        pathologist already entered are never overwritten.
        Returns (number applied, number of remaining conflicts)."""
        applied = 0
        for _ in range(5):
            new = {k: v for k, v in self.protocol.suggestions(self.answers).items()
                   if k not in self.answers}
            if not new:
                break
            for item_id, (opt_id, _why) in new.items():
                self.answers[item_id] = opt_id
                self.widgets[item_id].load()
                applied += 1
        conflicts = sum(1 for k, (v, _) in self.protocol.suggestions(self.answers).items()
                        if not Protocol.same_answer(self.protocol.item(k), self.answers.get(k), v))
        self.refresh()
        if applied:
            self.changed.emit()
        return applied, conflicts

    def reload(self):
        for w in self.widgets.values():
            w.load()
        self.refresh()
        self.changed.emit()

    def scroll_to(self, item_id: str):
        w = self.widgets.get(item_id)
        if w and w.isVisible():
            self.ensureWidgetVisible(w, 0, 120)
            w.setFocus()

    def _all(self) -> list:
        return [*self.widgets.values(), *self.part_widgets]

    def widget_for(self, key: str):
        """The widget of an item by its box key: "gross_description" or "gross_description#3" (v0.82)."""
        return self.widgets.get(key) or next((w for w in self.part_widgets if w.key == key), None)

    def _apply_tools(self, w) -> None:
        """The boxes of further numbers show the tools as set for the first box (set_*_visible)."""
        if getattr(w, "wording_btn", None) is not None and self._wording_on is not None:
            w.wording_btn.setVisible(self._wording_on)
        bar = getattr(w, "dictation", None)
        if bar is not None:
            if self._training_on is not None:
                bar.train_btn.setVisible(self._training_on)
            if self._dictation_on is not None:
                self._dictation_parts(bar, self._dictation_on)

    def set_wording_visible(self, on: bool):
        """„Predlog…” buttons only for the levels that may use them (v0.50)."""
        self._wording_on = on
        for w in self._all():
            if getattr(w, "wording_btn", None) is not None:
                w.wording_btn.setVisible(on)

    def set_training_visible(self, on: bool):
        """„Treniraj…” next to the dictation (v0.51): users whose dictations are kept for learning."""
        self._training_on = on
        for w in self._all():
            bar = getattr(w, "dictation", None)
            if bar is not None:
                bar.train_btn.setVisible(on)

    def set_dictation_visible(self, on: bool):
        """v0.52: „🎤 Diktiraj” and „▶ Reprodukuj” only on a PC that dictates (workplace role); „✎ Predlog…”,
        which sits in the same row, stays."""
        self._dictation_on = on
        for w in self._all():
            bar = getattr(w, "dictation", None)
            if bar is not None:
                self._dictation_parts(bar, on)

    @staticmethod
    def _dictation_parts(bar, on: bool) -> None:
        for part in (bar.button, bar.play_btn, bar.label):
            part.setVisible(on)
        if not on:
            bar.train_btn.setVisible(False)

    def dictation_bars(self) -> list:
        return [w.dictation for w in self._all() if getattr(w, "dictation", None) is not None]

    def set_read_only(self, ro: bool):
        self._read_only = ro
        for w in [*self.widgets.values(), *self.part_widgets]:
            w.setEnabled(not ro)
