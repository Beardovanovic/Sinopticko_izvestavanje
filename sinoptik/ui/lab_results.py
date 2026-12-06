"""Immunohistochemistry in the report form (v0.49).

IhcSection is the section „Imunohistohemija” at the end of the report form: one row per antibody the pathologist
ordered, which comes by itself when the order is sent. A row is grey and cannot be changed until the Imunolab
finishes the order; while the card is in „U radu” the row says in red „U procesu IHC bojenja”. When the card is
green („Završeno i predato”) the rows of that order unlock: result (required), percent of cells (required for the
partial results, optional for Pozitivan), intensity (required for positive and partial results) and a short note.
The rows are explained in sinoptik/ihc.py; the report says them in one line, „Imunofenotip: …”.

IhcAddendumDialog is the same rows for a signed report: the orders that finished after signing, signed as an
addendum. ihc_ready() is the check at finalizing.
"""
from __future__ import annotations

from html import escape as esc

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from .. import case_sections as CS
from .. import ihc as IHC
from . import theme

STAINING_TONE = "staining"              # the red notice „U procesu IHC bojenja” (theme.py, light and dark)
GREY_TONE = "inactive"                  # locked rows, „Preuzeto u rad”
SECTION_TITLE = "IMUNOHISTOHEMIJA"
HINT = ("Redovi dolaze sami kada se imunohistohemija naruči. Otključavaju se kada laboratorija završi i preda "
        "pločice („Završeno i predato”). U nalazu: jedan red „Imunofenotip: …”, a kada je naručeno na više "
        "kalupa, po jedan red za svaki kalup.")


def _names(items, most: int = 6) -> str:
    items = list(items)
    return ", ".join(items[:most]) + (" …" if len(items) > most else "")


def blocking_text(blocked: list[tuple[str, list[str]]]) -> str:
    lines = [f"• {name}: nedostaje {', '.join(what)}" for name, what in blocked[:12]]
    more = f"\n… i još {len(blocked) - 12}" if len(blocked) > 12 else ""
    return ("Imunohistohemija: izveštaj se ne može finalizovati dok svako završeno antitelo nema rezultat.\n\n"
            + "\n".join(lines) + more + "\n\nZa neuspelo bojenje izaberite „Neinterpretabilan”.")


def staining_question(names: list[str]) -> str:
    return (f"Imunohistohemija još nije završena za: {_names(names)}.\n\nTa antitela neće biti u nalazu; "
            "rezultat se kasnije dodaje kao dodatak. Finalizovati ipak?")


def ihc_ready(win) -> bool:
    """Before a report is signed: the rows follow the orders as they stand now; an unlocked row without a
    complete result stops the signing, rows still being stained ask. True: go on with finalizing."""
    panel = getattr(win, "lab_panel", None)
    if panel is not None:
        panel.reload(force=True)
    value = CS.ihc_value_of(win.answers)
    if not IHC.is_v2(value):
        return True
    rows = IHC.rows_of(value)
    states = IHC.states(panel.orders if panel is not None else [])
    blocked = IHC.blocking(rows, states)
    if blocked:
        QMessageBox.warning(win, "Imunohistohemija", blocking_text(blocked))
        section = getattr(win, "ihc_section", None)
        if section is not None:
            section.focus_first_missing()
        return False
    grey = IHC.still_staining(rows, states)
    if not grey:
        return True
    return QMessageBox.question(win, "Imunohistohemija", staining_question(grey),
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes


def _breast_case(widget) -> bool:
    """Whether the open case of the reporting window is a breast case (its HER2 row offers the HER2 score)."""
    win = widget.window() if widget is not None else None
    return IHC.is_breast(getattr(win, "protocol", None))


class IhcRow(QFrame):
    """One antibody: what was ordered, the result fields and, under them, the state of the order."""
    changed = Signal()

    def __init__(self, row: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("ihcRow")
        self.base = dict(row)
        self._loading = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 3, 4, 3)
        lay.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(6)
        what = [f"<b>{esc(row['antibody'])}</b>"]
        if row.get("block"):
            what.append(f"kalup {esc(row['block'])}")
        if row.get("clone"):
            what.append(f"klon {esc(row['clone'])}")
        self.title = QLabel(" · ".join(what))
        self.title.setMinimumWidth(150)
        self.title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        top.addWidget(self.title, 2)
        self.result = QComboBox()
        self.result.addItem("— rezultat —", "")
        for code, label, _w, _g in IHC.RESULTS:
            self.result.addItem(label, code)
        self.result.setToolTip("Rezultat bojenja (obavezno)")
        self.percent = QSpinBox()
        self.percent.setRange(0, 100)
        self.percent.setSpecialValueText("— %")
        self.percent.setSuffix(" %")
        self.percent.setToolTip("Procenat obojenih ćelija (1–100)")
        self.intensity = QComboBox()
        self.intensity.addItem("— intenzitet —", "")
        for code, label, _w in IHC.INTENSITIES:
            self.intensity.addItem(label, code)
        self.intensity.setToolTip("Intenzitet bojenja")
        self.note = QLineEdit()
        self.note.setMaxLength(IHC.MAX_NOTE)
        self.note.setPlaceholderText("napomena, npr. membranski")
        self.note.setToolTip(f"Kratka napomena (obrazac bojenja), nije obavezna; najviše {IHC.MAX_NOTE} znakova")
        # HER2-ultralow (4 Dec 2026): the HER2 row of a breast case has an optional HER2 score
        self.her2 = QComboBox()
        self.her2.addItem("— HER2 skor —", "")
        for code, label, _w in IHC.HER2_SCORES:
            self.her2.addItem(label, code)
        self.her2.setToolTip("HER2 skor (nije obavezan): 0 bez bojenja, 0 ultranizak (HER2-ultralow = nepotpuno, "
                             "slabo membransko bojenje u ≤ 10% ćelija), 1+, 2+, 3+")
        self.breast = False
        for w, stretch in ((self.result, 0), (self.percent, 0), (self.intensity, 0), (self.her2, 0), (self.note, 2)):
            top.addWidget(w, stretch)
        for w in (self.percent, self.intensity):     # a hidden field keeps its place: the columns stay in line
            policy = w.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            w.setSizePolicy(policy)
        lay.addLayout(top)
        self.notice = QLabel()
        self.notice.setObjectName("ihcNotice")
        self.notice.setWordWrap(True)
        lay.addWidget(self.notice)
        self.qc = None                               # 3a: the control of the run that stained this slide
        self.qc_label = QLabel()
        self.qc_label.setObjectName("ihcNotice")
        self.qc_label.setWordWrap(True)
        self.qc_label.hide()
        lay.addWidget(self.qc_label)
        self.result.currentIndexChanged.connect(self._result_changed)
        self.percent.valueChanged.connect(self._edited)
        self.intensity.currentIndexChanged.connect(self._edited)
        self.note.textEdited.connect(self._edited)
        self.her2.currentIndexChanged.connect(self._edited)
        self.state, self.editable = IHC.ORDERED, False
        self.load(row)

    # ------------------------------------------------------------------ values
    def load(self, row: dict) -> None:
        self._loading = True
        self.base = dict(row)
        self.result.setCurrentIndex(max(0, self.result.findData(row.get("result") or "")))
        self.percent.setValue(int(row.get("percent") or 0))
        self.intensity.setCurrentIndex(max(0, self.intensity.findData(row.get("intensity") or "")))
        if self.note.text() != (row.get("note") or ""):
            self.note.setText(row.get("note") or "")
        self.her2.setCurrentIndex(max(0, self.her2.findData(row.get("her2_score") or "")))
        self._loading = False
        self._apply()

    def value(self) -> dict:
        out = {**self.base, "result": self.result.currentData() or "", "percent": self.percent.value() or None,
               "intensity": self.intensity.currentData() or "", "note": self.note.text()}
        out.pop("her2_score", None)
        if self.shows_her2() and self.her2.currentData():
            out["her2_score"] = self.her2.currentData()
        return IHC.clean_row(out) or out

    def shows_her2(self) -> bool:
        """The HER2 score is offered on the HER2 row of a breast case (and kept where a case already has one)."""
        return IHC.is_her2(self.base.get("antibody")) and (self.breast or bool(self.base.get("her2_score")))

    def set_breast(self, breast: bool) -> None:
        if breast != self.breast:
            self.breast = breast
            self._apply()

    def missing(self) -> list[str]:
        return IHC.missing(self.value()) if IHC.unlocked(self.state) else []

    # ------------------------------------------------------------------ state
    def set_state(self, state: str, reason: str = "", editable: bool = True) -> None:
        self.state, self.reason, self.editable = state, reason, editable
        self._apply()

    def set_qc(self, state: str | None) -> None:
        """3a: „kontrola nije prošla – ponavlja se” and the like under the row (never blocks, never printed). That
        nothing is judged yet is said only once the result can be written."""
        from .. import ihc_runs
        self.qc = state
        show = state in (ihc_runs.FAILED, ihc_runs.REPEATING) or (
            state == ihc_runs.PENDING and IHC.unlocked(getattr(self, "state", IHC.ORDERED)))
        self.qc_label.setText(f"Kontrola bojenja: {ihc_runs.STATE_TEXT[state]}" if show else "")
        theme.set_tone(self.qc_label, "alarm" if state != ihc_runs.PENDING else "warn")
        self.qc_label.setVisible(show)

    def _result_changed(self, *_):
        self._apply()
        self._edited()

    def _edited(self, *_):
        if not self._loading:
            self._apply()
            self.changed.emit()

    def _apply(self) -> None:
        code = self.result.currentData() or ""
        open_ = IHC.unlocked(getattr(self, "state", IHC.ORDERED)) and getattr(self, "editable", False)
        rule = IHC.percent_rule(code)
        self.result.setEnabled(open_)
        self.percent.setVisible(rule is not None or not code)
        self.percent.setEnabled(open_ and rule is not None)
        self.intensity.setVisible(IHC.needs_intensity(code) or not code)
        self.intensity.setEnabled(open_ and IHC.needs_intensity(code))
        self.note.setEnabled(open_)
        self.her2.setVisible(self.shows_her2())
        self.her2.setEnabled(open_)
        self.percent.setToolTip("Procenat obojenih ćelija (1–100): " + {"required": "obavezan",
                                                                        "optional": "nije obavezan"}.get(rule or "", "—"))
        state = getattr(self, "state", IHC.ORDERED)
        grey = not IHC.unlocked(state)
        theme.set_tone(self.title, GREY_TONE if grey else None)
        if state == IHC.STAINING:
            self.notice.setText(f"<b>{IHC.STAINING_NOTICE}</b>")
            theme.set_tone(self.notice, STAINING_TONE)
        elif state == IHC.TAKEN:
            self.notice.setText(IHC.TAKEN_NOTICE)
            theme.set_tone(self.notice, GREY_TONE)
        elif state == IHC.ORDERED:
            self.notice.setText(IHC.ORDERED_NOTICE)
            theme.set_tone(self.notice, GREY_TONE)
        elif state == IHC.NOT_DONE:
            reason = getattr(self, "reason", "")
            self.notice.setText(f"{IHC.NOT_DONE_NOTICE}" + (f": {esc(reason)}" if reason else ""))
            theme.set_tone(self.notice, GREY_TONE)
        else:
            missing = IHC.missing(self.value()) if getattr(self, "editable", False) else []
            self.notice.setText(f"Nedostaje: {', '.join(missing)}" if missing and code else "")
            theme.set_tone(self.notice, STAINING_TONE)
        self.notice.setVisible(bool(self.notice.text()))


class IhcRows(QWidget):
    """A list of IhcRow."""
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(2)
        self.widgets: list[IhcRow] = []
        self.breast = False

    def _key(self, r: dict):
        return IHC.key(r) or ("hand", r.get("antibody"), r.get("block"))

    def set_rows(self, rows: list[dict], states: dict, editable: bool, qc: dict | None = None) -> None:
        """The rows as they are now. A row that is already shown keeps its widget (and the focus in it).
        qc: 3a, {(order id, n): state of the run's control}."""
        keys = [self._key(r) for r in rows]
        if keys != [self._key(w.base) for w in self.widgets]:
            for w in self.widgets:
                w.setParent(None)
                w.deleteLater()
            self.widgets = []
            for r in rows:
                w = IhcRow(r, self)
                w.set_breast(self.breast)
                w.changed.connect(self.changed)
                self.lay.addWidget(w)
                self.widgets.append(w)
        for w, r in zip(self.widgets, rows):
            w.set_breast(self.breast)
            if w.value() != (IHC.clean_row(r) or r):
                w.load(r)
            st = states.get(r.get("order"), {}) if IHC.key(r) else {}
            w.set_state(IHC.row_state(r, states), st.get("reason", ""), editable)
            w.set_qc((qc or {}).get((r.get("order"), r.get("n"))) if IHC.key(r) else None)

    def rows(self) -> list[dict]:
        return [w.value() for w in self.widgets]

    def focus_first_missing(self) -> IhcRow | None:
        for w in self.widgets:
            if w.missing():
                (w.result if not w.value().get("result") else w.percent if "procenat ćelija" in w.missing()
                 else w.intensity).setFocus()
                return w
        return None


class IhcSection(QGroupBox):
    """„IMUNOHISTOHEMIJA” at the end of the report form."""
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(SECTION_TITLE, parent)
        self.setObjectName("ihcSection")
        lay = QVBoxLayout(self)
        lay.setSpacing(2)
        self.hint = QLabel(HINT)
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        self.list = IhcRows(self)
        self.list.changed.connect(self.changed)
        lay.addWidget(self.list)
        self.hide()

    def set_rows(self, rows: list[dict], states: dict, editable: bool, visible: bool = True) -> None:
        self.list.breast = _breast_case(self)
        self.list.set_rows(rows, states, editable, self._qc(rows))
        self.setVisible(bool(rows) and visible)

    def _qc(self, rows: list[dict]) -> dict:
        """3a: the control states of the slides of these rows, from the window's database."""
        db = getattr(self.window(), "db", None)
        ids = [r.get("order") for r in rows if IHC.key(r)]
        if db is None or not ids:
            return {}
        from .. import ihc_runs, storage
        try:
            return ihc_runs.states(db.conn, ids)
        except storage.Errors:
            return {}

    def rows(self) -> list[dict]:
        return self.list.rows()

    def focus_first_missing(self):
        w = self.list.focus_first_missing()
        if w is not None:
            area = self.parent()
            while area is not None and not isinstance(area, QScrollArea):
                area = area.parent()
            if area is not None:
                area.ensureWidgetVisible(w, 0, 80)


class IhcAddendumDialog(QDialog):
    """Immunohistochemistry of a signed report: the orders that finished after signing. Every row is open; the
    text of the addendum is the line „Imunofenotip: …”."""

    def __init__(self, rows: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Imunohistohemija – dodatak")
        self.resize(900, 420)
        lay = QVBoxLayout(self)
        hint = QLabel("Izveštaj je potpisan, pa se ovi rezultati dodaju ispod njega, kao dodatak sa datumom i "
                      "potpisom. Upišite rezultate, pa „Potpiši kao dodatak…”.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.list = IhcRows(self)
        self.list.breast = _breast_case(parent)
        self.list.set_rows(rows, {}, True)
        for w in self.list.widgets:
            w.set_state(IHC.DONE, "", True)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(self.list)
        lay.addWidget(area, 1)
        self.problem = QLabel()
        theme.set_tone(self.problem, STAINING_TONE)
        self.problem.setWordWrap(True)
        self.problem.hide()
        lay.addWidget(self.problem)
        row = QHBoxLayout()
        row.addStretch(1)
        self.ok = QPushButton("Potpiši kao dodatak…")
        self.ok.setDefault(True)
        self.ok.clicked.connect(self._ok)
        back = QPushButton("Odustani")
        back.clicked.connect(self.reject)
        row.addWidget(self.ok)
        row.addWidget(back)
        lay.addLayout(row)

    def rows(self) -> list[dict]:
        return self.list.rows()

    def _ok(self):
        blocked = [(r["antibody"], IHC.missing(r)) for r in self.rows() if IHC.missing(r)]
        if blocked:
            self.problem.setText("Nedostaje: " + "; ".join(f"{n} – {', '.join(w)}" for n, w in blocked[:6]))
            self.problem.show()
            self.list.focus_first_missing()
            return
        self.accept()

