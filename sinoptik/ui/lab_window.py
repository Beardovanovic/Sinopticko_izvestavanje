"""The laboratory environment (v0.34): the board of a laboratory.

Three columns, as the laboratory asked for them: Naručene (yellow cards), U radu (white) and Završeni
preanalitički procesi (green). A card moves from left to right: „Preuzmi” → „Završeno i predato”. The board
reloads by itself, so a new order appears without anyone signing in again.

Material sent to a laboratory outside the hospital (v0.38) has its own two buttons on the same board: „Poslato…”
moves the card to „U radu”, where it waits for the answer (after the cards that are in work, in its own tint), and
„Rezultat stigao…” moves it to the finished ones with the result in short.

A laboratory PC is shared, so the board never hides behind a lock screen: after AUTO_LOCK_MINUTES without
activity it stays visible and keeps reloading, but its buttons work only after someone signs in again
(„Prijava” – also the way for the next technician to work under his own name).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from html import escape as esc
from pathlib import Path

from PySide6.QtCore import QDate, QEvent, QObject, Qt, QTime, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDateEdit, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox,
                               QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu,
                               QMessageBox, QPlainTextEdit, QPushButton,
                               QRadioButton, QScrollArea, QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem,
                               QTimeEdit, QToolBar, QToolButton, QVBoxLayout, QWidget)

from .. import __version__
from .. import cyto_bench as CB
from .. import errorhook
from .. import hitno as H
from .. import lab as L
from .. import storage
from .. import supplies as SUP                 # L7: stock of every consumable
from ..auth import AUTO_LOCK_MINUTES, User, ui_visible
from . import hitno as hitno_ui
from . import appfilter
from . import dbguard
from . import theme
from .wrap_toolbar import WrapToolBar
from . import lockguard
from .auth_dialogs import ChangePasswordDialog, LoginDialog

REFRESH_MS = 20_000
DB_AWAY = "Baza trenutno nije dostupna, pa izmena nije sačuvana. Pokušajte ponovo za nekoliko trenutaka."
LOCKED = "Tabla je zaključana posle neaktivnosti. Kartice se i dalje osvežavaju, a za rad se prijavite."
# v0.55: the board's card colours and its other colours are in theme.py (light and dark)
COLUMNS = (("ordered", "Naručene", "Nema naručenih analiza."),
           ("working", "U radu", "Nijedna kartica nije u radu."),
           ("done", "Završeni preanalitički procesi", "Nema završenih za izabrani dan."))


class PlainDialog(QDialog):
    """A dialog in which Enter presses a button only when that button has the focus (the button then handles
    the key itself). Qt gives every dialog a default button, so Enter in a search field would press it – and
    mark an antibody as unavailable, open another case, or start an import before the preview was read."""

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            e.accept()                           # reached the dialog: no button had the focus
            return
        super().keyPressEvent(e)


def guarded(parent, title: str, fn, *args, **kw) -> tuple[bool, object]:
    """Runs a change in the register for a dialog: (True, its result), or (False, None) after the user was told
    why not – the register refused it, or the database is away for a moment (another computer is writing, the
    share dropped)."""
    try:
        return True, fn(*args, **kw)
    except L.LabError as e:
        QMessageBox.warning(parent, title, str(e))
    except storage.Errors:
        QMessageBox.information(parent, title, DB_AWAY)
    return False, None


class _Activity(QObject):
    """Time of the last key or mouse press anywhere in the program (for the board's lock)."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.Wheel):
            self.window.last_activity = datetime.now()
        return False


class OrderCard(QFrame):
    """One order on the board. What is on it follows the column it is in."""

    def __init__(self, order: dict, board: "LabWindow"):
        super().__init__()
        self.order = order
        self.setObjectName("labCard")
        state = order["status"]
        sendout = order["kind"] == "sendout"         # material for an outside laboratory: its own two steps
        self.setProperty("state", "sent" if sendout and state == "working" else state)
        self.setProperty("hitno", H.is_on(order) and state in L.OPEN)    # schema 21: the open urgent card is red
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(3)

        top = QHBoxLayout()
        if H.is_on(order):                           # schema 21: the red mark (a finished card keeps it, not red)
            top.addWidget(hitno_ui.badge())
        external = order.get("external")             # Spoljašnji materijal: material from another institution
        head = order.get("pathologist") or ((external or {}).get("sender") or "Spoljašnji materijal"
                                            if order["kind"] == "external" else "Citološki uzorak"
                                            if order["kind"] == CB.ORDER_KIND else "patolog nije upisan")
        top.addWidget(QLabel(f"<b>{esc(head)}</b>"), 1)
        tag = QLabel(L.LABS.get(order["lab"], order["lab"]))      # shown when the board shows both laboratories
        tag.setObjectName("labTag")
        tag.setVisible(board.scope not in L.LABS)
        top.addWidget(tag)
        lay.addLayout(top)

        row = QHBoxLayout()
        number = QLabel(esc(order["case_number"]))
        number.setObjectName("labNumber")
        number.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.addWidget(number)
        if order.get("organ"):
            row.addWidget(QLabel(esc(order["organ"])))
        row.addStretch(1)
        if order.get("num"):                         # a range case: the number the block is from (schema 22)
            row.addWidget(QLabel(f"Broj: <b>{esc(order['num'])}</b>"))
        if order.get("block") and not external:     # external: the marks are on their own line below
            row.addWidget(QLabel(f"{CB.block_word(order.get('lab'))}: <b>{esc(order['block'])}</b>"))
        lay.addLayout(row)
        patient = QLabel(f"ID pacijenta: <b>{esc(order['patient_id'])}</b>" if order.get("patient_id")
                         else "ID pacijenta nije upisan")
        patient.setObjectName("labPatient")
        patient.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if order.get("patient_id") or not external:   # external material often has no patient ID of ours
            lay.addWidget(patient)

        text = esc(L.analysis_text(order, antibodies=False))
        if order["kind"] == "antibodies":
            abs_ = order.get("antibodies") or []
            text = (f"<b>{text}</b> ({len(abs_)}): "
                    + ", ".join(f"{a['n']}.&nbsp;{esc(a['name'])}" for a in abs_))
        else:
            text = f"<b>{text}</b>"
        analysis = QLabel(text)
        analysis.setWordWrap(True)
        lay.addWidget(analysis)
        if order.get("expired"):                    # sent with an antibody past the date of its lot
            expired = QLabel(f"<b>{esc(L.expired_line(order))}</b>")
            expired.setObjectName("labExpired")
            expired.setWordWrap(True)
            lay.addWidget(expired)
        if order.get("lot_warn"):                   # L2: stained with a lot that is not verified (put on by reload)
            from . import lot_checks as lot_ui
            lot_ui.card_line(lay, order)

        if external:
            from .. import external as X
            got = QLabel(f"Primljeno: <b>{esc(X.received_text(external))}</b>"
                         + (f" ({esc(X.marks_text(external))})" if X.marks_text(external) else ""))
            got.setObjectName("labExternal")
            got.setWordWrap(True)
            lay.addWidget(got)

        if order.get("paper"):                      # v0.60.1: entered by the laboratory from a paper Uputnica
            paper = QLabel(esc(L.paper_line(order)))
            paper.setObjectName("labPaper")
            paper.setWordWrap(True)
            lay.addWidget(paper)

        if sendout:
            where = (f"Odredište: <b>{esc(order['dest'])}</b>" if order.get("dest")
                     else "Odredište se upisuje pri slanju")
            out = QLabel(f"Šalje se: <b>{esc(L.MATERIAL.get(order.get('material') or '', '?'))}</b> · {where}")
            out.setWordWrap(True)
            lay.addWidget(out)
        printed = " · odštampano" if order.get("printed_at") else ""
        came = "Primljeno" if order["kind"] == CB.ORDER_KIND else "Naručeno"       # the cytology bench receives
        lay.addWidget(QLabel(f"{came}: {L.fmt_dt(order.get('ordered_at'))}{printed}"))
        if sendout:
            if order.get("sent_on"):
                lay.addWidget(QLabel(f"Poslato: <b>{L.fmt_date(order['sent_on'])}</b> · "
                                     f"{esc(order.get('taken_name') or '?')}"))
        elif state != "ordered":
            lay.addWidget(QLabel(f"Preuzeo: {esc(order.get('taken_name') or '?')}, {L.fmt_dt(order.get('taken_at'))}"))
        if sendout and state == "working":
            wait = QLabel("Čeka se rezultat")
            wait.setObjectName("labTag")
            lay.addWidget(wait)
        elif sendout and state == "done":
            lay.addWidget(QLabel(f"<b>Rezultat stigao:</b> {L.fmt_date(order.get('result_on'))} · upisao: "
                                 f"{esc(order.get('done_name') or '?')}"))
            if order.get("corrected_at"):             # the pathologist may have taken the earlier text already
                lay.addWidget(QLabel(f"Ispravljeno: {L.fmt_date(order['corrected_at'])} · "
                                     f"{esc(order.get('corrected_name') or '?')}"))
            result = QLabel(esc(order.get("result") or "").replace("\n", "<br>"))
            result.setTextFormat(Qt.RichText)
            result.setWordWrap(True)
            result.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lay.addWidget(result)
        elif state == "working":
            eta = L.eta_text(order)
            e = QLabel(f"Predviđeno: {esc(eta)}" if eta else "Predviđeno vreme nije upisano")
            e.setObjectName("labEta")
            e.setProperty("missing", not eta)
            lay.addWidget(e)
        elif state == "done":
            lay.addWidget(QLabel(f"<b>Završio i predao:</b> {esc(order.get('done_name') or '?')}, "
                                 f"{L.fmt_dt(order.get('done_at'))}"))
        elif state == "impossible":
            w = QLabel(f"<b>Nije moguće:</b> {esc(order.get('reason') or '')} "
                       f"({esc(order.get('closed_name') or '?')}, {L.fmt_dt(order.get('closed_at'))})")
            w.setWordWrap(True)
            lay.addWidget(w)
        if order["kind"] == "antibodies" and state in ("working", "done") and ui_visible(board.user, "lab_usage"):
            from ..ab_usage import AREA_SHORT, area_of            # Potrošnja antitela: how much of each slide
            marked = [f"{a['name']} {AREA_SHORT[area_of(a)]}" for a in order.get("antibodies") or ()
                      if area_of(a) != "1"]
            if marked:
                ar = QLabel("Površina: " + esc(", ".join(marked)) + " · ostalo cela pločica")
                ar.setObjectName("labStaining")
                ar.setWordWrap(True)
                lay.addWidget(ar)
        if L.staining_text(order):                  # v0.49: which antibodies went into staining
            ticks = QLabel(esc(L.staining_text(order)))
            ticks.setObjectName("labStaining")
            ticks.setToolTip("\n".join(f"{a['n']}. {a['name']}: " + (f"na bojenju ({a.get('staining_name') or '?'}, "
                                                                     f"{L.fmt_dt(a['staining_at'])})"
                                                                     if a.get("staining_at") else "nije započeto")
                                        for a in order["antibodies"]))
            lay.addWidget(ticks)
        if order["kind"] in ("antibodies", "plain") and state in ("working", "done"):   # 3a/3b: a control failed
            from .. import ihc_runs                  # order["qc"]: put on by the board's reload
            runs_ = order.get("qc") or {}
            names = {a["n"]: a["name"] for a in order.get("antibodies") or ()}
            if order["kind"] == "plain":             # 3b: a Histolab special stain is one slide, line 0
                names = {ihc_runs.STAIN_LINE: L.analysis_text(order, antibodies=False)}
            again = [names[n] for n, st in sorted(runs_.items()) if st == ihc_runs.FAILED and n in names]
            going = [names[n] for n, st in sorted(runs_.items()) if st == ihc_runs.REPEATING and n in names]
            if again or going:
                qc = QLabel(" · ".join(([f"Ponoviti: {esc(', '.join(again))} (kontrola nije prošla)"] if again else [])
                                       + ([f"Ponavlja se: {esc(', '.join(going))}"] if going else [])))
                qc.setObjectName("labStaining")
                qc.setWordWrap(True)
                qc.setToolTip("Kontrole bojenja… na traci table")
                lay.addWidget(qc)
        if order["kind"] == "antibodies" and state in ("working", "done"):     # v0.47: internal to the laboratory
            stainer = L.stainer_text(order)
            if stainer or state == "working":
                st = QLabel(f"Stainer: <b>{esc(stainer)}</b>" if stainer else "Stainer nije upisan")
                st.setObjectName("labStainer")
                st.setWordWrap(True)
                lay.addWidget(st)

        self.buttons: dict[str, QPushButton | QToolButton] = {}
        if state == "done" and order["kind"] == "antibodies" and ui_visible(board.user, "lab_usage"):
            brow = QHBoxLayout()
            brow.setContentsMargins(0, 4, 0, 0)
            b = QPushButton("Površina…")
            b.setToolTip("Koliko pločice pokriva tkivo (1/3, 2/3, cela) – za potrošnju antitela")
            b.clicked.connect(lambda _=False: board.edit_areas(order["id"], order))
            b.setEnabled(board.can_act)
            self.buttons["areas"] = b
            brow.addWidget(b)
            brow.addStretch(1)
            lay.addLayout(brow)
        if state in ("ordered", "working") or (sendout and state == "done"):
            brow = QHBoxLayout()
            brow.setContentsMargins(0, 4, 0, 0)

            def button(key, text, slot, tip=""):
                b = QPushButton(text)
                b.setToolTip(tip)
                b.clicked.connect(lambda _=False: slot(order["id"], order))     # the order as this card shows it
                b.setEnabled(board.can_act)
                self.buttons[key] = b
                brow.addWidget(b)
                return b

            if hitno_ui.may_switch(board.db.lab, board.user, order):  # a pathologist or the administrator
                switch = (H.UNSET_TEXT if H.is_on(order) else H.SET_TEXT, board.switch_hitno)
            else:
                switch = None

            def more_menu(*actions):
                actions = tuple(a for a in (*actions, switch) if a)
                if not actions:
                    return
                more = QToolButton(text="Još ▾")
                menu = QMenu(more)
                for text, slot in actions:
                    menu.addAction(text, lambda slot=slot: slot(order["id"], order))
                more.setMenu(menu)
                more.setPopupMode(QToolButton.InstantPopup)
                more.setEnabled(board.can_act)
                self.buttons["more"] = more
                brow.addWidget(more)
            back, cannot = ("Vrati u naručene", board.give_back), ("Nije moguće…", board.impossible)
            if sendout and state == "ordered":
                button("sent", "Poslato…", board.send_out,
                       "Materijal je poslat: upisujete datum i odredište, a kartica prelazi u „U radu”")
                brow.addStretch(1)
                more_menu(cannot)
            elif sendout and state == "working":
                button("result", "Rezultat stigao…", board.result_arrived,
                       "Upisujete datum i rezultat ukratko – patolog ga vidi na slučaju")
                brow.addStretch(1)
                more_menu(back, cannot)
            elif sendout:
                button("correct", "Ispravi rezultat…", board.correct_result, "Ako su rezultat ili datum pogrešno upisani")
                brow.addStretch(1)
            elif state == "ordered":
                button("take", "Preuzmi", board.take, "Kartica prelazi u „U radu” sa vašim imenom i vremenom")
                brow.addStretch(1)
                if order.get("paper") and L.may_cancel(board.user, order):     # v0.60.1: entered wrongly
                    more_menu(("Otkaži (pogrešno upisano)…", board.cancel_paper))
                else:
                    more_menu()
            else:
                button("finish", "Završeno i predato", board.finish,
                       "Kartica prelazi u završene sa vašim imenom i vremenom predaje patologu")
                button("eta", "Predviđeno vreme…", board.edit_eta, "Kada se očekuje završetak – patolog to vidi")
                if order["kind"] == "antibodies" and ui_visible(board.user, "lab_staining"):
                    button("staining", "Na bojenju…", board.edit_staining,
                           "Štiklirajte antitela koja su otišla na bojenje – patolog to vidi u izveštaju")
                if order["kind"] == "antibodies" and ui_visible(board.user, "lab_stainer"):
                    button("stainer", "Stainer…", board.edit_stainer,
                           "Na kom stainer aparatu se radi – za celu narudžbenicu ili posebno za pojedina antitela")
                brow.addStretch(1)
                more_menu(back, cannot)
            lay.addLayout(brow)
        from . import nonconformance as nc_ui         # L5: „Neusaglašenost…” on the card (ui/nonconformance.py)
        nc_ui.attach_card(self, board)

    def set_can_act(self, on: bool) -> None:
        for b in self.buttons.values():
            b.setEnabled(on)


class Column(QWidget):
    def __init__(self, key: str, title: str, empty: str):
        super().__init__()
        self.key, self.title, self.empty = key, title, empty
        self.cards: list[OrderCard] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 0, 4, 0)
        self.head = QLabel(title)
        self.head.setObjectName("labColumn")
        lay.addWidget(self.head)
        self.extra = QHBoxLayout()               # the filter of the finished column
        lay.addLayout(self.extra)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.StyledPanel)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lay.addWidget(self.area, 1)
        inner = QWidget()
        self.lay = QVBoxLayout(inner)            # the cards, then the note, then the stretch
        self.lay.setContentsMargins(6, 6, 6, 6)
        self.lay.setSpacing(8)
        self.note = QLabel(empty)                # „no cards”, or „not all the cards are shown”
        self.note.setObjectName("labEmpty")
        self.note.setWordWrap(True)
        self.lay.addWidget(self.note)
        self.lay.addStretch(1)
        self.area.setWidget(inner)
        self._scope = None                       # the board's scope the cards were made for

    def set_orders(self, orders: list[dict], board, suffix: str = "", total: int | None = None,
                   empty: str | None = None, more: str = "") -> None:
        """Shows these orders. A card whose order did not change stays as it is: on a busy day a column holds
        hundreds of cards, and every change anywhere in the register would otherwise build them all again.
        total: how many there are when not all are shown; more: the note that says so."""
        old = {c.order["id"]: c for c in self.cards} if board.scope == self._scope else {}
        gone = [] if old else list(self.cards)   # another scope: the laboratory's tag on the cards changes
        self._scope = board.scope
        cards, fresh = [], False
        for o in orders:
            c = old.pop(o["id"], None)
            if c is not None and c.order != o:
                gone.append(c)
                c = None
            if c is None:
                c, fresh = OrderCard(o, board), True
            else:
                c.set_can_act(board.can_act)
            cards.append(c)
        gone += old.values()
        if fresh or gone or [c.order["id"] for c in cards] != [c.order["id"] for c in self.cards]:
            for c in self.cards:
                self.lay.removeWidget(c)
            for c in gone:
                c.setParent(None)
                c.deleteLater()
            for i, c in enumerate(cards):
                self.lay.insertWidget(i, c)
        self.cards = cards
        self.note.setText(more if orders else (empty or self.empty))
        self.note.setVisible(not orders or bool(more))
        title = CB.COLUMN_TITLES.get(self.key, self.title) if board.scope == CB.LAB else self.title
        self.head.setText(f"{title}{suffix} ({len(orders) if total is None else total})")


class EtaDialog(QDialog):
    """Predicted end. Immunohistochemistry: in which round (tura) of which day; everything else: today or
    tomorrow, with the time beside it."""

    def __init__(self, order: dict, last: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Predviđeno vreme završetka")
        self.order, self.result_values = order, None
        today = date.today()
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"<b>{esc(order['case_number'])}</b> · {esc(L.analysis_text(order, antibodies=False))}"
                             + (f" · {L.place_text(order, esc)}" if L.place_text(order) else "")))
        self.ihc = order["kind"] == "antibodies"
        if self.ihc:
            form = QFormLayout()
            self.round = QComboBox()
            self.round.setEditable(True)
            self.round.addItems(["1", "2", "3", "4"])
            self.round.setCurrentText(order.get("eta_round") or last.get("round") or "1")
            day = order.get("eta_date") or last.get("day") or ""
            if not day or day < today.isoformat():
                day = today.isoformat()
            self.day = QDateEdit(QDate.fromString(day, Qt.ISODate))
            self.day.setCalendarPopup(True)
            self.day.setDisplayFormat("dd.MM.yyyy.")
            self.day.setMinimumDate(QDate.fromString(today.isoformat(), Qt.ISODate))
            form.addRow("Tura:", self.round)
            form.addRow("Datum:", self.day)
            lay.addLayout(form)
        else:
            tomorrow = (today + timedelta(days=1)).isoformat()
            nxt = (datetime.now() + timedelta(hours=1)).replace(minute=0)
            t_today = QTime(nxt.hour, 0) if nxt.date() == today else QTime(23, 59)
            t_tomorrow = QTime.fromString(last.get("time_tomorrow") or "09:00", "HH:mm")
            is_tomorrow = order.get("eta_date") == tomorrow
            if order.get("eta_time"):
                saved = QTime.fromString(order["eta_time"], "HH:mm")
                if is_tomorrow:
                    t_tomorrow = saved
                elif order.get("eta_date") == today.isoformat():
                    t_today = saved
            self.r_today, self.r_tomorrow = QRadioButton("Danas u"), QRadioButton("Sutra u")
            self.t_today, self.t_tomorrow = QTimeEdit(t_today), QTimeEdit(t_tomorrow)
            for radio, edit in ((self.r_today, self.t_today), (self.r_tomorrow, self.t_tomorrow)):
                edit.setDisplayFormat("HH:mm")
                row = QHBoxLayout()
                row.addWidget(radio)
                row.addWidget(edit)
                row.addStretch(1)
                lay.addLayout(row)
                radio.toggled.connect(edit.setEnabled)
                edit.setEnabled(False)
            (self.r_tomorrow if is_tomorrow or (not order.get("eta_date") and last.get("tomorrow")) else
             self.r_today).setChecked(True)
        bb = QDialogButtonBox()
        ok = bb.addButton("Sačuvaj", QDialogButtonBox.AcceptRole)
        ok.setDefault(True)
        self.none_btn = bb.addButton("Bez predviđenog vremena", QDialogButtonBox.ResetRole)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        self.none_btn.clicked.connect(self._none)
        lay.addWidget(bb)

    def values(self) -> dict:
        if self.ihc:
            return {"round_": self.round.currentText().strip(), "day": self.day.date().toString(Qt.ISODate), "time": ""}
        tomorrow = self.r_tomorrow.isChecked()
        day = date.today() + timedelta(days=1 if tomorrow else 0)
        return {"round_": "", "day": day.isoformat(),
                "time": (self.t_tomorrow if tomorrow else self.t_today).time().toString("HH:mm")}

    def _ok(self):
        self.result_values = self.values()
        self.accept()

    def _none(self):
        self.result_values = {"round_": "", "day": "", "time": ""}
        self.accept()


def _sendout_head(order: dict) -> str:
    """The send-out a dialog is about, in one line."""
    return (f"<b>{esc(order['case_number'])}</b> · {esc(L.analysis_text(order))}"
            + (f" · {L.place_text(order, esc)}" if L.place_text(order) else "")
            + f" · šalje se: {esc(L.MATERIAL.get(order.get('material') or '', '?'))}")


def _day_edit(day: str, first: str | None = None) -> QDateEdit:
    """A day that is today or earlier (never later), not before `first`. Today is the register's day."""
    today = QDate.fromString(L.today(), Qt.ISODate)
    e = QDateEdit(QDate.fromString(day, Qt.ISODate) if day else today)
    e.setCalendarPopup(True)
    e.setDisplayFormat("dd.MM.yyyy.")
    e.setMaximumDate(today)
    if first:
        e.setMinimumDate(QDate.fromString(first, Qt.ISODate))
    return e


class SentDialog(QDialog):
    """„Poslato”: the day the material left (today, or an earlier day) and where it went. The doctor may have
    left the destination to the laboratory; it has to be written now."""

    def __init__(self, order: dict, destinations: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Poslato u spoljnu laboratoriju")
        lay = QVBoxLayout(self)
        head = QLabel(_sendout_head(order))
        head.setWordWrap(True)
        lay.addWidget(head)
        form = QFormLayout()
        self.day = _day_edit("")
        self.dest = QComboBox()
        self.dest.setEditable(True)
        self.dest.setMinimumWidth(380)
        self.dest.addItems(destinations)
        self.dest.setCurrentText(order.get("dest") or "")
        self.dest.lineEdit().setMaxLength(L.MAX_SENDOUT_TEXT)
        self.dest.lineEdit().setPlaceholderText("ustanova ili laboratorija kojoj se šalje")
        self.dest.editTextChanged.connect(lambda _t: self.note.setText(""))
        form.addRow("Datum slanja:", self.day)
        form.addRow("Odredište:", self.dest)
        lay.addLayout(form)
        self.note = QLabel("" if order.get("dest") else "Lekar nije upisao odredište – upišite ga ili izaberite sa "
                                                        "spiska.")
        self.note.setObjectName("hint")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        bb = QDialogButtonBox()
        ok = bb.addButton("Sačuvaj", QDialogButtonBox.AcceptRole)
        ok.setDefault(True)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def values(self) -> dict:
        return {"day": self.day.date().toString(Qt.ISODate), "dest": self.dest.currentText()}

    def _ok(self):
        if not self.dest.currentText().strip():
            self.note.setText("Upišite kome se materijal šalje.")
            self.dest.setFocus()
            return
        self.accept()


class ResultDialog(QDialog):
    """„Rezultat stigao”: the day the answer of the outside laboratory came and the result in short. With
    correcting=True it changes a result that is already written (a typing mistake)."""

    def __init__(self, order: dict, parent=None, correcting: bool = False):
        super().__init__(parent)
        self.setWindowTitle("Ispravka rezultata spoljne laboratorije" if correcting
                            else "Rezultat spoljne laboratorije")
        self.resize(560, 320)
        lay = QVBoxLayout(self)
        head = QLabel(_sendout_head(order) + f"<br>Poslato: {L.fmt_date(order.get('sent_on'))}"
                      + (f" – {esc(order['dest'])}" if order.get("dest") else ""))
        head.setWordWrap(True)
        lay.addWidget(head)
        form = QFormLayout()
        self.day = _day_edit(order.get("result_on") or "" if correcting else "", order.get("sent_on"))
        form.addRow("Rezultat stigao:", self.day)
        lay.addLayout(form)
        lay.addWidget(QLabel("Rezultat (ukratko):"))
        self.text = QPlainTextEdit(order.get("result") or "" if correcting else "")
        self.text.setTabChangesFocus(True)
        self.text.setPlaceholderText("npr. EGFR: nije detektovana mutacija")
        self.text.textChanged.connect(self._count)
        lay.addWidget(self.text, 1)
        self.note = QLabel()
        self.note.setObjectName("hint")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        bb = QDialogButtonBox()
        ok = bb.addButton("Sačuvaj", QDialogButtonBox.AcceptRole)
        ok.setDefault(True)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._count()

    def values(self) -> dict:
        return {"day": self.day.date().toString(Qt.ISODate), "result": self.text.toPlainText()}

    def _count(self):
        n = len(self.text.toPlainText().strip())
        self.note.setText(f"Patolog vidi rezultat na slučaju i može da ga prenese u nalaz. Znakova: {n} od najviše "
                          f"{L.MAX_RESULT}.")

    def _ok(self):
        if not self.text.toPlainText().strip():
            self.note.setText("Upišite rezultat koji je stigao.")
            self.text.setFocus()
            return
        self.accept()


class SendoutListsDialog(PlainDialog):
    """„Spoljne laboratorije”: the two lists a laboratory keeps for its send-outs – where material usually goes
    and what is usually asked for. The doctors choose from them or type something else."""
    LISTS = (("dest", "Odredišta", "Novo odredište", "Ustanova ili laboratorija kojoj se materijal šalje:"),
             ("request", "Tražene analize", "Nova tražena analiza", "Analiza koja se traži od spoljne laboratorije:"))

    def __init__(self, db, user, lab: str = "", parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Spoljne laboratorije")
        self.resize(720, 440)
        lay = QVBoxLayout(self)
        labs = tuple(k for k in L.user_labs(user) if k in L.BOTH)     # the cytology bench sends nothing out
        top = QHBoxLayout()
        self.lab = QComboBox()
        for k in labs:
            self.lab.addItem(L.LABS[k], k)
        if lab in labs:
            self.lab.setCurrentIndex(self.lab.findData(lab))
        self.lab.setEnabled(len(labs) > 1)
        self.lab.currentIndexChanged.connect(lambda _i: self.refresh())
        top.addWidget(QLabel("Spiskovi laboratorije:"))
        top.addWidget(self.lab)
        top.addStretch(1)
        lay.addLayout(top)
        cols = QHBoxLayout()
        self.lists: dict[str, QListWidget] = {}
        self.remove_btns: dict[str, QPushButton] = {}
        for kind, title, _new, _ask in self.LISTS:
            box = QVBoxLayout()
            box.addWidget(QLabel(f"<b>{title}</b>"))
            view = QListWidget()
            view.itemSelectionChanged.connect(self._selection)
            box.addWidget(view, 1)
            row = QHBoxLayout()
            add = QPushButton("Dodaj…")
            add.clicked.connect(lambda _=False, k=kind: self.add(k))
            remove = QPushButton("Ukloni sa spiska")
            remove.clicked.connect(lambda _=False, k=kind: self.remove(k))
            row.addWidget(add)
            row.addWidget(remove)
            row.addStretch(1)
            box.addLayout(row)
            cols.addLayout(box, 1)
            self.lists[kind], self.remove_btns[kind] = view, remove
        lay.addLayout(cols, 1)
        hint = QLabel("Lekar pri naručivanju bira sa ovih spiskova ili upisuje nešto drugo; ono što sam upiše ostaje "
                      "samo na toj narudžbenici. Uklanjanje sa spiska ne menja ranije narudžbenice.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        row = QHBoxLayout()
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.refresh()

    def refresh(self):
        ok, items = guarded(self, self.windowTitle(), self.db.lab.sendout_items, self.lab.currentData())
        if not ok:
            return
        for kind, view in self.lists.items():
            view.clear()
            for i in items:
                if i["kind"] == kind:
                    it = QListWidgetItem(i["name"])
                    it.setData(Qt.UserRole, i["id"])
                    view.addItem(it)
        self._selection()

    def _selection(self):
        for kind, view in self.lists.items():
            self.remove_btns[kind].setEnabled(view.currentItem() is not None and bool(view.selectedItems()))

    def add(self, kind: str):
        _k, _title, new, ask = next(x for x in self.LISTS if x[0] == kind)
        text, ok = QInputDialog.getText(self, new, ask)
        if ok and text.strip():
            guarded(self, self.windowTitle(), self.db.lab.add_sendout_item, self.lab.currentData(), kind, text,
                    self.user)
            self.refresh()

    def remove(self, kind: str):
        it = self.lists[kind].currentItem()
        if it is not None and self.lists[kind].selectedItems():
            guarded(self, self.windowTitle(), self.db.lab.remove_sendout_item, it.data(Qt.UserRole), self.user)
            self.refresh()


class StainerDialog(QDialog):
    """„Stainer” (v0.49; „Bojer” until v0.48): on which stainer an IHC order in work is done. One for the whole
    order; an antibody line done on another stainer (the order was split across machines) gets its own."""
    SAME = "kao narudžbenica"

    def __init__(self, order: dict, stainers: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Stainer")
        self.order = order
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"<b>{esc(order['case_number'])}</b> · {esc(L.analysis_text(order, antibodies=False))}"
                             + (f" · {L.place_text(order, esc)}" if L.place_text(order) else "")))
        # the active stainers, and the one already written down even if it was taken off the list meanwhile
        choices = [(d["id"], d["name"] + (f" ({d['model']})" if d.get("model") else "")) for d in stainers]
        have = {i for i, _ in choices}
        for i, name in [(order.get("stainer_id"), order.get("stainer_name"))] + \
                [(a.get("stainer_id"), a.get("stainer_name")) for a in order["antibodies"]]:
            if i and i not in have:
                choices.append((i, f"{name} (uklonjen sa spiska)"))
                have.add(i)
        form = QFormLayout()
        self.main = QComboBox()
        self.main.addItem("— nije upisan —", None)
        for i, text in choices:
            self.main.addItem(text, i)
        self.main.setCurrentIndex(max(0, self.main.findData(order.get("stainer_id"))))
        form.addRow("Stainer za celu narudžbenicu:", self.main)
        lay.addLayout(form)
        self.lines: dict[int, QComboBox] = {}
        abs_ = order["antibodies"]
        if len(abs_) > 1:
            box = QGroupBox("Antitela rađena na drugom stainer aparatu")
            inner = QWidget()
            grid = QFormLayout(inner)
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.NoFrame)
            area.setWidget(inner)
            area.setMinimumHeight(min(320, 34 * len(abs_) + 10))
            outer = QVBoxLayout(box)
            outer.addWidget(area)
            for a in abs_:
                c = QComboBox()
                c.addItem(self.SAME, None)
                for i, text in choices:
                    c.addItem(text, i)
                c.setCurrentIndex(max(0, c.findData(a.get("stainer_id"))) if a.get("stainer_id") else 0)
                grid.addRow(f"{a['n']}. {a['name']}:", c)
                self.lines[a["n"]] = c
            lay.addWidget(box)
        hint = QLabel("Stainer je podatak laboratorije: vidi se na kartici i u evidenciji, a ne ide u izveštaj ni na "
                      "odštampanu narudžbenicu. Može da se menja dok je kartica u radu; nije obavezan za "
                      "„Završeno i predato”.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        bb = QDialogButtonBox()
        ok = bb.addButton("Sačuvaj", QDialogButtonBox.AcceptRole)
        ok.setDefault(True)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def values(self) -> dict:
        return {"stainer_id": self.main.currentData(),
                "lines": {n: c.currentData() for n, c in self.lines.items()}}


class StainingDialog(QDialog):
    """„Na bojenju” (v0.49): one tick per antibody of an IHC order in work – ticked = it went into staining, and
    the pathologist's report shows that antibody as „U procesu IHC bojenja”."""

    def __init__(self, order: dict, parent=None, areas: bool = False):
        super().__init__(parent)
        self.setWindowTitle("Na bojenju")
        self.area_boxes: dict[int, QComboBox] = {}     # Potrošnja antitela: 1/3 · 2/3 · cela pločica
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"<b>{esc(order['case_number'])}</b>"
                             + (f" · {L.place_text(order, esc)}" if L.place_text(order) else "")))
        self.all = QCheckBox("Sva antitela")
        lay.addWidget(self.all)
        inner = QWidget()
        box = QVBoxLayout(inner)
        box.setContentsMargins(12, 0, 0, 0)
        self.ticks: dict[int, QCheckBox] = {}
        for a in order["antibodies"]:
            c = QCheckBox(f"{a['n']}. {a['name']}")
            c.setChecked(bool(a.get("staining_at")))
            if a.get("staining_at"):
                c.setToolTip(f"{a.get('staining_name') or '?'}, {L.fmt_dt(a['staining_at'])}")
            c.toggled.connect(self._one)
            if areas:
                from .ab_usage import area_box
                line = QHBoxLayout()
                line.addWidget(c, 1)
                self.area_boxes[a["n"]] = area_box(a)
                line.addWidget(self.area_boxes[a["n"]])
                box.addLayout(line)
            else:
                box.addWidget(c)
            if order.get("lot_lines", {}).get(a["n"]):     # L2: the lot in use is not verified (never blocks)
                from . import lot_checks as lot_ui
                lot_ui.staining_line(box, order["lot_lines"][a["n"]])
            self.ticks[a["n"]] = c
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setWidget(inner)
        area.setMinimumHeight(min(360, 28 * len(self.ticks) + 10))
        lay.addWidget(area, 1)
        self._one()
        self.all.clicked.connect(self._all)
        hint = QLabel("Štiklirano antitelo patolog vidi u izveštaju kao „U procesu IHC bojenja”. Kvačica može da se "
                      "skine dok je kartica u radu; nije potrebna za „Završeno i predato”.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        bb = QDialogButtonBox()
        ok = bb.addButton("Sačuvaj", QDialogButtonBox.AcceptRole)
        ok.setDefault(True)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _one(self, *_):
        self.all.blockSignals(True)
        self.all.setChecked(bool(self.ticks) and all(c.isChecked() for c in self.ticks.values()))
        self.all.blockSignals(False)

    def _all(self, on: bool):
        for c in self.ticks.values():
            c.setChecked(on)

    def values(self) -> dict:
        return {"lines": {n: c.isChecked() for n, c in self.ticks.items()}}

    def areas(self) -> dict:
        """{n: "1/3" | "2/3" | "1"} of the lines (empty without the marks)."""
        return {n: b.currentData() for n, b in self.area_boxes.items()}


class DevicesDialog(PlainDialog):
    """„Aparati”: the stainers an IHC order is done on, and the other devices of the laboratories."""

    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Aparati laboratorije")
        self.resize(820, 420)
        lay = QVBoxLayout(self)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Naziv", "Vrsta", "Model / serijski broj", "Napomena", "Na spisku"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        for c in (0, 1, 2, 4):
            self.table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._selection)
        self.table.itemDoubleClicked.connect(lambda _it: self.edit())
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        add = QPushButton("Novi aparat…")
        add.clicked.connect(self.add)
        self.edit_btn = QPushButton("Izmeni…")
        self.edit_btn.clicked.connect(self.edit)
        self.toggle_btn = QPushButton("Ukloni sa spiska")
        self.toggle_btn.clicked.connect(self.toggle)
        for b in (add, self.edit_btn, self.toggle_btn):
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        hint = QLabel("Stainer aparati se biraju na karticama imunohistohemije u radu. Aparat na kome je rađena neka "
                      "narudžbenica se ne briše nego samo uklanja sa spiska, pa ranije narudžbenice i dalje "
                      "pokazuju na čemu su rađene.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self._rows: list[dict] = []
        self.refresh()

    def refresh(self):
        ok, rows = guarded(self, self.windowTitle(), self.db.lab.devices, active_only=False)
        if not ok:
            return
        self._rows = rows
        self.table.setRowCount(len(rows))
        for i, d in enumerate(rows):
            for j, v in enumerate((d["name"], L.DEVICE_KINDS.get(d["kind"], d["kind"]), d.get("model") or "",
                                   d.get("note") or "", "da" if d["active"] else "ne")):
                it = QTableWidgetItem(v)
                if not d["active"]:
                    theme.set_item_tone(it, "inactive")
                self.table.setItem(i, j, it)
        self._selection()

    def _selected(self) -> dict | None:
        r = self.table.currentRow()
        return self._rows[r] if 0 <= r < len(self._rows) and self.table.selectedItems() else None

    def _selection(self):
        d = self._selected()
        self.edit_btn.setEnabled(d is not None)
        self.toggle_btn.setEnabled(d is not None)
        self.toggle_btn.setText("Vrati na spisak" if d and not d["active"] else "Ukloni sa spiska")

    def _form(self, d: dict | None = None, title: str = "Novi aparat"):
        dlg = DeviceDialog(d, title, self)
        while dlg.exec():
            v = dlg.values()
            fn = (lambda: self.db.lab.add_device(user=self.user, **v)) if d is None else \
                (lambda: self.db.lab.edit_device(d["id"], user=self.user, **v))
            if guarded(self, title, fn)[0]:
                break
        self.refresh()

    def add(self):
        self._form()

    def edit(self):
        d = self._selected()
        if d:
            self._form(d, "Izmena aparata")

    def toggle(self):
        d = self._selected()
        if not d:
            return
        if d["active"]:
            guarded(self, self.windowTitle(), self.db.lab.remove_device, d["id"], self.user)
        else:
            guarded(self, self.windowTitle(), self.db.lab.set_device_active, d["id"], True, self.user)
        self.refresh()


class DeviceDialog(QDialog):
    def __init__(self, device: dict | None = None, title: str = "Novi aparat", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        d = device or {}
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(d.get("name") or "")
        self.name.setMinimumWidth(360)
        self.name.setMaxLength(L.MAX_DEVICE_TEXT)
        self.kind = QComboBox()
        for k, text in L.DEVICE_KINDS.items():
            self.kind.addItem(text, k)
        self.kind.setCurrentIndex(max(0, self.kind.findData(d.get("kind") or "stainer")))
        self.model = QLineEdit(d.get("model") or "")
        self.model.setMaxLength(L.MAX_DEVICE_TEXT)
        self.note = QLineEdit(d.get("note") or "")
        self.note.setMaxLength(L.MAX_DEVICE_NOTE)
        form.addRow("Naziv:", self.name)
        form.addRow("Vrsta:", self.kind)
        form.addRow("Model / serijski broj:", self.model)
        form.addRow("Napomena:", self.note)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def values(self) -> dict:
        return {"name": self.name.text(), "kind": self.kind.currentData(), "model": self.model.text(),
                "note": self.note.text()}


class ServicesDialog(PlainDialog):
    """„Analize”: what the laboratories offer to the doctors; a laboratory adds analyses for itself."""

    def __init__(self, db, user, current_lab: str = "", parent=None):
        super().__init__(parent)
        self.db, self.user, self.current_lab = db, user, current_lab
        self.setWindowTitle("Analize koje laboratorije nude lekarima")
        self.resize(760, 420)
        lay = QVBoxLayout(self)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Analiza", "Laboratorija", "Lekar upisuje", "U ponudi",
                                              "Kontrola bojenja"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for c in (1, 2, 3, 4):
            self.table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._selection)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        add = QPushButton("Nova analiza…")
        add.clicked.connect(self.add)
        self.toggle_btn = QPushButton("Ukloni iz ponude")
        self.toggle_btn.clicked.connect(self.toggle)
        # 3b: which Histolab special stains get a control slide – the administrator decides, for every PC
        self.control_btn = QPushButton("Isključi kontrolu bojenja")
        self.control_btn.setToolTip("Specijalno bojenje Histolaba: da li uz njega ide kontrolna pločica (Kontrole "
                                    "bojenja…)")
        self.control_btn.clicked.connect(self.toggle_control)
        self.control_btn.setVisible(user is None or user.role == "admin")
        row.addWidget(add)
        row.addWidget(self.toggle_btn)
        row.addWidget(self.control_btn)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self._rows: list[dict] = []
        self.refresh()

    def refresh(self):
        ok, rows = guarded(self, self.windowTitle(), self.db.lab.services, active_only=False)
        if not ok:
            return
        from .. import ihc_runs
        self._rows = rows
        ok, off = guarded(self, self.windowTitle(), ihc_runs.stains_off, self.db.conn)
        off = off if ok else set()
        self.table.setRowCount(len(self._rows))
        for i, s in enumerate(self._rows):
            s["stain"] = ihc_runs.is_stain(s)
            s["control"] = s["stain"] and s["id"] not in off
            for j, v in enumerate((s["name"], L.LABS.get(s["lab"], s["lab"]), L.KINDS.get(s["kind"], s["kind"]),
                                   "da" if s["active"] else "ne",
                                   ("da" if s["control"] else "ne") if s["stain"] else "")):
                it = QTableWidgetItem(v)
                if not s["active"]:
                    theme.set_item_tone(it, "inactive")
                self.table.setItem(i, j, it)
        self._selection()

    def _selected(self) -> dict | None:
        r = self.table.currentRow()
        return self._rows[r] if 0 <= r < len(self._rows) else None

    def _selection(self):
        s = self._selected()
        mine = bool(s) and s["lab"] in L.user_labs(self.user)
        self.toggle_btn.setEnabled(mine)
        self.toggle_btn.setText("Vrati u ponudu" if s and not s["active"] else "Ukloni iz ponude")
        self.toggle_btn.setToolTip("" if mine or not s else "Ovu analizu radi druga laboratorija.")
        self.control_btn.setEnabled(bool(s) and s.get("stain", False))
        self.control_btn.setText("Uključi kontrolu bojenja" if s and s.get("stain") and not s.get("control")
                                 else "Isključi kontrolu bojenja")

    def add(self):
        d = NewServiceDialog(L.user_labs(self.user), self.current_lab, self)
        while d.exec():
            if guarded(self, self.windowTitle(), self.db.lab.add_service, d.name.text(), d.kind.currentData(),
                       d.lab.currentData(), user=self.user)[0]:
                break
        self.refresh()

    def toggle(self):
        s = self._selected()
        if not s:
            return
        guarded(self, self.windowTitle(), self.db.lab.set_service_active, s["id"], not s["active"], self.user)
        self.refresh()

    def toggle_control(self):
        """3b: the administrator switches a special stain's control slide on or off."""
        from .. import ihc_runs
        s = self._selected()
        if not s or not s.get("stain"):
            return
        row = self.table.currentRow()
        try:
            ihc_runs.set_stain_control(self.db.conn, s["id"], not s["control"], self.user)
        except ihc_runs.RunError as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
        except storage.Errors:
            QMessageBox.information(self, self.windowTitle(), DB_AWAY)
        self.refresh()
        self.table.selectRow(row)


class NewServiceDialog(QDialog):
    def __init__(self, labs: tuple, current: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Nova analiza")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setMinimumWidth(380)
        self.lab = QComboBox()
        for k in labs:
            self.lab.addItem(L.LABS[k], k)
        if current in labs:
            self.lab.setCurrentIndex(self.lab.findData(current))
        self.kind = QComboBox()
        self.kind.addItem("broj kalupa", "plain")
        self.kind.addItem("broj kalupa i broj nivoa", "levels")
        self.kind.addItem("broj slučaja čija se rezerva traži", "reserve")
        form.addRow("Naziv analize:", self.name)
        form.addRow("Radi je i dobija kartice:", self.lab)
        form.addRow("Lekar uz nju upisuje:", self.kind)
        lay.addLayout(form)
        hint = QLabel("Analiza se odmah pojavljuje u meniju „Dodatna obrada materijala” kod lekara, uz ime "
                      "laboratorije, i njene kartice vidi samo ta laboratorija. Analizu koju rade obe laboratorije "
                      "dodajte posebno za svaku. Ako u nazivu stoji „n nivoa” ili „nnnn/yy”, na kartici se "
                      "zamenjuje onim što lekar upiše.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        lay.addWidget(hint)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class AntibodiesDialog(PlainDialog):
    """„Antitela”: the list the doctors choose from, and the stock of the reagents behind it (v0.38) – klon,
    proizvođač, the lot in use and its rok trajanja. An antibody whose reagents are used up is switched to „nije
    trenutno dostupno” – the doctors then see it greyed; one that is „pri kraju” can still be ordered and the
    doctors see the mark. A lot whose date has passed counts as not available until a new lot is entered."""
    COLUMNS = ("Antitelo", "Stanje", "Klon", "Proizvođač", "Lot", "Rok trajanja")

    def __init__(self, db, user, parent=None, alerts_only: bool = False):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Antitela")
        self.resize(940, 600)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.filter = QLineEdit(placeholderText="Traži antitelo…")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._fill)
        self.count = QLabel()
        top.addWidget(self.filter, 1)
        top.addWidget(self.count)
        lay.addLayout(top)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(list(self.COLUMNS))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for j in range(1, len(self.COLUMNS)):
            self.table.horizontalHeader().setSectionResizeMode(j, QHeaderView.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.itemSelectionChanged.connect(self._selection)
        self.table.itemDoubleClicked.connect(lambda _item: self.edit_details())
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.b_on = QPushButton("Dostupno")
        self.b_on.clicked.connect(lambda: self._stock("ok"))
        self.b_low = QPushButton("Pri kraju")
        self.b_low.setToolTip("Reagensa ima još malo: lekari mogu da naruče antitelo i vide oznaku „pri kraju”")
        self.b_low.clicked.connect(lambda: self._stock("low"))
        self.b_off = QPushButton("Nije trenutno dostupno")
        self.b_off.setToolTip("Reagensi su potrošeni: lekari antitelo vide sivo i ne mogu da ga naruče")
        self.b_off.clicked.connect(lambda: self._stock("out"))
        self.b_details = QPushButton("Podaci i lot…")
        self.b_details.setToolTip("Klon, proizvođač, lot u upotrebi i rok trajanja izabranog antitela "
                                  "(i dvoklik na red)")
        self.b_details.clicked.connect(self.edit_details)
        for b in (self.b_on, self.b_low, self.b_off, self.b_details):
            row.addWidget(b)
        row.addStretch(1)
        self.only_alerts = QCheckBox("Samo upozorenja")
        self.only_alerts.setToolTip("Samo antitela na koja treba obratiti pažnju: istekao rok, rok ističe u narednih "
                                    f"{L.EXPIRY_WARNING_DAYS} dana, pri kraju, nije trenutno dostupno")
        self.only_alerts.setChecked(alerts_only)
        self.only_alerts.toggled.connect(self._fill)
        row.addWidget(self.only_alerts)
        self.show_removed = QCheckBox("Prikaži uklonjena")
        self.show_removed.toggled.connect(self.refresh)
        row.addWidget(self.show_removed)
        lay.addLayout(row)
        row = QHBoxLayout()
        for text, slot, tip in (
                ("Novo antitelo…", self.add, "Upišite jedno antitelo"),
                ("Dodaj više…", self.add_many, "Upišite ili nalepite spisak, jedno antitelo u redu"),
                ("Uvezi iz fajla…", self.import_file, "Spisak iz tekstualnog fajla (.txt, .csv) ili iz Excela (.xlsx) – "
                                                      "i klon, proizvođač, lot i rok trajanja, ako ih fajl ima")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        self.b_rename = QPushButton("Preimenuj…")
        self.b_rename.clicked.connect(self.rename)
        self.b_remove = QPushButton("Ukloni sa spiska")
        self.b_remove.clicked.connect(self.remove)
        row.addWidget(self.b_rename)
        row.addWidget(self.b_remove)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self._all: list[dict] = []
        self.refresh()

    def refresh(self, *_):
        ok, rows = guarded(self, self.windowTitle(), self.db.lab.antibodies,
                           active_only=not self.show_removed.isChecked())
        if ok:
            self._all = rows
        self._fill()

    @staticmethod
    def _needs_look(a: dict, day: str) -> bool:
        """An antibody of the list that „Samo upozorenja” shows."""
        left = L.days_left(a, day)
        return bool(a["active"]) and (L.stored_stock(a) != "ok" or (left is not None and left <= L.EXPIRY_WARNING_DAYS))

    def _fill(self, *_):
        q = self.filter.text().strip().casefold()
        day = L.today()
        alerts = self.only_alerts.isChecked()
        self._rows = [a for a in self._all
                      if q in a["name"].casefold() and (not alerts or self._needs_look(a, day))]
        self.table.setRowCount(len(self._rows))
        for i, a in enumerate(self._rows):
            state, left = L.stock_state(a, day), L.days_left(a, day)
            cells = (a["name"], L.stock_text(a, day), a.get("clone") or "", a.get("maker") or "",
                     a.get("lot") or "", L.expiry_text(a, day))
            for j, v in enumerate(cells):
                it = QTableWidgetItem(v)
                if not a["active"]:
                    theme.set_item_tone(it, "inactive")
                elif state in ("out", "expired"):              # cannot be ordered / ordered only with a notice
                    theme.set_item_tone(it, "alarm")
                elif (state == "low" and j < 2) or (j == 5 and left is not None and left <= L.EXPIRY_WARNING_DAYS):
                    theme.set_item_tone(it, "expired")
                self.table.setItem(i, j, it)
        on_list = [a for a in self._all if a["active"]]
        found = L.alerts_of(on_list, day)
        self.count.setText(
            f"Na spisku: {len(on_list)} · trenutno nedostupno: {len(found['out'])}"
            + "".join(f" · {label}: {len(found[key])}" for key, label in (
                ("low", "pri kraju"), ("expired", "istekao rok"),
                ("soon", f"rok ističe u narednih {L.EXPIRY_WARNING_DAYS} dana")) if found[key]))
        self._selection()

    def _selected(self) -> list[dict]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self._rows[r] for r in rows if 0 <= r < len(self._rows)]

    def _selection(self):
        sel = self._selected()
        active = [a for a in sel if a["active"]]
        for state, button in (("ok", self.b_on), ("low", self.b_low), ("out", self.b_off)):
            button.setEnabled(any(L.stored_stock(a) != state for a in active))
        self.b_details.setEnabled(len(sel) == 1 and bool(active))
        self.b_rename.setEnabled(len(sel) == 1)
        self.b_remove.setEnabled(bool(sel))
        self.b_remove.setText("Vrati na spisak" if sel and not any(a["active"] for a in sel) else "Ukloni sa spiska")

    def _do(self, fn, *args) -> bool:
        return guarded(self, self.windowTitle(), fn, *args)[0]

    def _stock(self, state: str):
        """dostupno · pri kraju · nije trenutno dostupno, for every selected antibody of the list."""
        for a in self._selected():
            if a["active"] and L.stored_stock(a) != state and not self._do(self.db.lab.set_stock, a["id"], state,
                                                                           self.user):
                break
        self.refresh()

    def edit_details(self):
        sel = self._selected()
        if len(sel) != 1 or not sel[0]["active"]:
            return
        AntibodyDetailsDialog(self.db, self.user, sel[0], self).exec()
        self.refresh()

    def add(self):
        name, ok = QInputDialog.getText(self, "Novo antitelo", "Naziv antitela:")
        if ok and name.strip():
            self._do(self.db.lab.add_antibody, name, self.user)
            self.refresh()

    def add_many(self):
        text, ok = QInputDialog.getMultiLineText(
            self, "Dodaj više antitela",
            "Nalepite ili upišite spisak – jedno antitelo u redu, ili sva u jednom redu razdvojena zarezima:")
        if not ok or not text.strip():
            return
        done, result = guarded(self, self.windowTitle(), self.db.lab.add_antibodies, text, self.user)
        if not done:
            return
        added, skipped = result
        self.refresh()

        def listed(title: str, names: list[str]) -> str:
            return f"\n{title} ({len(names)}): {', '.join(names[:30])}{' …' if len(names) > 30 else ''}" if names else ""
        long = [n for n in skipped if len(n) > L.MAX_NAME]
        QMessageBox.information(
            self, self.windowTitle(), f"Dodato: {len(added)}."
            + listed("Već na spisku", [n for n in skipped if len(n) <= L.MAX_NAME])
            + listed(f"Predugačak naziv (više od {L.MAX_NAME} znakova), nije dodato", [n[:40] + "…" for n in long]))

    def import_file(self, path: str | None = None):
        """The list from a text file or from Excel: shows what the file holds before anything is added or
        changed."""
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self, "Uvezi spisak antitela", "",
                "Spisak antitela (*.txt *.csv *.tsv *.xlsx *.xlsm *.xls);;Svi fajlovi (*)")
        if not path:
            return
        done, tables = guarded(self, self.windowTitle(), L.read_tables, path)
        if not done:
            return
        try:
            d = ImportAntibodiesDialog(self.db, Path(path).name, tables, self)
        except storage.Errors:
            QMessageBox.information(self, self.windowTitle(), DB_AWAY)
            return
        if not d.exec():
            return
        done, result = guarded(self, self.windowTitle(), self.db.lab.import_antibodies, d.items(), self.user)
        if not done:
            return
        self.refresh()
        QMessageBox.information(
            self, self.windowTitle(), f"Dodato na spisak: {len(result['added'])}."
            + (f"\nIzmenjeni podaci (klon, proizvođač, lot ili rok trajanja): {len(result['updated'])}."
               if result["updated"] else "")
            + (f"\nPreskočeno (već na spisku ili predugačak naziv): {len(result['skipped'])}."
               if result["skipped"] else ""))

    def rename(self):
        sel = self._selected()
        if len(sel) != 1:
            return
        name, ok = QInputDialog.getText(self, "Preimenuj antitelo", "Naziv antitela:", text=sel[0]["name"])
        if ok and name.strip() and name.strip() != sel[0]["name"]:
            self._do(self.db.lab.rename_antibody, sel[0]["id"], name, self.user)
            self.refresh()

    def remove(self):
        sel = self._selected()
        if not sel:
            return
        back = not any(a["active"] for a in sel)
        if not back and QMessageBox.question(
                self, self.windowTitle(),
                f"Ukloniti sa spiska: {', '.join(a['name'] for a in sel[:20])}{' …' if len(sel) > 20 else ''}?\n"
                "Lekari ih više neće videti. Stare narudžbenice ostaju kakve jesu. Za potrošene reagense koristite "
                "„Nije trenutno dostupno”.") != QMessageBox.Yes:
            return
        for a in sel:
            if bool(a["active"]) != back and not self._do(self.db.lab.set_antibody_active, a["id"], back, self.user):
                break
        self.refresh()


class AntibodyDetailsDialog(PlainDialog):
    """Klon, proizvođač, the lot in use and its rok trajanja of one antibody, and its stock state. Everything is
    optional: an antibody without a date never expires. One lot per antibody – a new one replaces the old one
    after a question; the old one stays in the laboratory's log and on the orders that were finished with it."""

    def __init__(self, db, user, antibody: dict, parent=None):
        super().__init__(parent)
        self.db, self.user, self.antibody = db, user, dict(antibody)
        self.setWindowTitle("Podaci i lot")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Antitelo: <b>{esc(antibody['name'])}</b>"))
        form = QFormLayout()
        self.clone = QLineEdit(antibody.get("clone") or "")
        self.maker = QLineEdit(antibody.get("maker") or "")
        self.lot = QLineEdit(antibody.get("lot") or "")
        for w in (self.clone, self.maker, self.lot):
            w.setMaxLength(L.MAX_DETAIL)
        self.expires = QLineEdit(L.fmt_date(antibody.get("expires")))
        self.expires.setPlaceholderText("npr. 31.03.2027. ili 03/2027 – prazno: bez roka")
        self.expires_note = QLabel()
        self.expires_note.setObjectName("hint")
        self.expires_note.setWordWrap(True)
        self.state = QComboBox()
        for key in ("ok", "low", "out"):
            self.state.addItem(L.STOCK[key], key)
        self.state.setCurrentIndex(self.state.findData(L.stored_stock(antibody)))
        form.addRow("Klon:", self.clone)
        form.addRow("Proizvođač:", self.maker)
        form.addRow("Lot u upotrebi:", self.lot)
        form.addRow("Rok trajanja:", self.expires)
        form.addRow("", self.expires_note)
        form.addRow("Stanje:", self.state)
        lay.addLayout(form)
        self.hint = QLabel()
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        bb = QDialogButtonBox()
        self.ok = bb.addButton("Sačuvaj", QDialogButtonBox.AcceptRole)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.expires.textChanged.connect(self._note)
        self.lot.textChanged.connect(self._note)
        self.state.currentIndexChanged.connect(self._note)
        self._note()

    def _lot(self) -> str:
        return " ".join(self.lot.text().split())

    def _note(self, *_):
        """Says what the typed date means before anything is saved."""
        try:
            iso = L.parse_date(self.expires.text())
        except L.LabError:
            self.expires_note.setText("Datum nije prepoznat. Upišite ga kao dan.mesec.godina, npr. 31.03.2027.")
        else:
            left = L.days_left({"expires": iso}) if iso else None
            self.expires_note.setText(
                "Bez roka trajanja: antitelo ne ističe." if left is None else
                f"Rok je istekao {L.fmt_date(iso)} Lekari mogu da naruče antitelo uz upozorenje, a narudžbenica nosi "
                "oznaku „Istekao rok”."
                if left < 0 else f"Ističe danas, {L.fmt_date(iso)}" if left == 0 else
                f"Ističe {L.expiry_text({'expires': iso})}")
        new_lot = bool(self._lot()) and self._lot() != (self.antibody.get("lot") or "")
        self.hint.setText("Stanje je i dalje „nije trenutno dostupno”. Ako je novi lot stigao, izaberite „dostupno”."
                          if new_lot and self.state.currentData() == "out" else "")
        self.hint.setVisible(bool(self.hint.text()))

    def save(self):
        old, lot = self.antibody, self._lot()
        try:
            expires = L.parse_date(self.expires.text())
        except L.LabError as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
            self.expires.setFocus()
            return
        if old.get("lot") and lot != old["lot"]:               # one lot per antibody: the new one replaces it

            def described(lot_: str, date_: str | None) -> str:
                return lot_ + (f" (rok {L.fmt_date(date_).rstrip('.')})" if date_ else "")
            if QMessageBox.question(
                    self, self.windowTitle(),
                    f"Antitelo „{old['name']}” ima upisan lot {described(old['lot'], old.get('expires'))}.\n"
                    + (f"Zameniti ga lotom {described(lot, expires)}?" if lot else "Obrisati lot?")
                    + "\n\nStari lot ostaje u dnevniku laboratorije i na narudžbenicama koje su njime završene."
                    ) != QMessageBox.Yes:
                return
        state = self.state.currentData()
        try:
            self.db.lab.set_antibody_details(
                old["id"], self.user, clone=self.clone.text(), maker=self.maker.text(), lot=lot,
                expires=expires or "", state=state if state != L.stored_stock(old) else None, seen=old)
        except L.LabConflict as e:                             # a colleague changed it meanwhile: show the list again
            QMessageBox.information(self, self.windowTitle(), str(e))
            self.reject()
            return
        except L.LabError as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
            return
        except storage.Errors:
            QMessageBox.information(self, self.windowTitle(), DB_AWAY)
            return
        self.accept()


class ImportAntibodiesDialog(PlainDialog):
    """The preview of an import: which sheet and column of the file hold the names, how many rows at the top are
    titles, which columns hold klon, proizvođač, lot and rok trajanja (v0.38), and what the import would do.
    Nothing is added or changed before the user sees the list."""
    STATES = {"new": "novo", "listed": "već na spisku", "removed": "vraća se na spisak",
              "long": "predugačak naziv – preskače se"}
    UPDATE = "menja podatke"                     # already on the list, and the file gives other data for it
    DETAILS = (("clone", "Klon"), ("maker", "Proizvođač"), ("lot", "Lot"), ("expires", "Rok trajanja"))
    ALL = -1                                     # „svi listovi”

    def __init__(self, db, file_name: str, tables: list, parent=None):
        super().__init__(parent)
        if tables and isinstance(tables[0], list):          # the rows of a single list
            tables = [{"name": "", "rows": tables}]
        self.db, self.tables = db, tables
        self._names: list[tuple[str, str]] = []
        self._checked: list[dict] = []
        self._hand: dict[str, int | None] = {}              # detail columns the user picked himself
        self.setWindowTitle("Uvoz spiska antitela")
        self.resize(780, 700)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Fajl: <b>{esc(file_name)}</b>"))
        form = QFormLayout()
        self.sheet = QComboBox()
        for i, t in enumerate(tables):
            count = len(L.names_from(t["rows"], *L.guess_import(t["rows"])))
            self.sheet.addItem(f"{t['name'] or 'spisak'} ({count})", i)
        if len(tables) > 1:
            self.sheet.addItem("svi listovi", self.ALL)
        self.sheet.setCurrentIndex(L.best_table(tables))
        self.column = QComboBox()
        self.skip = QSpinBox()
        self.skip.setRange(0, 50)
        self.skip.setToolTip("Naslov spiska i naslovi kolona stoje iznad naziva i ne uvoze se")
        self.commas = QCheckBox("U jednom polju je više naziva razdvojenih zarezima")
        self.column_label, self.skip_label = QLabel("Nazivi antitela su u:"), QLabel("Naslovnih redova na vrhu:")
        if len(tables) > 1:
            form.addRow("List u fajlu:", self.sheet)
        form.addRow(self.column_label, self.column)
        form.addRow(self.skip_label, self.skip)
        form.addRow("", self.commas)
        lay.addLayout(form)
        self.details_box = QGroupBox("Podaci o reagensu u fajlu")
        grid = QGridLayout(self.details_box)
        self.detail: dict[str, QComboBox] = {}
        for n, (field, label) in enumerate(self.DETAILS):
            combo = QComboBox()
            combo.currentIndexChanged.connect(lambda _i, f=field: self._picked(f))
            self.detail[field] = combo
            grid.addWidget(QLabel(label + ":"), n // 2, 2 * (n % 2))
            grid.addWidget(combo, n // 2, 2 * (n % 2) + 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        note = QLabel("Antitelo koje je već na spisku dobija podatke iz fajla („menja podatke”). Prazna polja u "
                      "fajlu ništa ne menjaju.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        grid.addWidget(note, 2, 0, 1, 4)
        lay.addWidget(self.details_box)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setObjectName("hint")
        lay.addWidget(self.hint)
        self.table = QTableWidget(0, 2 + len(self.DETAILS))
        self.table.setHorizontalHeaderLabels(["Antitelo", "Šta će biti", *(label for _f, label in self.DETAILS)])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for j in range(1, self.table.columnCount()):
            self.table.horizontalHeader().setSectionResizeMode(j, QHeaderView.ResizeToContents)
        self.table.verticalHeader().hide()
        lay.addWidget(self.table, 1)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        bb = QDialogButtonBox()
        self.ok = bb.addButton("Dodaj", QDialogButtonBox.AcceptRole)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.sheet.currentIndexChanged.connect(self._sheet_changed)
        self.column.currentIndexChanged.connect(self._columns_changed)
        self.skip.valueChanged.connect(self._columns_changed)
        self.commas.toggled.connect(self._fill)
        self._sheet_changed()

    def _rows(self) -> list | None:
        """The rows of the chosen sheet; None when all the sheets are imported."""
        i = self.sheet.currentData()
        return None if i == self.ALL else self.tables[i if i is not None else 0]["rows"]

    def _sheet_changed(self, *_):
        """Another sheet: its columns, and the title rows as they look in it."""
        rows = self._rows()
        for w in (self.column, self.skip):
            w.blockSignals(True)
        self.column.clear()
        cols = L.text_columns(rows) if rows is not None else []
        column, skip = L.guess_import(rows) if rows is not None else (None, 0)
        for c in cols:
            self.column.addItem(f"kolona {c['letter']} – {c['first'][:30]} ({c['count']})", c["index"])
        if len(cols) > 1:
            self.column.addItem("sve kolone", None)
        self.column.setCurrentIndex(max(0, self.column.findData(column)))
        self.skip.setValue(skip)
        for w in (self.column, self.skip):
            w.blockSignals(False)
        for w in (self.column_label, self.column):
            w.setVisible(len(cols) > 1)
        for w in (self.skip_label, self.skip):
            w.setVisible(rows is not None and len(rows) > 1)
        parts = []
        if len(self.tables) > 1:
            parts.append("Fajl ima više listova. Uvozi se izabrani list, ili svi ako izaberete „svi listovi” – tada "
                         "se kolona sa nazivima i naslovni redovi određuju sami, za svaki list posebno.")
        if len(cols) > 1:
            parts.append("List ima više kolona sa tekstom. Izaberite kolonu u kojoj su nazivi antitela, ili „sve "
                         "kolone” ako su nazivi raspoređeni po celoj tabeli.")
        self.hint.setText(" ".join(parts))
        self.hint.setVisible(bool(parts))
        self._hand = {}
        self._columns_changed()

    def _columns_changed(self, *_):
        """Another column of names or another number of title rows: the columns that may hold klon, proizvođač,
        lot and rok trajanja, with those chosen that the titles of the header row point at. A column the user
        picked himself stays picked."""
        rows, column = self._rows(), self.column.currentData()
        cols = ([c for c in L.data_columns(rows, self.skip.value()) if c["index"] != column]
                if rows is not None and column is not None else [])
        guess = L.guess_details(rows, self.skip.value(), column) if cols else {}
        for field, combo in self.detail.items():
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("– nema –", None)
            for c in cols:
                combo.addItem(f"kolona {c['letter']} – {c['title'][:30]}", c["index"])
            want = self._hand[field] if field in self._hand else guess.get(field)
            combo.setCurrentIndex(next((i for i in range(combo.count()) if combo.itemData(i) == want), 0))
            combo.blockSignals(False)
        self._fill()

    def _picked(self, field: str):
        self._hand[field] = self.detail[field].currentData()
        self._fill()

    def _details(self) -> dict[str, int]:
        """{field: column} of the columns that are read with the names. Only one sheet with one column of names
        can carry them: a cell with several names, or names all over the table, has no row of its own."""
        if (self._rows() is None or self.column.currentData() is None or self.commas.isChecked()
                or self.detail["clone"].count() < 2):
            return {}
        return {f: c.currentData() for f, c in self.detail.items() if c.currentData() is not None}

    def _read(self) -> list[str]:
        rows = self._rows()
        commas = self.commas.isChecked()
        if rows is not None:
            return L.names_from(rows, self.column.currentData(), self.skip.value(), commas)
        return [n for t in self.tables for n in L.names_from(t["rows"], *L.guess_import(t["rows"]), commas)]

    def _read_items(self) -> list[dict]:
        details = self._details()
        if details:
            return L.rows_from(self._rows(), self.column.currentData(), self.skip.value(), details)
        return [{"name": n} for n in self._read()]

    def names(self) -> list[str]:
        """The names the user agreed to add – the ones the preview shows as new or returning."""
        return [n for n, state in self._names if state in ("new", "removed")]

    def items(self) -> list[dict]:
        """What the user agreed to – the rows the preview shows as new, returning or „menja podatke”, each with
        the data the file gives for it: the input of Lab.import_antibodies."""
        return [{"name": r["name"], **r["details"]} for r in self._checked
                if r["state"] in ("new", "removed") or (r["state"] == "listed" and r["update"])]

    @staticmethod
    def _cell(row: dict, field: str) -> str:
        """What the file gives for klon, proizvođač, lot or rok trajanja – and what it would replace."""
        def text(v):
            return (L.fmt_date(v) if field == "expires" else v) or ""
        new, was = text(row["details"].get(field)), text(row["was"].get(field))
        return new + (f" (bilo: {was})" if new and was else "")

    def _fill(self, *_):
        """The preview. While the dialog is being opened a store error goes to the caller (it says that nothing
        was saved); afterwards (a changed column or option) the ordinary message is shown here (C8b)."""
        if not self.isVisible():
            return self._fill_now()
        try:
            return self._fill_now()
        except dbguard.errors() as e:
            dbguard._log(e, "baza nije dostupna (uvoz antitela)")
            dbguard.tell(self, None, dbguard.AWAY)
            return None

    def _fill_now(self):
        items = self._read_items()
        self.commas.setVisible(self.commas.isChecked() or any("," in i["name"] for i in items))
        self.details_box.setVisible(self._rows() is not None and self.column.currentData() is not None
                                    and not self.commas.isChecked() and self.detail["clone"].count() > 1)
        details = self._details()
        checked = self._checked = self.db.lab.check_antibody_rows(items)
        self._names = [(r["name"], r["state"]) for r in checked]
        for n, (field, _label) in enumerate(self.DETAILS):
            self.table.setColumnHidden(2 + n, field not in details)
        self.table.setRowCount(len(checked))
        for i, r in enumerate(checked):
            changes = r["state"] == "listed" and r["update"]
            what = (self.UPDATE if changes else self.STATES[r["state"]]) + "".join(f" · {n}" for n in r["notes"])
            cells = [r["name"], what] + [self._cell(r, f) for f, _label in self.DETAILS]
            for j, v in enumerate(cells):
                it = QTableWidgetItem(v)
                if r["state"] not in ("new", "removed") and not changes:
                    theme.set_item_tone(it, "inactive")
                self.table.setItem(i, j, it)
        count = {k: sum(1 for r in checked if r["state"] == k) for k in self.STATES}
        change = sum(1 for r in checked if r["state"] == "listed" and r["update"])
        add = count["new"] + count["removed"]
        self.summary.setText(
            f"U fajlu: {len(checked)} · novih: {count['new']}"
            + (f" · vraća se na spisak: {count['removed']}" if count["removed"] else "")
            + (f" · menja podatke: {change}" if change else "")
            + f" · već na spisku: {count['listed'] - change}"
            + (f" · predugačkih: {count['long']}" if count["long"] else ""))
        self.ok.setText(f"Dodaj {add} i izmeni podatke za {change}" if add and change else
                        f"Izmeni podatke za {change}" if change else
                        f"Dodaj {add} na spisak" if add else "Nema šta da se doda")
        self.ok.setEnabled(bool(add or change))


class CytoReceiptDialog(QDialog):
    """„Prijem citološkog uzorka”: PH broj, odakle, šta i koliko razmaza – the card goes to „Primljeno”."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Prijem citološkog uzorka")
        f = QFormLayout(self)
        self.number = QLineEdit(placeholderText="npr. 1234/26")
        self.patient = QLineEdit(placeholderText="ID pacijenta u bolnici (nije obavezno)")
        self.source = QComboBox()
        for k, v in CB.SOURCES.items():
            self.source.addItem(v, k)
        self.material = QComboBox()
        for k, v in CB.MATERIALS.items():
            self.material.addItem(v, k)
        self.smears = QSpinBox()
        self.smears.setRange(0, CB.MAX_SMEARS)
        self.smears.setValue(1)
        self.order_ref = QLineEdit(placeholderText="npr. NM-12/26 (nije obavezno)")
        self.note = QLineEdit(placeholderText="nije obavezno")
        for w in (self.order_ref, self.note):
            w.setMaxLength(CB.MAX_TEXT)
        self.patient.setMaxLength(CB.MAX_PATIENT_ID)
        f.addRow("PH broj", self.number)
        f.addRow("ID pacijenta", self.patient)
        f.addRow("Odakle", self.source)
        f.addRow("Materijal", self.material)
        f.addRow("Broj razmaza", self.smears)
        f.addRow("Broj uputnice", self.order_ref)
        f.addRow("Napomena", self.note)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        bb.addButton("Primljeno", QDialogButtonBox.AcceptRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def values(self) -> dict:
        return {"number": self.number.text(), "patient_id": self.patient.text(),
                "source": self.source.currentData(), "material": self.material.currentData(),
                "smears": self.smears.value(), "order_ref": self.order_ref.text(), "note": self.note.text()}


class LabWindow(QMainWindow):
    """The board. standalone=True: the program was opened by a laboratory technician (the only window);
    False: the administrator opened the board from the reporting window."""

    def __init__(self, db, user: User | None, standalone: bool = True, parent=None, backups=None):
        super().__init__(parent)
        self.db, self.user, self.standalone, self.backups = db, user, standalone, backups
        self.locked = False
        self.last_activity = datetime.now()
        self._stamp = None
        self._last_eta: dict = {}
        self.scope = "both"
        self.resize(1400, 860)
        self._build()
        self._set_user(user)
        from .. import live
        self._timer = QTimer(self, interval=live.interval_seconds(db) * 1000)    # v0.52: the shared interval
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        if standalone:                       # v0.52: this PC counts as running; the interval follows the Admin
            from . import live as live_ui
            self._live = live_ui.shared(db)
            self._live.set_user(user)
            self._live.changed.connect(self._live_changed)
        if standalone and user is not None:
            self._activity = _Activity(self)
            appfilter.install(self._activity, appfilter.ACTIVITY)   # one filter for the program (finding 5)
            self._idle = QTimer(self, interval=30_000)
            self._idle.timeout.connect(self._check_idle)
            self._idle.start()

    # ------------------------------------------------------------------ UI
    @property
    def can_act(self) -> bool:
        return not self.locked

    def _build(self):
        tb = WrapToolBar("Laboratorija")          # wraps onto a second row instead of »
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.addToolBar(tb)
        self.lab_label = QLabel()
        self.lab_label.setContentsMargins(6, 0, 6, 0)
        tb.addWidget(self.lab_label)
        self.scope_box = QComboBox()
        self.scope_box.activated.connect(self._scope_picked)
        self.a_scope = tb.addWidget(self.scope_box)
        tb.addSeparator()

        def act(text, slot, shortcut=None, tip=""):
            a = QAction(text, self)
            a.triggered.connect(slot)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.setToolTip(tip or text)
            tb.addAction(a)
            return a
        self.a_services = act("Analize…", self.show_services, tip="Analize koje laboratorija nudi lekarima")
        self.a_antibodies = act("Antitela…", lambda: self.show_antibodies(),
                                tip="Spisak antitela i zalihe reagenasa: nova antitela, klon, lot i rok trajanja, "
                                    "dostupno / pri kraju / nije trenutno dostupno")
        self.a_sendouts = act("Spoljne laboratorije…", self.show_sendout_lists,
                              tip="Odredišta i analize koje lekari biraju kada se materijal šalje u spoljnu "
                                  "laboratoriju")
        self.a_paper = act("Nova narudžbenica sa uputnice…", self.show_paper_order, "Ctrl+N",
                           tip="Lekar je naručio na papirnoj uputnici: laboratorija upisuje narudžbenicu sama")
        self.a_usage = act("Potrošnja antitela…", self.show_usage,
                           tip="Koliko se antitela troši (1, 3, 6 i 12 meseci), zaliha, predlozi i izvoz u Excel")
        self.a_controls = act("Kontrole bojenja…", self.show_controls,
                              tip="Ture bojenja i kontrole (Imunolab: ER, PR, HER2 i PD-L1; Histolab: specijalna "
                                  "bojenja i dnevna HE kontrola), pločice za ponavljanje")
        self.a_supplies = act("Zalihe…", self.show_supplies,          # L7: stock of every consumable
                              tip="Zalihe potrošnog materijala: prijem, utrošak, otpis, popis; ispod minimuma i "
                                  "rok trajanja; izvoz i predlog narudžbine u Excel")
        self.a_rfzo = act("RFZO usluge…", self.show_rfzo,
                          tip="RFZO šifre po broju slučaja i ID-u pacijenta za unos u BIRPIS, izvoz u Excel i štampa")
        self.a_devices = act("Aparati…", self.show_devices,
                             tip="Spisak aparata laboratorije: stainer aparati i drugi")
        from . import reagent_rotation as rotation_ui    # L8: „Rotacija reagenasa (n)…”, its counter
        rotation_ui.install(self, tb, after=self.a_devices)
        from . import eqa as eqa_ui                   # L9: „EQA…” with its quiet counter (ui/eqa.py)
        eqa_ui.install(self, tb)
        self.a_lots = act("Verifikacija lotova…", self.show_lot_checks,
                          tip="Novi lot antitela se proverava pre upotrebe: zapis verifikacije i potvrda patologa")
        self.a_gross = act("Makroskopija…", self.show_grossing, "Ctrl+M",
                           tip="Broj slučaja i makroskopski opis (sa diktiranjem i fotografijama), štampa koda "
                               "slučaja – za ostalo slučaj otvara patolog")
        self.a_gross.setVisible(self.standalone)       # v0.43: the technician's own board only
        self.a_external = act("Spoljašnji materijal…", self.show_external,
                              tip="Prijem parafinskih kalupa i pločica iz drugih ustanova i predaja Histolabu")
        from . import nonconformance as nc_ui         # L5: „Neusaglašenosti…” (the Administrator: open count)
        nc_ui.install_board(self, tb)
        self.duty_counter = None                     # v0.63: „Fotografije bez slučaja: N” on the Makroskop
        if self.standalone:                          # the technician's own board only
            from . import photo_duty
            self.duty_counter = photo_duty.DutyCounter(self.db, lambda: self.user, self._photo_root, self)
            self.duty_counter.action = tb.addWidget(self.duty_counter)
            self.duty_counter.action.setVisible(False)
        self.a_biopsies = act("Prijem biopsija…", self.show_biopsy_receipt,
                              tip="Biopsije i citologija iz Centra za imidžing dijagnostiku: skenirajte kod uputnice, "
                                  "potvrdite prijem svojom lozinkom")
        self.a_nm = act("Prijem razmaza NM…", self.show_nm_receipt,
                        tip="Razmazi po uputnici Nuklearne medicine (NM-…): skenirajte kod uputnice, upišite broj "
                            "slučaja (PH) i potvrdite prijem svojom lozinkom; kartica ide u „Primljeno” na tabli "
                            "Citologije")
        self.a_cyto = act("Prijem citološkog uzorka…", self.show_cyto_receipt,
                          tip="Citološki uzorci bez uputnice Nuklearne medicine (drugo odeljenje, Centar za imidžing "
                              "dijagnostiku): kartica ide u „Primljeno” na tabli Citologije")
        self.a_orads = act("Prijem O-RADS uzoraka…", self.show_orads_receipt,
                           tip="Biopsija jajnika / adneksa (Histolab) ili tečnost – sadržaj ciste, ascites (Citologija)"
                               " po O-RADS uputnici (GIN-… / IMG-…): upišite broj slučaja (PH) i potvrdite prijem "
                               "svojom lozinkom")
        self.a_lirads = act("Prijem LI-RADS biopsija…", self.show_lirads_receipt,
                            tip="Iglena biopsija jetre po LI-RADS uputnici radiologa (IMG-…): upišite broj slučaja "
                                "(PH) i potvrdite prijem svojom lozinkom")
        from . import chemicals as chem_ui            # L13: „Hemikalije…” with its quiet counter (ui/chemicals.py)
        chem_ui.install(self, tb)
        from . import temp_log as temp_ui               # L4: „Temperature…” and its badge (ui/temp_log.py)
        temp_ui.install(self, tb)
        from . import archive as archive_ui           # „Arhiva kalupa i pločica…” and its overdue counter
        archive_ui.install_board(self, tb)
        from . import track as track_ui               # „Praćenje uzoraka…” and its „nije viđeno” counter
        track_ui.install_board(self, tb)
        self.a_refresh = act("Osveži", lambda: self.reload(force=True), "F5")
        from . import scan_open as scan_open_ui      # P9: a scanned label marks its cards (Ctrl+K)
        scan_open_ui.install(self, "lab")
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        self.user_btn = QToolButton()
        self.user_btn.setPopupMode(QToolButton.InstantPopup)
        umenu = QMenu(self)
        umenu.addAction("Promeni korisnika…", self.sign_in)
        self.a_password = umenu.addAction("Promeni lozinku…", self.change_password)
        umenu.addAction("Zaključaj (Ctrl+L)", self.lock, QKeySequence("Ctrl+L"))
        theme.add_menu(umenu, lambda: self.user)                 # v0.55: Svetla / Tamna / Kao sistem
        umenu.addSeparator()
        umenu.addAction(f"BRPIS {__version__} – Patološki informacioni sistem").setEnabled(False)
        self.user_btn.setMenu(umenu)
        self.a_user = tb.addWidget(self.user_btn)
        self.a_user.setVisible(self.standalone and self.user is not None)

        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(4, 4, 4, 4)
        self.banner = QLabel(LOCKED)
        self.banner.setObjectName("banner")
        self.banner.setProperty("warn", True)
        self.banner.setWordWrap(True)
        self.signin_btn = QPushButton("Prijava")
        self.signin_btn.clicked.connect(self.sign_in)
        brow = QHBoxLayout()
        brow.setContentsMargins(0, 0, 0, 0)
        brow.addWidget(self.banner, 1)
        brow.addWidget(self.signin_btn)
        self.banner_box = QWidget()
        self.banner_box.setLayout(brow)
        self.banner_box.hide()
        outer.addWidget(self.banner_box)
        self.stock_text = ""                     # „Reagensi: 1 istekao, 3 ističu u narednih 30 dana” (Imunolab)
        self.stock_line = QLabel()
        self.stock_line.setObjectName("labStock")
        self.stock_line.setTextInteractionFlags(Qt.LinksAccessibleByMouse | Qt.LinksAccessibleByKeyboard)
        self.stock_line.linkActivated.connect(lambda _href: self.show_antibodies(alerts_only=True))
        self.stock_line.hide()
        outer.addWidget(self.stock_line)
        from . import lot_checks as lot_ui       # L2: „Verifikacija lotova: 2 lota čekaju” (Imunolab)
        self.lot_line = lot_ui.board_line(self, outer)
        cols = QHBoxLayout()
        cols.setSpacing(4)
        self.columns: dict[str, Column] = {}
        for key, title, empty in COLUMNS:
            c = Column(key, title, empty)
            self.columns[key] = c
            cols.addWidget(c, 1)                  # three equal thirds
        outer.addLayout(cols, 1)
        self.setCentralWidget(central)

        # the finished column: today's cards; older ones by day or by PH number
        done = self.columns["done"]
        self.done_day = QDateEdit(QDate.currentDate())
        self.done_day.setCalendarPopup(True)
        self.done_day.setDisplayFormat("dd.MM.yyyy.")
        self.done_day.setToolTip("Dan za koji se prikazuju završene kartice")
        self.done_day.dateChanged.connect(lambda _d: self.reload(force=True))
        self.done_today = QPushButton("Danas")
        self.done_today.clicked.connect(lambda: self.done_day.setDate(QDate.currentDate()))
        self.done_number = QLineEdit(placeholderText="ili PH broj / ID pacijenta")
        self.done_number.setClearButtonEnabled(True)
        self.done_number.setProperty("takesScans", True)     # P9: a scan here fills the filter
        self.done_number.setToolTip("Završene kartice jednog slučaja (PH broj, npr. 1234/26) ili jednog pacijenta "
                                    "(ID pacijenta), bez obzira na dan")
        self._number_timer = QTimer(self, singleShot=True, interval=350)
        self._number_timer.timeout.connect(lambda: self.reload(force=True))
        self.done_number.textChanged.connect(lambda _t: self._number_timer.start())
        done.extra.addWidget(self.done_day)
        done.extra.addWidget(self.done_today)
        done.extra.addWidget(self.done_number, 1)
        self._shown_today = date.today()

    def _set_user(self, user: User | None):
        """Whoever works at the board now: his laboratory, his name on what he takes over and finishes."""
        self.user = user
        if self.standalone and user is not None and theme.started():   # v0.55: the next technician's own look
            theme.apply_for(user)
        labs = L.user_labs(user)
        self.scope_box.blockSignals(True)
        self.scope_box.clear()
        for k in labs:
            self.scope_box.addItem(L.LABS[k], k)
        together = "both" if set(labs) == set(L.BOTH) else L.ALL      # cyto bench: the administrator sees all three
        if len(labs) > 1:
            self.scope_box.addItem("Obe laboratorije" if together == "both" else "Sve laboratorije", together)
        if len(labs) > 1 and self.scope not in labs:
            self.scope = together
        elif len(labs) == 1:
            self.scope = labs[0]
        self.scope_box.setCurrentIndex(max(0, self.scope_box.findData(self.scope)))
        self.scope_box.blockSignals(False)
        self.a_scope.setVisible(len(labs) > 1)
        self.lab_label.setText("Laboratorija:" if len(labs) > 1 else
                               f"<b>{L.LABS[labs[0]] if labs else 'Laboratorija'}</b>")
        catalog = user is None or user.can("lab_catalog")
        self.a_services.setVisible(catalog)
        self.a_antibodies.setVisible(catalog and "imuno" in labs)
        self.a_sendouts.setVisible(catalog and any(k in L.BOTH for k in labs))
        self.a_devices.setVisible(ui_visible(user, "lab_devices") and bool(labs))
        from . import eqa as eqa_ui                   # L9: whoever works here reads the EQA register
        eqa_ui.update_board(self)
        self.a_lots.setVisible(catalog and "imuno" in labs)                 # L2: Imunolab and the Administrator
        self.a_paper.setVisible(ui_visible(user, "lab_paper_order") and bool(labs))
        self.a_usage.setVisible(ui_visible(user, "lab_usage") and "imuno" in labs)
        self.a_controls.setVisible(ui_visible(user, "lab_usage") and bool(labs))   # 3a Imunolab, 3b/3c Histolab
        self.a_supplies.setVisible(SUP.may_book(user) and bool(labs))       # L7
        self.a_rfzo.setVisible(ui_visible(user, "rfzo_sheet"))
        self.a_biopsies.setVisible(ui_visible(user, "imaging_receive"))
        self.a_cyto.setVisible(CB.LAB in labs and (user is None or user.can("lab_work")))
        self.a_nm.setVisible(self.a_cyto.isVisible())        # NM-3: only the cytology bench receives NM smears
        from . import orads_orders as orads_ui         # v0.143.0: the bench that receives the kind (Histolab, Citologija)
        self.a_orads.setVisible(orads_ui.may_receive_any(user) and (self.a_biopsies.isVisible()
                                                                     or self.a_cyto.isVisible()))
        from .. import lirads_orders as LRO            # v0.145.0: the liver biopsy is received at Histolab only
        self.a_lirads.setVisible(self.a_biopsies.isVisible() and LRO.may_receive(user))
        from . import chemicals as chem_ui            # L13: whoever works here reads the chemicals register
        chem_ui.update_board(self)
        from . import archive as archive_ui           # „Arhiva kalupa i pločica…”: files, issues, returns
        archive_ui.update_board(self)
        from . import track as track_ui               # „Praćenje uzoraka…”: scans at each station
        track_ui.update_board(self)
        if user is not None:
            self.user_btn.setText(f"{user.display} · {user.level_label} ▾")
        self.a_gross.setVisible(self.standalone and user is not None and ui_visible(user, "lab_grossing"))
        self.a_external.setVisible(user is not None and ui_visible(user, "external_material"))
        self._release_opened(user)                     # B5: what the board opened goes on, or closes for another
        self.locked = False
        self.banner_box.hide()
        self.last_activity = datetime.now()
        self._title()
        self.reload(force=True)
        if getattr(self, "duty_counter", None) is not None:
            self.duty_counter.refresh()

    def show_cyto_receipt(self):
        """„Prijem citološkog uzorka…”: a sample for the cytology bench (cyto_bench.py)."""
        if not self.can_act:
            return
        d = CytoReceiptDialog(self)
        while d.exec():
            ok, oid = guarded(self, "Citologija", self._cyto_receive, d.values())
            if ok:
                if self.scope not in (CB.LAB, L.ALL) and CB.LAB in L.user_labs(self.user):
                    self.scope = CB.LAB                  # the technician sees the card where it went
                    self.scope_box.setCurrentIndex(max(0, self.scope_box.findData(self.scope)))
                    self._title()
                self.reload(force=True)
                self.statusBar().showMessage(f"Citološki uzorak {d.values()['number']} je primljen.", REFRESH_MS)
                return

    def show_nm_receipt(self):
        """NM-3 „Prijem razmaza NM…”: the smears of an FNA order of Nuklearna medicina (ui/thyroid_orders.py)."""
        if not self.can_act:
            return
        from .thyroid_orders import show_receive
        if show_receive(self, self.db, self.user):
            if self.scope not in (CB.LAB, L.ALL) and CB.LAB in L.user_labs(self.user):
                self.scope = CB.LAB                      # the technician sees the cards where they went
                self.scope_box.setCurrentIndex(max(0, self.scope_box.findData(self.scope)))
                self._title()
            self.reload(force=True)

    def show_orads_receipt(self):
        """v0.143.0 „Prijem O-RADS uzoraka…”: the biopsy at Histolab, the fluid at Citologija (ui/orads_orders.py)."""
        if not self.can_act:
            return
        from .orads_orders import show_receive
        got = show_receive(self, self.db, self.user)
        if got:
            from .. import orads_orders as R
            if any(o.get("kind") == R.FLUID for o in got) and self.scope not in (CB.LAB, L.ALL) \
                    and CB.LAB in L.user_labs(self.user):
                self.scope = CB.LAB                      # the technician sees the fluid's card where it went
                self.scope_box.setCurrentIndex(max(0, self.scope_box.findData(self.scope)))
                self._title()
            self.reload(force=True)

    def show_lirads_receipt(self):
        """v0.145.0 „Prijem LI-RADS biopsija…”: the liver needle biopsy at Histolab (ui/lirads_orders.py)."""
        if not self.can_act:
            return
        from .lirads_orders import show_receive
        if show_receive(self, self.db, self.user):
            self.reload(force=True)

    def _cyto_receive(self, v: dict) -> int:
        try:
            return CB.receive(self.db.conn, self.user, **v)
        except CB.CytoError as e:
            raise L.LabError(str(e)) from None

    def show_biopsy_receipt(self):
        """„Prijem biopsija…”: samples from the Centar za imidžing dijagnostiku (ui/imaging_orders.py)."""
        if not self.can_act:
            return
        from .imaging_orders import show_receive
        show_receive(self, self.db, self.user)

    def _title(self):
        self.setWindowTitle("BRPIS – Laboratorija"
                            + (f" ({L.LABS[self.scope]})" if self.scope in L.LABS else ""))

    def _scope_picked(self, _i=None):
        self.scope = self.scope_box.currentData() or L.ALL
        self._title()
        self.reload(force=True)

    # ------------------------------------------------------------------ the board
    def _tick(self):
        self._check_account()
        self.reload()
        from . import nonconformance as nc_ui         # L5: the open count follows other PCs at every tick
        nc_ui.update_board(self)

    def _live_changed(self, areas):
        """v0.52: the Administrator changed the refresh interval or this PC's workplace."""
        from .. import live
        self._timer.setInterval(self._live.general_s * 1000)    # v0.59.1: read with the counters, no extra read
        if live.LAB in areas:
            self.reload()

    def showEvent(self, e):
        super().showEvent(e)
        if not self._timer.isActive():            # the administrator closed the board and opened it again
            self._timer.start()

    def reload(self, force: bool = False):
        """Reads the three columns again – only when something changed in the register (or the day did)."""
        if not force and QApplication.activeModalWidget() is not None:
            return                                    # a dialog of this board is open: do not move the cards under it
        from . import live as live_ui
        if live_ui.away():                            # L1: the share is away – no read that would hold the board
            self._board_state(away=True)
            return
        try:
            today = date.today()
            if today != self._shown_today:            # midnight: the finished column moves on to the new day
                if self.done_day.date().toString(Qt.ISODate) == self._shown_today.isoformat():
                    self.done_day.blockSignals(True)
                    self.done_day.setDate(QDate.currentDate())
                    self.done_day.blockSignals(False)
                self._shown_today = today
                force = True
            number = self.done_number.text().strip()
            day = self.done_day.date().toString(Qt.ISODate)
            from .. import temp_log
            stamp = (self.db.lab.stamp(), self.scope, day, number, self.locked, temp_log.stamp(self.db.conn),
                     getattr(self.user, "id", None))
            if not force and stamp == self._stamp:
                return
            data = self.db.lab.board(self.scope, done_day=day, done_number=number)
            from .. import ihc_runs                   # 3a: the controls of the runs, on the cards they concern
            qc = ihc_runs.states(self.db.conn, [o["id"] for k in ("working", "done") for o in data[k]
                                                if o["kind"] == "antibodies"
                                                or (o["kind"] == "plain" and o["lab"] == ihc_runs.HISTO)])
            for k in ("working", "done"):
                for o in data[k]:
                    mine = {n: st for (oid, n), st in qc.items() if oid == o["id"]}
                    if mine:
                        o["qc"] = mine
            stock = L.alerts_text(self.db.lab.stock_alerts()) if self._shows_imuno() else ""
            supplies_n = SUP.count(self.db.conn) if self.a_supplies.isVisible() else 0     # L7
            from . import lot_checks as lot_ui       # L2: lines stained with a lot that is not verified
            lot_ui.annotate(self.db.conn, data)
            self._stamp = stamp
        except dbguard.errors() as e:                 # the share is away for a moment: try again at the next tick
            self.statusBar().showMessage(f"Baza trenutno nije dostupna: {e}", REFRESH_MS)
            live_ui.reconnect(self.db)                    # RCN1: the program's one reconnect (B1/L1: off the thread)
            return
        except Exception as e:  # noqa: BLE001 - B1: a fault of the board's code, not the network
            errorhook.log_exception(e, "tabla laboratorije")
            self._board_state(fault=f"{type(e).__name__}: {e}")
            return
        self._board_state()
        from . import temp_log as temp_ui
        temp_ui.update_board(self)                    # L4: „Temperature: N nije upisano”
        self.stock_text = stock
        self.a_supplies.setText(f"Zalihe ({supplies_n})…" if supplies_n else "Zalihe…")     # L7
        self.stock_line.setText(esc(stock) + (' – <a href="#antitela">prikaži</a>' if self.can_act else "")
                                if stock else "")
        self.stock_line.setVisible(bool(stock))
        lot_ui.update_board_line(self)
        self.done_day.setEnabled(not number)
        self.done_today.setEnabled(not number and day != today.isoformat())
        for key, col in self.columns.items():
            shown, total = len(data[key]), data["total"][key]
            suffix, empty, more = "", None, ""
            if key == "done":
                suffix = f" – {number}" if number else "" if day == today.isoformat() else \
                    f" – {self.done_day.date().toString('dd.MM.yyyy.')}"
                if number:
                    empty = f"Nema završenih kartica za „{number}”."
                if total > shown:
                    more = (f"Prikazano je poslednjih {shown} od {total} završenih kartica. Ostale nađite po PH "
                            "broju ili po ID-u pacijenta.")
            elif total > shown:
                more = (f"Prikazano je najstarijih {shown} od {total} kartica. Ostale dolaze na tablu kako se ove "
                        "obrađuju.")
            col.set_orders(data[key], self, suffix, total=total, empty=empty, more=more)
        self.statusBar().showMessage(f"Osveženo u {datetime.now():%H:%M:%S}")
        from . import nonconformance as nc_ui         # L5: shown to whoever works here now, the open count
        nc_ui.update_board(self)

    def _board_state(self, away: bool = False, fault: str = "") -> None:
        """B1: one standing line under the board when it is not refreshed – the database is away (L1), or a fault
        of the program (logged once with its traceback) – instead of a board that silently stops showing orders."""
        lab = getattr(self, "_state_line", None)
        if lab is None:
            if not (away or fault):
                return
            lab = self._state_line = QLabel()
            lab.setObjectName("banner")
            lab.setProperty("warn", True)
            lab.setWordWrap(True)
            self.statusBar().addPermanentWidget(lab, 1)
        if fault:
            lab.setText(f"⚠ Tabla se ne osvežava zbog greške u programu ({fault}). Zatvorite i ponovo otvorite "
                        "tablu; ako se ponavlja, prijavite grešku.")
        elif away:
            from . import live as live_ui
            lab.setText(live_ui.AWAY_TEXT)
        lab.setVisible(bool(away or fault))

    def _db_away(self):
        """Another computer is writing, or the share dropped for a moment: nothing was changed."""
        from . import live as live_ui
        live_ui.reconnect(self.db)                    # RCN1: the program's one reconnect (L1: off this thread)
        dbguard.tell(self, "Laboratorija", DB_AWAY)

    def _run(self, fn, *args, **kw):
        """A change of an order: tells the user when someone else was faster, and shows the new state."""
        if not self.can_act:                          # the board locked itself while a question was open
            QMessageBox.information(self, "Laboratorija", "Tabla je zaključana, pa izmena nije sačuvana. "
                                                          "Prijavite se i ponovite.")
            return None
        try:
            return fn(*args, **kw) or True
        except L.LabError as e:
            QMessageBox.information(self, "Laboratorija", str(e))
            return None
        except storage.Errors:
            self._db_away()
            return None
        finally:
            self.reload(force=True)

    # A card passes the order as it shows it (seen): what was taken over by a colleague meanwhile is not changed
    # from an out-of-date card – the technician gets the new state instead.
    def take(self, order_id: int, seen: dict | None = None):
        if not self.can_act:
            return
        if self._run(self.db.lab.take, order_id, self.user):
            self.edit_eta(order_id)

    def edit_eta(self, order_id: int, seen: dict | None = None):
        if not self.can_act:
            return
        try:
            o = self.db.lab.get(order_id)
        except storage.Errors:
            self._db_away()
            return
        held = lambda x: (x.get("taken_by"), x.get("taken_at"))      # noqa: E731
        if o is None or o["status"] != "working" or (seen is not None and held(seen) != held(o)):
            self.reload(force=True)                    # the card on the screen was out of date
            QMessageBox.information(self, "Laboratorija", "Narudžbenica više ne postoji." if o is None else
                                    f"Kartica je u međuvremenu promenjena – sada je: {L.state_text(o)}.")
            return
        d = EtaDialog(o, self._last_eta, self)
        if not d.exec() or d.result_values is None:
            return
        v = d.result_values
        if self._run(self.db.lab.set_eta, order_id, self.user, seen=o, **v) and v["day"]:
            if o["kind"] == "antibodies":                   # the next card of the same round: one Enter
                self._last_eta.update(round=v["round_"], day=v["day"])
            else:
                tomorrow = v["day"] != date.today().isoformat()
                self._last_eta["tomorrow"] = tomorrow
                if tomorrow:
                    self._last_eta["time_tomorrow"] = v["time"]

    def finish(self, order_id: int, seen: dict | None = None):
        self._run(self.db.lab.finish, order_id, self.user, seen=seen)

    def edit_stainer(self, order_id: int, seen: dict | None = None):
        """„Stainer…” on an IHC card in work (v0.47)."""
        if not self.can_act:
            return
        o = self._shown(order_id, "working", seen)
        if o is None:
            return
        try:
            stainers = self.db.lab.devices("stainer")
        except storage.Errors:
            self._db_away()
            return
        if not stainers and not o.get("stainer_id") and not any(a.get("stainer_id") for a in o["antibodies"]):
            QMessageBox.information(self, "Stainer", "Na spisku aparata nema nijednog stainer aparata. Dodajte ga u "
                                                   "„Aparati…” na traci table.")
            return
        self._ask(StainerDialog(o, stainers, self),
                  lambda v: self.db.lab.set_stainer(order_id, self.user, seen=o, **v))

    def edit_staining(self, order_id: int, seen: dict | None = None):
        """„Na bojenju…” on an IHC card in work (v0.49)."""
        if not self.can_act:
            return
        o = self._shown(order_id, "working", seen)
        if o is None:
            return
        from . import lot_checks as lot_ui           # L2: the warning under a line whose lot is not verified
        dialog = StainingDialog({**o, "lot_lines": lot_ui.line_warnings(self.db.conn, o)}, self,
                                areas=ui_visible(self.user, "lab_usage"))

        def save(v):
            self.db.lab.set_staining(order_id, self.user, seen=o, **v)
            if dialog.area_boxes:                     # how much of each slide the tissue covers
                from .. import ab_usage
                try:
                    ab_usage.set_areas(self.db.lab, order_id, self.user, dialog.areas())
                except ab_usage.UsageError as e:
                    raise L.LabError(str(e)) from None
        self._ask(dialog, save)

    def edit_areas(self, order_id: int, seen: dict | None = None):
        """„Površina…” on a finished IHC card: the marks 1/3 · 2/3 · cela of its slides, changed later."""
        if not self.can_act:
            return
        from . import ab_usage as AU
        AU.edit_areas(self, order_id)

    def show_devices(self):
        if self.can_act:
            DevicesDialog(self.db, self.user, self).exec()
            self.reload(force=True)

    def show_lot_checks(self):
        """„Verifikacija lotova…” (L2): Imunolab enters records, the Administrator also the rules and Excel."""
        if self.can_act:
            from .lot_checks import LotChecksDialog
            LotChecksDialog(self.db, self.user, self).exec()
            self.reload(force=True)

    # ------------------------------------------------------------------ material for an outside laboratory
    def _shown(self, order_id: int, status: str, seen: dict | None = None) -> dict | None:
        """The order as it is now, for a dialog of its card – or None after the user was told that the card on
        the screen was out of date (someone else was faster)."""
        try:
            o = self.db.lab.get(order_id)
        except storage.Errors:
            self._db_away()
            return None
        held = lambda x: (x.get("taken_by"), x.get("taken_at"))      # noqa: E731
        if o is None or o["status"] != status or (seen is not None and held(seen) != held(o)):
            self.reload(force=True)
            QMessageBox.information(self, "Laboratorija", "Narudžbenica više ne postoji." if o is None else
                                    f"Kartica je u međuvremenu promenjena – sada je: {L.state_text(o)}.")
            return None
        return o

    def _ask(self, dialog, save) -> bool:
        """Shows the dialog until the register takes what was entered (save(dialog.values())) or the user gives
        up. A refusal – e.g. a day before the material was sent – is shown and the dialog comes back with what was
        typed; a card that someone else changed meanwhile closes it. True when it was saved."""
        saved = False
        while dialog.exec():
            if not self.can_act:                      # the board locked itself meanwhile
                QMessageBox.information(self, "Laboratorija", "Tabla je zaključana, pa izmena nije sačuvana. "
                                                              "Prijavite se i ponovite.")
                break
            try:
                save(dialog.values())
                saved = True
                break
            except L.LabConflict as e:
                QMessageBox.information(self, "Laboratorija", str(e))
                break
            except L.LabError as e:
                QMessageBox.warning(self, "Laboratorija", str(e))
            except storage.Errors:
                self._db_away()
        self.reload(force=True)
        return saved

    def send_out(self, order_id: int, seen: dict | None = None):
        """„Poslato…” on a send-out that waits in „Naručene”."""
        if not self.can_act:
            return
        o = self._shown(order_id, "ordered")
        if o is None:
            return
        try:
            places = [i["name"] for i in self.db.lab.sendout_items(o["lab"], "dest")]
        except storage.Errors:
            self._db_away()
            return
        self._ask(SentDialog(o, places, self), lambda v: self.db.lab.send_out(order_id, self.user, **v))

    def result_arrived(self, order_id: int, seen: dict | None = None):
        """„Rezultat stigao…” on a send-out that waits for its answer."""
        if not self.can_act:
            return
        o = self._shown(order_id, "working", seen)
        if o is not None:
            self._ask(ResultDialog(o, self), lambda v: self.db.lab.result_arrived(order_id, self.user, seen=o, **v))

    def correct_result(self, order_id: int, seen: dict | None = None):
        """„Ispravi rezultat…” on a finished send-out."""
        if not self.can_act:
            return
        o = self._shown(order_id, "done")
        if o is not None:
            self._ask(ResultDialog(o, self, correcting=True),
                      lambda v: self.db.lab.correct_result(order_id, self.user, expected_rev=o["rev"], **v))

    def show_sendout_lists(self):
        if self.can_act:
            SendoutListsDialog(self.db, self.user, self.scope, self).exec()
            self.reload(force=True)

    def switch_hitno(self, order_id: int, seen: dict | None = None):
        """„Označi kao hitno” / „Ukloni oznaku hitno” (schema 21): the opposite of what the card shows."""
        on = not H.is_on(seen or {})
        if self._run(self.db.lab.set_hitno, order_id, self.user, on):
            self.statusBar().showMessage("Narudžbenica je označena kao hitna." if on else
                                         "Oznaka „Hitno” je uklonjena.", 6000)

    def give_back(self, order_id: int, seen: dict | None = None):
        self._run(self.db.lab.give_back, order_id, self.user, seen=seen)

    def impossible(self, order_id: int, seen: dict | None = None):
        if not self.can_act:
            return
        reason, ok = QInputDialog.getText(self, "Nije moguće",
                                          "Razlog (patolog ga vidi na slučaju), npr. u kalupu više nema tkiva:")
        if ok:
            self._run(self.db.lab.impossible, order_id, self.user, reason, seen=seen)

    def show_paper_order(self):
        """v0.60.1: „Nova narudžbenica sa uputnice…”."""
        if not self.can_act:
            return
        from . import lab_paper
        ids = lab_paper.open_dialog(self)
        self.reload(force=True)
        if ids:
            self.statusBar().showMessage("Narudžbenica sa uputnice je upisana." if len(ids) == 1 else
                                         f"Upisano je {len(ids)} narudžbenica sa uputnice (po jedna za svaki kalup).",
                                         8000)

    def show_supplies(self):
        """„Zalihe…” (L7): the stock of every consumable."""
        if self.can_act:
            from .supplies import SuppliesDialog
            SuppliesDialog(self.db, self.user, self).exec()
            self.reload(force=True)
    def show_rfzo(self):
        """„RFZO usluge…”: the RFZO code sheet for BIRPIS (rfzo.py, part 4a)."""
        if self.can_act:
            from .rfzo import SheetDialog
            SheetDialog(self.db, self.user, self).exec()

    def show_usage(self):
        """„Potrošnja antitela…” (Imunolab)."""
        if self.can_act:
            from .ab_usage import UsageDialog
            UsageDialog(self.db, self.user, self).exec()
            self.reload(force=True)

    def show_controls(self):
        """„Kontrole bojenja…” (Imunolab 3a; Histolab 3b, 3c) – of the laboratory the board shows."""
        if self.can_act:
            from .ihc_runs import ControlsDialog
            ControlsDialog(self.db, self.user, self, lab=self.scope).exec()
            self.reload(force=True)

    def cancel_paper(self, order_id: int, seen: dict | None = None):
        """A paper order the technician entered wrongly: he takes it back while nobody has taken it over."""
        if not self.can_act:
            return
        if QMessageBox.question(self, "Otkaži narudžbenicu",
                                "Otkazati ovu narudžbenicu sa uputnice? Kartica nestaje iz „Naručene”.") \
                == QMessageBox.Yes:
            self._run(self.db.lab.cancel, order_id, self.user)

    def show_services(self):
        if self.can_act:
            ServicesDialog(self.db, self.user, self.scope, self).exec()
            self.reload(force=True)

    def _shows_imuno(self) -> bool:
        """The board shows the Imunolab, whose reagents the line „Reagensi: …” is about."""
        return self.scope in ("imuno", "both", L.ALL) and "imuno" in L.user_labs(self.user)

    def show_antibodies(self, alerts_only: bool = False):
        """„Antitela…”; alerts_only: opened from the line „Reagensi: …”, with only what needs a look."""
        if self.can_act:
            AntibodiesDialog(self.db, self.user, self, alerts_only=alerts_only).exec()
            self.reload(force=True)

    # ------------------------------------------------------------------ who is at the board
    def _check_idle(self):
        if not self.locked and (datetime.now() - self.last_activity).total_seconds() > AUTO_LOCK_MINUTES * 60:
            self.lock()

    def _check_account(self):
        """The account the board works under, as it is now: the administrator may have switched it off or moved
        the technician to the other laboratory while the board is open."""
        if not self.standalone or self.user is None or self.locked:
            return
        try:
            now = self.db.users.by_id(self.user.id)
        except Exception:  # noqa: BLE001 - the share is away for a moment; reload() says so
            return
        if now is None or not now.active or (now.role, now.lab) != (self.user.role, self.user.lab):
            self.lock("Nalog pod kojim je tabla otvorena je isključen ili izmenjen. Za rad se prijavite ponovo.")
        elif now.display != self.user.display:       # only the name was corrected
            self._set_user(now)

    def _owns(self, widget) -> bool:
        while widget is not None:
            if widget is self:
                return True
            widget = widget.parentWidget()
        return False

    def lock(self, reason: str = ""):
        """The board stays readable and keeps reloading; its buttons wait for a sign-in. A dialog of the board
        that was left open closes without saving and without its „Sačuvati izmene?” question – it would work on
        under the name of whoever left it (B5, code review of v0.152.1). A window the board opened (Makroskopija,
        Spoljašnji materijal) keeps what was typed but takes no input until the same user signs in; the lists the
        board opened (Neusaglašenosti, Oglasna tabla, Procedure, RFZO unos…) close."""
        if self.locked or not self.standalone or self.user is None:
            return
        self.locked = True
        self.banner.setText(reason or LOCKED)
        self.banner_box.show()
        for _ in range(12):                          # e.g. the import preview over „Antitela” over the board
            d = QApplication.activeModalWidget()
            if not isinstance(d, QDialog) or not self._opened_here(d):
                break
            lockguard.force_reject(d)
        for w in self._opened_windows():
            if w in (getattr(self, "_gross_win", None), getattr(self, "_external_win", None)):
                if reason:                               # the account was switched off or changed: nothing goes on
                    self._close_quietly(w)
                else:
                    lockguard.suspend(w)
            elif isinstance(w, QDialog):
                lockguard.force_reject(w)
            else:
                w.close()
        self.reload(force=True)

    def _opened_here(self, w) -> bool:
        """A window or dialog this board opened: a child of the board, or one of its two own windows (with their
        dialogs)."""
        if self._owns(w):
            return True
        for name in ("_gross_win", "_external_win"):
            own = getattr(self, name, None)
            if own is not None and lockguard._alive(own):
                x = w
                while x is not None:
                    if x is own:
                        return True
                    x = x.parentWidget()
        return False

    def _opened_windows(self) -> list:
        out = []
        for w in QApplication.topLevelWidgets():
            if w is self or not lockguard._alive(w) or not w.isVisible() or w.isModal():
                continue
            if self._opened_here(w) or w in (getattr(self, "_gross_win", None), getattr(self, "_external_win", None)):
                out.append(w)
        return out

    @staticmethod
    def _close_quietly(win) -> None:
        """Closes a window the board opened, for another user: the grossing window saves its draft quietly first (it
        is the work of the user who wrote it, under his name), nothing is asked of whoever signs in."""
        lockguard.resume(win)
        if hasattr(win, "_close_from_lock"):         # the reporting window in the grossing mode
            win._locked = True
            if not win._close_from_lock():           # its draft could not be saved: kept, and still blocked
                win._locked = False
                lockguard.suspend(win)
            return
        win.close()

    def _release_opened(self, user) -> None:
        """At a sign-in: the windows the board opened go on for the same user and close for another."""
        for name in ("_external_win", "_gross_win"):
            win = getattr(self, name, None)
            if win is None or not lockguard._alive(win):
                continue
            if user is not None and win.user is not None and win.user.id == user.id:
                lockguard.resume(win)
            else:
                self._close_quietly(win)             # it never works under another name

    def show_external(self):
        """Spoljašnji materijal: the reception window, from the board (the administrator, or a technician on a PC
        without a role); on its own workplace it is the whole program (main.py)."""
        if not self.can_act or self.user is None or not ui_visible(self.user, "external_material"):
            return
        win = getattr(self, "_external_win", None)
        if win is None or not win.isVisible() or win.user is not self.user:
            from .external import ExternalWindow
            win = ExternalWindow(self.db, self.user, standalone=False)
            win.setAttribute(Qt.WA_DeleteOnClose)
            win.destroyed.connect(lambda *_: setattr(self, "_external_win", None))
            self._external_win = win
        lockguard.register(win, self)                # LK2: it locks and closes with the board (and its owner)
        win.show()
        win.raise_()
        win.activateWindow()

    def show_grossing(self):
        """v0.43: the reporting window in the grossing mode – the technician writes the Makroskopski opis.

        DW1 (code review of v0.157.0): ONE window, reused at every opening, instead of a new one each time (each
        left a listener of the live refresh behind). Closing hides it (its own closing questions as before); while
        it is hidden its timers rest (_GrossRest); opening it again starts a new, empty case – unless it was closed
        quietly (a lock, a restart) with an unsaved entry, which is then offered back as it was. A new window is made
        only for another user. It is registered with lockguard, so a lock or the closing of the program reaches it."""
        if not self.can_act or self.user is None or not self.user.can("gross"):
            return
        win = getattr(self, "_gross_win", None)
        if win is not None and not lockguard._alive(win):
            win = self._gross_win = None
        if win is not None and win.user is not self.user:
            if win.isVisible():                          # the other user's window is still open: it stays
                win = None
            else:
                win.deleteLater()                        # the previous user's closed window
                win = self._gross_win = None
        reused = win is not None
        if win is None:
            from ..backup import BackupManager
            from .main_window import MainWindow
            win = MainWindow(self.db.protocols, self.db, self.user,
                             BackupManager(self.db, active=False),      # the board makes the copies
                             config=getattr(self.db, "config", None))
            win._gross_rest = _GrossRest(win)
            win.destroyed.connect(lambda *_: setattr(self, "_gross_win", None))
            self._gross_win = win
        lockguard.register(win, owner=self)              # the lock and close list of the program
        if reused and not win.isVisible():
            win.last_activity = datetime.now()           # the idle lock counts from this opening
            win._locked = False                          # a quiet close marked it closed for the program
            rest = getattr(win, "_gross_rest", None)
            if rest is not None and rest.kept:           # closed quietly (a lock, a restart) with an unsaved entry:
                rest.kept = False                        # it was saved as a draft (or kept on this PC) and is
                if win.case_id is None and win.f_case.text().strip():   # offered back as it was, with its case
                    win.dirty = True                     # lock again; never saved: still unsaved here
                if win.case_id is not None:
                    dbguard.quiet(win._take_lock, where="Makroskopija: zaključavanje slučaja")
                    win._apply_status()
                from . import live as live_ui
                live_ui.replay(win)                      # the changes of other PCs meanwhile
            else:                                        # the user closed it (and answered its question): a new,
                win._live_pending = set()                # empty case; what changed meanwhile is read anew
                win.new_case(ask=False)
            dbguard.quiet(win.refresh_case_list, where="Makroskopija: spisak")
        win.show()
        win.raise_()
        win.activateWindow()

    def _photo_root(self) -> str | None:
        from PySide6.QtCore import QSettings
        from . import photo_duty
        return photo_duty.photo_root(self.db, QSettings("IOV", "Sinoptik"))

    def _photos_resolved(self, what: str) -> bool:
        """v0.63 „Obavezno dodeljivanje fotografija”: the technician on the Makroskop gives every open photo to a
        case before handing the board over or closing it."""
        if self.locked or not self.standalone:
            return True
        from . import photo_duty
        return photo_duty.before_leaving(self, self.db, self.user, self._photo_root(), what)

    @dbguard.guard("Laboratorija")
    def sign_in(self):
        """Unlocks the board, or hands it to the next technician under his own name."""
        if not self._photos_resolved("predate tablu sledećem korisniku"):
            return
        d = LoginDialog(self.db.users, self, "Laboratorija – prijava")
        if not d.exec():
            return
        user = d.user
        if user.must_change:
            if not ChangePasswordDialog(self.db.users, user, self, forced=True).exec():
                return
            user = self.db.users.by_id(user.id)
        from .. import workplace
        why = workplace.refusal(user)                 # v0.52: the workplace of this PC
        if why:
            QMessageBox.information(self, "Laboratorija", why)
            return
        if not user.can("lab_work") or not L.user_labs(user):
            QMessageBox.information(self, "Laboratorija",
                                    "Ovaj nalog radi u okruženju Izveštavanje. Za rad sa nalazima zatvorite program "
                                    "i prijavite se ponovo.")
            return
        self._set_user(user)

    def change_password(self):
        if self.user is not None and self.can_act and ChangePasswordDialog(self.db.users, self.user, self).exec():
            self.statusBar().showMessage("Lozinka je promenjena.", 4000)

    def closeEvent(self, e):
        # LK2 (fix group 6): „Makroskopija”, „Spoljašnji materijal” and whatever else the board opened close with it;
        # quietly, drafts kept, when the board is locked or its owner (the reporting window) locks, closes or
        # restarts; otherwise with their own questions, and a window that stays keeps the board open too
        mode = lockguard.quiet_mode(self)
        for name in ("_gross_win", "_external_win"):
            w = getattr(self, name, None)
            if w is not None and lockguard._alive(w):
                lockguard.register(w, self)
        if not lockguard.close_owned(self, mode):    # unsaved Makroskopski opis: the technician decided to stay
            e.ignore()
            return
        win = getattr(self, "_gross_win", None)
        if win is not None and lockguard._alive(win):
            win.deleteLater()                        # DW1: the reused window (hidden, not deleted, at its close)
        if not self._photos_resolved("zatvorite tablu"):    # v0.63
            e.ignore()
            return
        self._timer.stop()
        if getattr(self, "_activity", None) is not None:
            QApplication.instance().removeEventFilter(self._activity)
        b = self.backups                             # the board is the whole program here: the copy on exit, as
        if self.standalone and b is not None and b.active and b.folder and b.needed():   # the reporting window does
            try:
                b.run("auto")
            except Exception:  # noqa: BLE001 - the copy is retried at the next exit; closing must not fail
                pass
        e.accept()


class _GrossRest(QObject):
    """DW1: the reused "Makroskopija" window of the board. While it is closed (hidden) its repeating timers rest –
    the idle lock, the heartbeat, the index of new scans, the panels' refreshes – so a closed window neither reads
    the database nor locks itself; they start again when it is opened."""

    def __init__(self, win):
        super().__init__(win)
        self._paused: list = []
        self.kept = False                                # hidden by a quiet close with an unsaved entry
        self._was_dirty = False
        win.installEventFilter(self)

    def eventFilter(self, obj, ev):  # noqa: N802 - Qt's name
        if obj is self.parent():
            if ev.type() == QEvent.Close:                # before its closeEvent, which saves a quiet close's entry
                self._was_dirty = bool(getattr(obj, "dirty", False))
            elif ev.type() == QEvent.Hide and not obj.isMinimized():
                self.kept = self._was_dirty and lockguard.quiet_mode(obj) is not None
                self._pause(obj)
            elif ev.type() == QEvent.Show:
                self._was_dirty = False
                self._resume()
        return False

    def _pause(self, win) -> None:
        for t in win.findChildren(QTimer):
            if t.isActive() and not t.isSingleShot() and t not in self._paused:
                t.stop()
                self._paused.append(t)

    def _resume(self) -> None:
        paused, self._paused = self._paused, []
        for t in paused:
            try:
                t.start()
            except RuntimeError:                         # a timer of a panel that is gone
                pass
