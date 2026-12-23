"""Fixation times of breast specimens in the reporting and grossing window (P6; the rules are in sinoptik/fixation.py).

A small box above the form, only for the breast protocols and while the Administrator left the check on: the three
times (Vreme uzimanja tkiva, stavljanja u formalin, vađenja iz formalina) with „Sada”, and one line with the cold
ischaemia and the fixation time. The first two come from the linked imaging order until someone writes them here
(„iz uputnice”). A time is written when it is set; for a case not saved yet it waits for the first save.
Missing or out-of-range times also show as a row of the reminder strip and in the warning before the signature
(sinoptik/ui/reminders.py); they never block. No colours here.
"""
from __future__ import annotations

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMessageBox, QVBoxLayout

from .. import fixation as F
from .. import storage
from .imaging_orders import TimeField

TITLE = "Fiksacija"


class FixationBox(QFrame):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("labStrip")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 3, 6, 3)
        lay.setSpacing(2)
        head = QLabel("<b>Fiksacija tkiva dojke</b> (ER, PR, HER2: hladna ishemija i trajanje fiksacije)")
        lay.addWidget(head)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        self.fields: dict[str, TimeField] = {}
        for key, label in F.FIELDS:
            f = TimeField(label)
            f.on.toggled.connect(lambda _on=False: self._commit())
            f.edit.editingFinished.connect(self._commit)
            f.now_btn.clicked.connect(lambda _=False: self._commit())
            self.fields[key] = f
            row.addWidget(f)
        row.addStretch(1)
        lay.addLayout(row)
        self.result = QLabel()
        self.result.setObjectName("hint")
        self.result.setWordWrap(True)
        lay.addWidget(self.result)
        self._filling = False
        self.hide()

    # -------------------------------------------------------------- showing
    def fill(self, st: dict, editable: bool) -> None:
        self._filling = True
        try:
            for key, f in self.fields.items():
                f.set_value(st["times"].get(key))
                f.set_read_only(not editable)
                f.on.setToolTip("Preuzeto iz uputnice Centra za imidžing dijagnostiku"
                                if st["times"]["source"].get(key) == "order" else "")
        finally:
            self._filling = False
        self.show_result(st)

    def show_result(self, st: dict) -> None:
        times, lim = st["times"], st["lim"]
        a = F.assess(times, lim)
        parts = []
        if a["ci"] is not None:
            parts.append(f"Hladna ishemija: {a['ci']} min (do {F._num(lim['ci_max'])} min)")
        if a["fx"] is not None:
            parts.append(f"fiksacija: {F.hours(a['fx'])} h ({F._num(lim['fix_min'])}–{F._num(lim['fix_max'])} h)")
        text = "; ".join(parts) + "." if parts else ""
        if a["bad"]:
            text = a["bad"]
        elif a["out"]:
            text += (f" Van opsega: {'; '.join(a['out'])}. U izveštaju će stajati napomena da to može uticati na "
                     "rezultate ER, PR i HER2.")
        elif a["missing"]:
            text += (" " if text else "") + "Nedostaje: " + ", ".join(m.lower() for m in a["missing"]) + \
                ". Dok se ne upišu sva tri vremena, u izveštaju nema rečenice o fiksaciji."
        from_order = [lbl.lower() for k, lbl in F.FIELDS if times["source"].get(k) == "order"]
        if from_order:
            text += f"  (Iz uputnice: {', '.join(from_order)}.)"
        self.result.setText(text)

    # -------------------------------------------------------------- writing
    def _commit(self) -> None:
        if self._filling:
            return
        win = self.win
        st = getattr(win, "_fix", None)
        if not st or not editable(win):
            return
        new = {k: f.value() for k, f in self.fields.items()}
        changed = {k: v for k, v in new.items() if v != st["times"].get(k)}
        if not changed:
            return
        why = F.check_times({**{k: st["times"].get(k) for k, _ in F.FIELDS}, **changed})
        if why:
            QMessageBox.warning(win, TITLE, why)
            self.fill(st, True)
            return
        if win.case_id is None:
            st["pending"].update(changed)
        else:
            try:
                F.save_times(win.db.conn, win.case_id, changed, win.user)
            except ValueError as e:
                QMessageBox.warning(win, TITLE, str(e))
                self.fill(st, True)
                return
            except (storage.StorageError, *storage.Errors) as e:
                QMessageBox.warning(win, TITLE, f"Vreme nije sačuvano ({e}).")
                self.fill(st, True)
                return
        _load(win, st)
        self.fill(st, True)
        win.update_preview()


def build(win, layout) -> FixationBox:
    box = win.fixation_box = FixationBox(win)
    layout.addWidget(box)
    return box


def editable(win) -> bool:
    return win.status != "final" and getattr(win, "lock_holder", None) is None and win.can("edit")


def _active(win) -> bool:
    return win.form is not None and getattr(win, "protocol", None) is not None and F.applies(win.protocol.id)


def _load(win, st: dict) -> None:
    conn = win.db.conn
    st["lim"] = F.limits(conn)
    st["times"] = F.effective(conn, win.case_id, win.f_case.text().strip(), st["pending"])
    st["signed"] = F.saved(conn, win.case_id).get("signed_line") or ""


def refresh(win) -> dict | None:
    """At the start of every update_preview: (re)loads the times when the case, protocol or number changed."""
    box = getattr(win, "fixation_box", None)
    if box is None:
        return None
    if not _active(win):
        win._fix = None
        box.hide()
        return None
    key = (getattr(win.form, "generation", id(win.form)), win.case_id,   # one per case loaded (finding 5)
           win.protocol.id, win.f_case.text().strip(), win.status)
    st = getattr(win, "_fix", None)
    if st is None or st["key"] != key:
        keep = st["pending"] if st and st["key"] and st["key"][0] == key[0] and win.case_id is None else {}
        st = {"key": key, "pending": dict(keep)}
        try:
            _load(win, st)
        except (storage.StorageError, *storage.Errors):
            win._fix = None
            box.hide()
            return None
        win._fix = st
        box.fill(st, editable(win))
    box.setVisible(st["lim"]["on"])
    return st


def line(win) -> str:
    """The sentence of the report (meta['fixation']): as kept at signing for a signed case, else from the times."""
    st = getattr(win, "_fix", None)
    if not st or not _active(win):
        return ""
    if win.status == "final":
        return st["signed"]
    return F.report_line(st["times"], st["lim"])


def reminder(win) -> str:
    """The row of the reminder strip and of the warning before the signature ('' = none)."""
    st = getattr(win, "_fix", None)
    if not st or not _active(win) or win.status == "final":
        return ""
    return F.reminder(st["times"], st["lim"])


def after_save(win, status: str, meta: dict) -> None:
    """CaseDB.save went through: the times written before the first save of a draft (a signature wrote them, and
    its sentence, inside its own transaction: signing_record)."""
    st = getattr(win, "_fix", None)
    if st is None or win.case_id is None:
        return
    if status == "final":
        st["pending"] = {}
    try:
        if st["pending"]:
            F.save_times(win.db.conn, win.case_id, st["pending"], win.user)
            st["pending"] = {}
    except (ValueError, storage.StorageError, *storage.Errors) as e:
        win.statusBar().showMessage(f"Vremena fiksacije nisu sačuvana ({e}).", 8000)
    st["key"] = None                     # reloaded at the next update_preview


def signing_record(win):
    """SO1: what the signature writes of the fixation, inside its transaction – the times typed before the first
    save and the sentence the signed text holds – or None."""
    st = getattr(win, "_fix", None)
    if st is None or not _active(win):
        return None
    pending, user, line_now = dict(st["pending"]), win.user, line(win)

    def record(conn, case_id: int) -> None:
        if pending:
            F.save_times(conn, case_id, pending, user)
        F.keep_signed_line(conn, case_id, line_now)
    return record


def reload(win) -> bool:
    """C65 (decision 4): the times read again from the database – just before signing, and on a live change of the
    open case – because the technician may have written one at the grossing PC meanwhile. True when they changed
    (the box and the preview are then redrawn)."""
    st = getattr(win, "_fix", None)
    box = getattr(win, "fixation_box", None)
    if st is None or box is None or win.case_id is None or win.status == "final" or not _active(win):
        return False
    before = st["times"]
    try:
        _load(win, st)
    except (storage.StorageError, *storage.Errors):
        return False
    if st["times"] == before:
        return False
    box.fill(st, editable(win))
    win.update_preview()
    return True
