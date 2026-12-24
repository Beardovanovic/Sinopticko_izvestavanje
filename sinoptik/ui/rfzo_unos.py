"""RFZO 4a-2: the „RFZO unos” panel – a small window on top of BIRPIS from which the technician pastes the codes.
The logic and the check that the paste went into BIRPIS are described in sinoptik/rfzo_unos.py."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QMimeData, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QVBoxLayout, QWidget)

from .. import rfzo as R
from .. import rfzo_unos as U
from .. import storage
from ..auth import AuthError
from .lab_window import DB_AWAY
from . import dbguard

COPY_KEY = "F8"
NEXT_DELAY_MS = 250                   # the next paste goes on the clipboard after BIRPIS has taken this one


class DelayedText(QMimeData):
    """Text produced only when a program asks for it (Windows delayed rendering): asking = pasting."""

    def __init__(self, text: str, on_request):
        super().__init__()
        self._text, self._on_request = text, on_request

    def formats(self):
        return ["text/plain"]

    def hasFormat(self, mime):          # noqa: N802 (Qt)
        return mime == "text/plain"

    def retrieveData(self, mime, preferred):     # noqa: N802 (Qt)
        if mime != "text/plain":
            return None
        self._on_request()
        return self._text


class PastePanel(QWidget):
    """„RFZO unos”: the cases of a workplace for a day, one paste after another into BIRPIS."""

    @dbguard.opening(U.TITLE)
    def __init__(self, db, user, workplace: str, date_from: str, date_to: str, parent=None,
                 foreground=U.foreground, clipboard=None):
        super().__init__(parent, Qt.Window | Qt.WindowStaysOnTopHint)
        self.db, self.user, self.workplace = db, user, workplace
        self.period = (date_from, date_to)
        self.foreground = foreground
        self.clipboard = clipboard or QApplication.clipboard()
        self.cfg = U.settings(db.conn)
        self.offered = None                       # the Step that is on the clipboard now
        self._mime = None                         # its DelayedText
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.release)
        self.wp_name = next((w["name"] for w in R.workplaces(db.conn, False) if w["key"] == workplace), workplace)
        self.setWindowTitle(f"{U.TITLE} – {self.wp_name}")
        self.resize(460, 560)
        lay = QVBoxLayout(self)
        nav = QHBoxLayout()
        self.b_prev, self.b_next = QPushButton("◀"), QPushButton("▶")
        self.b_prev.setToolTip("Prethodni slučaj")
        self.b_next.setToolTip("Sledeći slučaj")
        self.b_prev.clicked.connect(lambda: self.go(self.index - 1))
        self.b_next.clicked.connect(lambda: self.go(self.index + 1))
        self.case_label = QLabel()
        self.case_label.setTextFormat(Qt.RichText)
        self.number = QLineEdit()
        self.number.setPlaceholderText("PH broj")
        self.number.setMaximumWidth(110)
        self.number.returnPressed.connect(lambda: self.go_number(self.number.text()))
        for w in (self.b_prev, self.case_label, self.b_next):
            nav.addWidget(w)
        nav.addStretch(1)
        nav.addWidget(self.number)
        lay.addLayout(nav)
        self.todo = QListWidget()
        lay.addWidget(self.todo, 3)
        self.remove_label = QLabel()
        self.remove_label.setWordWrap(True)
        self.remove_label.setObjectName("hint")
        lay.addWidget(self.remove_label)
        row = QHBoxLayout()
        self.b_copy = QPushButton(f"Kopiraj sledeću ({COPY_KEY})")
        self.b_copy.setDefault(True)
        self.b_copy.clicked.connect(self.copy_next)
        self.b_skip = QPushButton("Preskoči")
        self.b_skip.clicked.connect(self.skip)
        self.b_undo = QPushButton("Vrati poslednju")
        self.b_undo.setToolTip("BIRPIS nije primio poslednju šifru: vraća se na vrh liste")
        self.b_undo.clicked.connect(lambda: self.undo())
        for b in (self.b_copy, self.b_skip, self.b_undo):
            row.addWidget(b)
        lay.addLayout(row)
        QShortcut(QKeySequence(COPY_KEY), self, activated=self.copy_next)
        lay.addWidget(QLabel("Uneto"))
        self.done = QListWidget()
        lay.addWidget(self.done, 2)
        self.b_back = QPushButton("Vrati")
        self.b_back.setToolTip("Izabrana šifra nije uneta u BIRPIS: vraća se na vrh liste")
        self.b_back.clicked.connect(lambda: self.undo(self.done.currentRow()))
        lay.addWidget(self.b_back, 0, Qt.AlignLeft)
        self.status = QLabel()
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.reload()

    # ------------------------------------------------------------------ cases
    def reload(self, keep: str | None = None):
        try:
            self.queues = U.day_queues(self.db.conn, self.workplace, *self.period, self.cfg["quantity"])
        except storage.Errors:
            QMessageBox.information(self, U.TITLE, DB_AWAY)
            self.queues = []
        numbers = [q.case_number for q in self.queues]
        self.index = numbers.index(keep) if keep in numbers else 0
        self._show()

    @property
    def queue(self) -> U.CaseQueue | None:
        return self.queues[self.index] if 0 <= self.index < len(self.queues) else None

    def go(self, index: int):
        if 0 <= index < len(self.queues):
            self.index = index
            self.offered = None
            self._show()

    def go_number(self, text: str):
        from .. import casenum
        key = casenum.first_key(text or "") or (text or "").strip()
        for i, q in enumerate(self.queues):
            if q.case_number == key or casenum.first_key(q.case_number, saved=True) == key:
                self.number.clear()
                return self.go(i)
        self.status.setText(f"Broj {text.strip()} nije na listi za unos ({self.wp_name}).")

    def _show(self):
        q = self.queue
        n = len(self.queues)
        self.b_prev.setEnabled(self.index > 0)
        self.b_next.setEnabled(self.index < n - 1)
        if q is None:
            self.case_label.setText("Nema slučajeva za unos.")
        else:
            pid = f" · ID {q.patient_id}" if q.patient_id else ""
            rng = f" (raspon {q.range})" if q.range else ""
            self.case_label.setText(f"Slučaj {self.index + 1} od {n}: <b>{q.case_number}</b>{rng}{pid}")
        self.todo.clear()
        for i, s in enumerate(q.todo if q else []):
            item = QListWidgetItem(("▶ " if i == 0 else "   ") + s.label())
            if i == 0:
                f = item.font()
                f.setBold(True)
                item.setFont(f)
            self.todo.addItem(item)
        self.done.clear()
        for s in q.done if q else []:
            self.done.addItem(f"{s.label()} · {s.pasted_at[11:16]}")
        self.remove_label.setText(
            ("Uklonite u BIRPIS-u ručno: " + "; ".join(f"{c} × {k}" for c, _n, k in q.remove)) if q and q.remove else "")
        self.remove_label.setVisible(bool(q and q.remove))
        has = bool(q and q.todo)
        self.b_copy.setEnabled(has)
        self.b_skip.setEnabled(has and len(q.todo) > 1)
        self.b_undo.setEnabled(bool(q and q.done))
        self.b_back.setEnabled(bool(q and q.done))

    # ------------------------------------------------------------------ the clipboard
    def copy_next(self):
        q = self.queue
        if q is None or q.next is None:
            return
        step = q.next
        self.offered = step
        self._mime = DelayedText(step.text(), lambda: self._requested(step))
        self.clipboard.setMimeData(self._mime)
        self.status.setText(f"Na klipbordu: {step.text()} – nalepite u BIRPIS (Ctrl+V).")

    def _requested(self, step):
        """A program asked for the text on the clipboard – something is pasting it."""
        q = self.queue
        if step is not self.offered or q is None or q.next is not step:
            return                                    # asked again for one already counted
        if QApplication.activeWindow() is not None:
            return                                    # BRPIS itself (or a clipboard history tool while BRPIS is in front)
        title, exe = self.foreground()
        if not U.is_birpis(title, exe, self.cfg):
            where = title or exe or "drugi program"
            self.status.setText(f"„{step.text()}” je nalepljeno van BIRPIS-a ({where}) – linija ostaje.")
            return
        self.offered = None
        q.taken(datetime.now().isoformat(timespec="seconds"))
        QTimer.singleShot(NEXT_DELAY_MS, self, self._after_paste)

    def _after_paste(self):
        q = self.queue
        if q is not None and q.finished():
            self._finish_case(q)
            return
        self._show()
        self.copy_next()                              # the next one, so the technician only presses Ctrl+V

    def _finish_case(self, q):
        try:
            R.mark_entered(self.db.conn, self.user, self.workplace, {q.case_number: q.target})   # RF1: as pasted
        except AuthError as e:
            QMessageBox.warning(self, U.TITLE, str(e))
            return
        except storage.Errors:
            QMessageBox.information(self, U.TITLE, DB_AWAY)
            return
        done = q.case_number
        self.queues.pop(self.index)
        self.index = min(self.index, len(self.queues) - 1)
        self._show()
        nxt = f" Sledeći: {self.queue.case_number} – pritisnite „Kopiraj sledeću” kada ga otvorite u BIRPIS-u." \
            if self.queue else " Svi slučajevi su uneti."
        self.status.setText(f"Slučaj {done} je označen kao unet u BIRPIS.{nxt}")

    def release(self):
        """Takes BRPIS's text off the clipboard when the panel closes or the program quits: Windows would otherwise
        ask for it while the program is shutting down."""
        if self._mime is not None:
            self._mime, self.offered = None, None
            try:
                if self.clipboard.mimeData() is not None and self.clipboard.mimeData().hasFormat("text/plain"):
                    self.clipboard.clear()
            except RuntimeError:                       # already gone
                pass

    def closeEvent(self, event):                       # noqa: N802 (Qt)
        self.release()
        super().closeEvent(event)

    # ------------------------------------------------------------------ the buttons
    def skip(self):
        q = self.queue
        if q:
            q.skip()
            self.offered = None
            self._show()

    def undo(self, index: int | None = None):
        q = self.queue
        if q and q.done and (index is None or 0 <= index < len(q.done)):
            s = q.undo(index)
            self.offered = None
            self._show()
            self.status.setText(f"Vraćeno na vrh liste: {s.label()}.")
