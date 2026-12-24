"""Drugo mišljenje in the windows (the rules are in sinoptik/second_look.py).

- „Drugo mišljenje ▾” on the toolbar of the reporting window, with the number of open requests to the signed-in
  pathologist: „Traži drugo mišljenje…” for the open (saved, unsigned) case and „Za drugo mišljenje…”, the list of
  requests to the user. The number follows every change at once (live refresh).
- From the list a case is seen read only in its own window („Pregled slučaja”): the saved report text, the grossing
  photos and the scanned slides of the case (view only), the question, and the answer „Saglasan”, „Delimično
  saglasan” or „Nisam saglasan” with a comment. Nothing of the case can be changed there.
- The strip on the case (under the earlier results): the requests with their answers; „Povuci” while a request is
  open, „Završna napomena…” once it is answered.
- The signature: a warning, passed by typing a reason, when an Administrator's rule asks for a required second
  reading and none is answered (or a block, when the Administrator chose so).
- Podešavanja → „Druga mišljenja…” (Administrator): every request of a period with Excel export, the rules and the two
  settings (warning or block; the line on the report).
No colours here (theme.py).
"""
from __future__ import annotations

from datetime import date
from html import escape
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDateEdit, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
                               QRadioButton, QTableWidget, QTableWidgetItem, QTabWidget, QToolButton, QVBoxLayout,
                               QWidget)

from .. import second_look as SL
from .. import storage
from .. import xlsx_out

DB_AWAY = "Baza podataka trenutno nije dostupna. Pokušajte ponovo za trenutak."


def guarded(parent, title: str, fn, *args, **kw) -> tuple[bool, object]:
    """(True, result) or (False, None) after the user was told why not."""
    try:
        return True, fn(*args, **kw)
    except SL.SecondLookError as e:
        QMessageBox.warning(parent, title, str(e))
    except storage.Errors:
        QMessageBox.information(parent, title, DB_AWAY)
    return False, None


def _user(win):
    return getattr(win, "user", None)


def _case(win) -> dict | None:
    """The open case as second_look checks it, or None when it is not saved yet."""
    if getattr(win, "case_id", None) is None:
        return None
    row = dict(getattr(win, "case_row", None) or {})
    row["status"] = getattr(win, "status", None) or row.get("status")
    return row


def visible(win) -> bool:
    return SL.may_use(_user(win)) and not getattr(win, "grossing", False)


# ---------------------------------------------------------------- the reporting window: toolbar, strip
def install(win) -> None:
    """„Drugo mišljenje ▾” before „Laboratorija” and Podešavanja → „Druga mišljenja…”; shown by apply_role through
    win._role_options (second_look, second_look_admin)."""
    menu = QMenu(win)
    a_ask = win.a_sl_ask = menu.addAction(SL.ASK, lambda: ask(win))
    a_ask.setToolTip("Pošalji otvoreni slučaj kolegi patologu na konsultaciju ili obavezno drugo čitanje")
    a_inbox = win.a_sl_inbox = menu.addAction(SL.INBOX + "…", lambda: show_inbox(win))
    btn = win.sl_btn = QToolButton(text="Drugo mišljenje ▾")
    btn.setToolTip("Drugo mišljenje kolege: zahtevi koje ste poslali i slučajevi koje su vam kolege poslale.\n"
                   "Broj u zagradi: zahtevi koji čekaju vaš odgovor.")
    btn.setMenu(menu)
    btn.setPopupMode(QToolButton.InstantPopup)
    a_btn = win.a_sl = win.toolbar.insertWidget(win.a_lab, btn)
    a_admin = win.a_sl_admin = win.settings_menu.addAction(SL.ADMIN, lambda: show_admin(win))
    win._role_options["second_look"] = [a_btn]
    win._role_options["second_look_admin"] = [a_admin]
    try:
        from . import live as live_ui
        live_ui.shared(win.db).changed.connect(lambda areas: _live(win, areas))
    except Exception:                                  # noqa: BLE001 - no live refresh (tests without a QApplication)
        pass
    refresh_count(win)


def _live(win, areas) -> None:
    from .. import live
    if live.CASES in areas:
        try:
            refresh(win)
            w = getattr(win, "_sl_inbox", None)
            if w is not None and w.isVisible():
                w.reload()
        except RuntimeError:                           # the window was closed
            pass


def refresh_count(win) -> int:
    """The number of open requests to the signed-in user on the button and in the menu."""
    btn = getattr(win, "sl_btn", None)
    if btn is None:
        return 0
    u = _user(win)
    n = 0
    if u is not None and SL.may_use(u):
        try:
            n = SL.open_count(win.db.conn, u.username)
        except storage.Errors:
            return 0
    btn.setText(f"Drugo mišljenje ({n}) ▾" if n else "Drugo mišljenje ▾")
    win.a_sl_inbox.setText(f"{SL.INBOX} ({n})…" if n else f"{SL.INBOX}…")
    win.a_sl_inbox.setEnabled(u is not None)
    return n


def build(win, meta) -> QLabel:
    """The strip, as a row of the form under the earlier results."""
    label = win.l_second_look = QLabel()
    label.setObjectName("labTag")
    label.setWordWrap(True)
    label.setTextFormat(Qt.RichText)
    label.setTextInteractionFlags(Qt.LinksAccessibleByMouse | Qt.LinksAccessibleByKeyboard)
    label.linkActivated.connect(lambda link: _strip_link(win, link))
    label.setToolTip("Drugo mišljenje kolege: zahtevi za ovaj slučaj i odgovori. Ne štampa se na izveštaju, osim "
                     "reda „Slučaj je pregledao i drugi patolog” kada ga administrator uključi.")
    label.hide()
    meta.addRow("", label)
    return label


def strip_html(rows: list[dict], handles: bool) -> str:
    if not rows:
        return ""
    lines = []
    for s in rows:
        line = escape(SL.request_line(s))
        if handles and s["status"] == SL.OPEN:
            line += f" · <a href=\"withdraw:{s['id']}\">Povuci</a>"
        elif handles and s["status"] == SL.ANSWERED:
            line += f" · <a href=\"note:{s['id']}\">Završna napomena…</a>"
        lines.append(line)
    return f"<b>{SL.TITLE} ({len(rows)}):</b><br>" + "<br>".join(lines)


def refresh(win) -> None:
    """The strip, „Traži drugo mišljenje…” and the count (after every open, save, new case and live change)."""
    refresh_count(win)
    a_ask = getattr(win, "a_sl_ask", None)
    case = _case(win)
    if a_ask is not None:
        a_ask.setEnabled(SL.may_request(_user(win), case))
        a_ask.setToolTip("" if case is not None else "Sačuvajte slučaj pre zahteva za drugo mišljenje")
    label = getattr(win, "l_second_look", None)
    if label is None:
        return
    rows = []
    if visible(win) and case is not None:
        try:
            rows = SL.case_requests(win.db.conn, win.case_id)
        except storage.Errors:
            return
    u = _user(win)
    handles = u is None or u.can("manage") or (SL.may_use(u) and SL._owner(u, case or {}))
    label.setText(strip_html(rows, handles))
    label.setVisible(bool(rows))


def _strip_link(win, link: str) -> None:
    kind, _, rid = str(link).partition(":")
    try:
        rid = int(rid)
    except ValueError:
        return
    if kind == "withdraw":
        if QMessageBox.question(win, SL.TITLE, "Povući zahtev za drugo mišljenje?") != QMessageBox.Yes:
            return
        guarded(win, SL.TITLE, SL.withdraw, win.db.conn, rid, _user(win))
    elif kind == "note":
        edit_note(win, win.db, _user(win), rid)
    refresh(win)


def report_line(win) -> str | None:
    """main_window.meta: „Slučaj je pregledao i drugi patolog: …” (see second_look.report_line)."""
    try:
        return SL.report_line(win.db.conn, getattr(win, "case_id", None), getattr(win, "status", None))
    except storage.Errors:
        return None


# ---------------------------------------------------------------- asking
class AskDialog(QDialog):
    """„Traži drugo mišljenje…”: colleague, kind, question."""

    def __init__(self, colleagues: list, case_number: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{SL.TITLE} – {case_number}")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.who = QComboBox()
        for u in colleagues:
            self.who.addItem(u.display, u.username)
        form.addRow("Kolega patolog:", self.who)
        kinds = QHBoxLayout()
        self.kind_group = QButtonGroup(self)
        self.kind_buttons = {}
        for key, text in SL.KINDS.items():
            b = QRadioButton(text)
            self.kind_group.addButton(b)
            self.kind_buttons[key] = b
            kinds.addWidget(b)
        self.kind_buttons[SL.CONSULT].setChecked(True)
        kinds.addStretch(1)
        form.addRow("Vrsta:", kinds)
        self.question = QPlainTextEdit()
        self.question.setPlaceholderText("Pitanje za kolegu (nije obavezno)")
        self.question.setFixedHeight(90)
        form.addRow("Pitanje:", self.question)
        lay.addLayout(form)
        hint = QLabel("Kolega vidi slučaj samo za čitanje (izveštaj, fotografije, preparate) dok zahtev ne povučete.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Pošalji")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(480, 300)

    def values(self) -> tuple[str, str, str]:
        kind = next(k for k, b in self.kind_buttons.items() if b.isChecked())
        return self.who.currentData(), kind, self.question.toPlainText()


def ask(win) -> int | None:
    """Sends the open case to a colleague; returns the request id."""
    case = _case(win)
    if case is None:
        QMessageBox.information(win, SL.TITLE, "Sačuvajte slučaj pre zahteva za drugo mišljenje.")
        return None
    if not SL.may_request(_user(win), case):
        QMessageBox.information(win, SL.TITLE, "Drugo mišljenje se traži pre potpisa, za slučaj koji vam je dodeljen.")
        return None
    if getattr(win, "dirty", False):
        QMessageBox.information(win, SL.TITLE, "Sačuvajte izmene: kolega vidi sačuvani tekst izveštaja.")
        return None
    try:
        people = SL.reviewers(win.db.conn, win.case_id, _user(win))
    except storage.Errors:
        QMessageBox.information(win, SL.TITLE, DB_AWAY)
        return None
    if not people:
        QMessageBox.information(win, SL.TITLE, "Nema drugog aktivnog korisnika sa nivoom patologa.")
        return None
    d = AskDialog(people, win.f_case.text().strip(), win)
    if not d.exec():
        return None
    who, kind, question = d.values()
    ok, rid = guarded(win, SL.TITLE, SL.request, win.db.conn, win.case_id, who, kind, question, _user(win))
    refresh(win)
    if ok:
        win.statusBar().showMessage("Zahtev za drugo mišljenje je poslat.", 5000)
    return rid if ok else None


class TextDialog(QDialog):
    """A free text with OK / Cancel (the closing note, the reason of the signature)."""

    def __init__(self, title: str, head: str, text: str = "", parent=None, ok_text: str = "Sačuvaj"):
        super().__init__(parent)
        self.setWindowTitle(title)
        lay = QVBoxLayout(self)
        h = QLabel(head)
        h.setWordWrap(True)
        h.setTextFormat(Qt.PlainText)
        lay.addWidget(h)
        self.edit = QPlainTextEdit(text or "")
        lay.addWidget(self.edit, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText(ok_text)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(520, 300)

    def text(self) -> str:
        return self.edit.toPlainText()


def edit_note(parent, db, user, rid: int) -> bool:
    try:
        s = SL.get(db.conn, rid)
    except storage.Errors:
        QMessageBox.information(parent, SL.TITLE, DB_AWAY)
        return False
    if s is None:
        return False
    d = TextDialog("Završna napomena", f"{SL.request_line(s)}\n\nKako je razmimoilaženje razrešeno (prazno briše "
                   "napomenu):", s.get("closing_note") or "", parent)
    if not d.exec():
        return False
    ok, _ = guarded(parent, "Završna napomena", SL.set_closing_note, db.conn, rid, d.text(), user)
    return ok


# ---------------------------------------------------------------- the colleague: list and read-only view
INBOX_HEADER = ["Primljeno", "Broj slučaja", "ID pacijenta", "Vrsta", "Traži", "Pitanje", "Stanje"]


class InboxWindow(QDialog):
    """„Za drugo mišljenje”: the requests to the user; double click shows the case read only."""

    def __init__(self, db, protocols: dict, user=None, parent=None, photo_root=None, slide_index=None,
                 slide_root=None, viewer=None):
        super().__init__(parent)
        self.db, self.protocols, self.user = db, protocols, user
        self.photo_root, self.slide_index, self.slide_root, self.viewer = photo_root, slide_index, slide_root, viewer
        self.rows: list[dict] = []
        self.setWindowTitle(SL.INBOX)
        lay = QVBoxLayout(self)
        self.count = QLabel()
        lay.addWidget(self.count)
        self.table = QTableWidget(0, len(INBOX_HEADER))
        self.table.setHorizontalHeaderLabels(INBOX_HEADER)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.open_row(r))
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.open_btn = QPushButton("Pregledaj slučaj…")
        self.open_btn.clicked.connect(lambda: self.open_row(self.table.currentRow()))
        row.addWidget(self.open_btn)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.resize(900, 420)
        self.reload()

    def reload(self) -> None:
        try:
            self.rows = SL.inbox(self.db.conn, self.user.username) if self.user is not None else []
        except storage.Errors:
            self.count.setText(DB_AWAY)
            return
        n_open = sum(r["status"] == SL.OPEN for r in self.rows)
        self.count.setText(f"Čeka vaš odgovor: {n_open}" + (f" · odgovoreno: {len(self.rows) - n_open}"
                                                             if len(self.rows) > n_open else ""))
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            vals = [SL.fmt_time(r["requested_at"]), r.get("case_number") or "", r.get("patient_id") or "",
                    SL.KINDS.get(r["kind"], r["kind"]), r.get("requested_name") or r.get("requested_by") or "",
                    " ".join((r.get("question") or "").split())[:120],
                    SL.STATUSES.get(r["status"], r["status"]) + (f" ({SL.AGREEMENTS.get(r['agreement'], '')})"
                                                                 if r["status"] == SL.ANSWERED else "")]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 0:
                    it.setData(Qt.UserRole, r["id"])
                self.table.setItem(i, c, it)
        self.table.resizeColumnsToContents()
        self.open_btn.setEnabled(bool(self.rows))

    def open_row(self, row: int) -> "LookDialog | None":
        if not 0 <= row < len(self.rows):
            return None
        d = LookDialog(self.db, self.protocols, self.rows[row]["id"], self.user, self, photo_root=self.photo_root,
                       slide_index=self.slide_index, slide_root=self.slide_root, viewer=self.viewer)
        if not d.ok:
            self.reload()
            return None
        d.exec()
        self.reload()
        return d


def _photo_panel_class():
    from .photos import PhotoPanel

    class ViewPhotoPanel(PhotoPanel):
        """The grossing photos of the case, view only: a photo opens in Windows, never in the drawing window."""

        def _open_item(self, li):
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            path = li.data(Qt.UserRole)
            if path:
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    return ViewPhotoPanel


class LookDialog(QDialog):
    """„Pregled slučaja”: the case of a request, read only, and the answer."""

    def __init__(self, db, protocols: dict, rid: int, user=None, parent=None, photo_root=None, slide_index=None,
                 slide_root=None, viewer=None):
        super().__init__(parent)
        self.db, self.protocols, self.rid, self.user = db, protocols, rid, user
        self.slide_root, self.viewer = slide_root, viewer
        self.ok = False
        try:
            s = self.req = SL.look(db.conn, rid, user)
            report = db.full_report(s["case_id"])
        except SL.SecondLookError as e:
            QMessageBox.warning(parent, SL.TITLE, str(e))
            return
        except storage.Errors:
            QMessageBox.information(parent, SL.TITLE, DB_AWAY)
            return
        self.ok = True
        p = protocols.get(s.get("protocol_id"))
        self.setWindowTitle(f"Pregled slučaja {s.get('case_number') or ''} – samo za čitanje")
        lay = QVBoxLayout(self)
        head = QLabel()
        head.setWordWrap(True)
        head.setTextFormat(Qt.RichText)
        head.setText(
            f"<b>{escape(s.get('case_number') or '')}</b> · ID pacijenta: {escape(s.get('patient_id') or '')}"
            f" · {escape(p.title if p else s.get('protocol_id') or '')}"
            f" · {'potpisan' if s.get('case_status') == 'final' else 'nije potpisan'}<br>"
            f"{escape(SL.KINDS.get(s['kind'], s['kind']))} – traži {escape(s.get('requested_name') or '')}, "
            f"{escape(SL.fmt_time(s.get('requested_at')))}"
            + (f"<br><b>Pitanje:</b> {escape(s['question'])}" if s.get("question") else ""))
        lay.addWidget(head)
        tabs = self.tabs = QTabWidget()
        self.report = QPlainTextEdit(report or "(izveštaj još nije sačuvan)")
        self.report.setReadOnly(True)
        tabs.addTab(self.report, "Izveštaj")
        self.photos = None
        if photo_root:
            try:
                self.photos = _photo_panel_class()()
                self.photos.can_configure = False
                self.photos.folder_btn.hide()
                self.photos.add_btn.hide()
                self.photos.set_root(photo_root)
                from .. import casenum
                self.photos.set_case(casenum.saved_text(s.get("case_number") or ""))   # old letters: by digits
                tabs.addTab(self.photos, "Fotografije")
            except Exception:                          # noqa: BLE001 - the view works without the photos
                self.photos = None
        self.slides = QListWidget()
        self.slides.itemActivated.connect(self._open_slide)
        n = self._fill_slides(slide_index, s.get("case_number") or "")
        tabs.addTab(self.slides, f"Preparati ({n})" if n else "Preparati")
        lay.addWidget(tabs, 1)
        # the answer
        box = QGroupBox("Vaše mišljenje")
        bl = QVBoxLayout(box)
        row = QHBoxLayout()
        self.agree_group = QButtonGroup(self)
        self.agree_buttons = {}
        for key, text in SL.AGREEMENTS.items():
            b = QRadioButton(text)
            self.agree_group.addButton(b)
            self.agree_buttons[key] = b
            row.addWidget(b)
        row.addStretch(1)
        bl.addLayout(row)
        self.comment = QPlainTextEdit()
        self.comment.setPlaceholderText("Komentar (obavezan ako niste potpuno saglasni)")
        self.comment.setFixedHeight(90)
        bl.addWidget(self.comment)
        self.answer_btn = QPushButton("Pošalji odgovor")
        self.answer_btn.clicked.connect(self.send)
        arow = QHBoxLayout()
        self.answer_note = QLabel()
        self.answer_note.setWordWrap(True)
        arow.addWidget(self.answer_note, 1)
        arow.addWidget(self.answer_btn)
        bl.addLayout(arow)
        lay.addWidget(box)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        crow = QHBoxLayout()
        crow.addStretch(1)
        crow.addWidget(close)
        lay.addLayout(crow)
        self._show_answer()
        self.resize(900, 720)

    def _fill_slides(self, index, case_number: str) -> int:
        """The scanned slides of the case (double click opens SlideViewer); returns how many."""
        if index is None or not self.slide_root or not case_number:
            self.slides.addItem("Skenirani preparati nisu dostupni na ovom računaru.")
            self.slides.item(0).setFlags(Qt.NoItemFlags)
            return 0
        from .. import casenum, slides as S
        found: dict[str, object] = {}
        try:
            for n in casenum.case_numbers(case_number, saved=True):
                for sl in index.for_case(n):
                    found.setdefault(sl.folder, sl)
        except Exception:                              # noqa: BLE001 - the index file is busy or gone
            found = {}
        for sl in S.attach_paths(list(found.values()), self.slide_root):
            it = QListWidgetItem(Path(sl.folder).name + (f" – {sl.code}" if getattr(sl, "code", None) else ""))
            it.setData(Qt.UserRole, sl.folder)
            self.slides.addItem(it)
        if not found:
            self.slides.addItem("Za ovaj slučaj nema skeniranih preparata.")
            self.slides.item(0).setFlags(Qt.NoItemFlags)
        return len(found)

    def _open_slide(self, li) -> None:
        folder = li.data(Qt.UserRole)
        if folder and self.slide_root:
            from .. import slides as S
            from .slides import open_in_viewer
            open_in_viewer(self, S.slide_path(self.slide_root, folder), self.viewer)

    def _show_answer(self) -> None:
        s = self.req
        done = s["status"] != SL.OPEN
        for key, b in self.agree_buttons.items():
            b.setEnabled(not done)
            if done:
                b.setChecked(key == s.get("agreement"))
        self.comment.setReadOnly(done)
        if done:
            self.comment.setPlainText(s.get("comment") or "")
        self.answer_btn.setVisible(not done)
        self.answer_note.setText(f"Odgovoreno {SL.fmt_time(s.get('answered_at'))}." if done else "")

    def send(self) -> bool:
        key = next((k for k, b in self.agree_buttons.items() if b.isChecked()), None)
        if key is None:
            QMessageBox.information(self, SL.TITLE, "Izaberite: saglasan, delimično saglasan ili nisam saglasan.")
            return False
        ok, _ = guarded(self, SL.TITLE, SL.answer, self.db.conn, self.rid, key, self.comment.toPlainText(), self.user)
        if ok:
            self.req = SL.get(self.db.conn, self.rid)
            self._show_answer()
        return ok


def show_inbox(win) -> InboxWindow | None:
    if _user(win) is None or not SL.may_use(_user(win)):
        return None
    w = getattr(win, "_sl_inbox", None)
    kw = {"photo_root": None, "slide_index": getattr(win, "slide_index", None), "slide_root": None,
          "viewer": getattr(getattr(win, "slide_panel", None), "viewer", None)}
    try:
        kw["photo_root"] = win._photo_root() if win.shows("photos") else None
        kw["slide_root"] = win._slide_root() if win.shows("slides") else None
    except Exception:                                  # noqa: BLE001 - folders not reachable: the report still shows
        pass
    if w is None:
        w = win._sl_inbox = InboxWindow(win.db, win.protocols, _user(win), win, **kw)
        w.setModal(False)
    else:
        w.user = _user(win)
        for k, v in kw.items():
            setattr(w, k, v)
        w.reload()
    w.show()
    w.raise_()
    w.activateWindow()
    return w


# ---------------------------------------------------------------- the signature
class PassDialog(TextDialog):
    """The warning at the signature: required second reading not answered; signing goes on with a reason."""

    def __init__(self, labels: list[str], parent=None):
        super().__init__("Obavezno drugo čitanje",
                         "Za ovaj slučaj je propisano obavezno drugo čitanje, a odgovor kolege nije zabeležen:\n• "
                         + "\n• ".join(labels)
                         + "\n\nDa biste ipak potpisali, upišite razlog (čuva se u evidenciji):", "", parent,
                         ok_text="Potpiši uz razlog")


def sign_check(win) -> bool:
    """In the sign-out chain: True = go on signing. Marks which answered requests go into the signed text."""
    win._sl_pass = None
    try:
        found = SL.sign_need(win.db.conn, getattr(win, "case_id", None), win.protocol, win.answers)
        block = SL.mode(win.db) == SL.BLOCK
    except storage.Errors:
        return True
    if not found:
        return True
    labels = [SL.rule_label(r, win.protocols) for r in found]
    if block:
        QMessageBox.warning(win, "Obavezno drugo čitanje",
                            "Za ovaj slučaj je propisano obavezno drugo čitanje:\n• " + "\n• ".join(labels)
                            + "\n\nIzveštaj se potpisuje kada kolega odgovori na zahtev „Obavezno drugo čitanje” "
                            "(Drugo mišljenje ▾ → Traži drugo mišljenje…).")
        return False
    while True:
        d = PassDialog(labels, win)
        if not d.exec():
            return False
        reason = " ".join(d.text().split())
        if len(reason) >= SL.MIN_REASON:
            break
        QMessageBox.information(win, "Obavezno drugo čitanje", "Upišite razlog (bar nekoliko reči).")
    win._sl_pass = (found, reason)
    return True


def signing_record(win):
    """SO1: written by CaseDB.save in the transaction of the signature – which answered requests the signed text
    names (SL.mark_signed; before, these marks were written before the password and stayed when signing was
    cancelled) and the reason of a signature without the required second reading."""
    passed, user, protocols = getattr(win, "_sl_pass", None), _user(win), getattr(win, "protocols", None)
    try:
        printed = bool(report_line(win))
    except storage.Errors:
        printed = False

    def record(conn, case_id: int) -> None:
        SL.mark_signed(conn, case_id, printed)
        if passed:
            SL.record_pass(conn, case_id, passed[0], passed[1], protocols, user)
    return record


def after_signed(win) -> None:
    win._sl_pass = None
    refresh(win)


def signing_cancelled(win) -> None:
    win._sl_pass = None


# ---------------------------------------------------------------- the Administrator
class RuleDialog(QDialog):
    """A new rule: a protocol group or one protocol, optionally a choice item and its value."""

    def __init__(self, protocols: dict, parent=None):
        super().__init__(parent)
        self.protocols = protocols
        self.setWindowTitle("Novo pravilo – obavezno drugo čitanje")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.by_group = QRadioButton("Grupa protokola")
        self.by_protocol = QRadioButton("Jedan protokol")
        self.by_group.setChecked(True)
        g = QHBoxLayout()
        g.addWidget(self.by_group)
        g.addWidget(self.by_protocol)
        g.addStretch(1)
        form.addRow("Važi za:", g)
        self.category = QComboBox()
        for c in sorted({p.category for p in protocols.values()}):
            self.category.addItem(c, c)
        form.addRow("Grupa:", self.category)
        self.protocol = QComboBox()
        for p in sorted(protocols.values(), key=lambda p: p.title):
            self.protocol.addItem(p.title, p.id)
        form.addRow("Protokol:", self.protocol)
        self.item = QComboBox()
        form.addRow("Polje (nije obavezno):", self.item)
        self.option = QComboBox()
        form.addRow("Vrednost:", self.option)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.by_group.toggled.connect(self._sync)
        self.protocol.currentIndexChanged.connect(self._fill_items)
        self.item.currentIndexChanged.connect(self._fill_options)
        self._fill_items()
        self._sync()
        self.resize(620, 260)

    def _sync(self, _on=False) -> None:
        group = self.by_group.isChecked()
        self.category.setEnabled(group)
        for w in (self.protocol, self.item):
            w.setEnabled(not group)
        self.option.setEnabled(not group and self.item.currentData() is not None)

    def _fill_items(self, _i=None) -> None:
        from ..engine import CHOICE, MULTI
        self.item.blockSignals(True)
        self.item.clear()
        self.item.addItem("— svi slučajevi protokola —", None)
        p = self.protocols.get(self.protocol.currentData())
        if p is not None:
            for it in p.items():
                if it.type in (CHOICE, MULTI) and it.options:
                    self.item.addItem(it.label[:90], it.id)
        self.item.blockSignals(False)
        self._fill_options()

    def _fill_options(self, _i=None) -> None:
        self.option.clear()
        p = self.protocols.get(self.protocol.currentData())
        iid = self.item.currentData()
        if p is not None and iid:
            for o in p.item(iid).options:
                self.option.addItem(o.label[:90], o.id)
        self.option.setEnabled(not self.by_group.isChecked() and iid is not None)

    def values(self) -> dict:
        if self.by_group.isChecked():
            return {"category": self.category.currentData()}
        out = {"protocol_id": self.protocol.currentData()}
        if self.item.currentData():
            out.update(item_id=self.item.currentData(), option_id=self.option.currentData())
        return out


class AdminDialog(QDialog):
    """Podešavanja → „Druga mišljenja…”: the requests of a period (Excel), the rules, the two settings."""

    def __init__(self, db, protocols: dict, user=None, parent=None):
        super().__init__(parent)
        self.db, self.protocols, self.user = db, protocols, user
        self.recs: list[dict] = []
        self.setWindowTitle("Druga mišljenja")
        lay = QVBoxLayout(self)
        tabs = self.tabs = QTabWidget()
        lay.addWidget(tabs, 1)
        # requests
        page = QWidget()
        pl = QVBoxLayout(page)
        row = QHBoxLayout()
        today = date.today()
        self.d_from = QDateEdit(QDate(today.year, 1, 1))
        self.d_to = QDateEdit(QDate(today.year, today.month, today.day))
        for d in (self.d_from, self.d_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd.MM.yyyy.")
        row.addWidget(QLabel("Od:"))
        row.addWidget(self.d_from)
        row.addWidget(QLabel("Do:"))
        row.addWidget(self.d_to)
        self.kind = QComboBox()
        self.kind.addItem("Sve vrste", None)
        for k, v in SL.KINDS.items():
            self.kind.addItem(v, k)
        row.addWidget(self.kind)
        show = QPushButton("Prikaži")
        show.clicked.connect(self.load)
        row.addWidget(show)
        row.addStretch(1)
        self.excel_btn = QPushButton("Izvoz u Excel…")
        self.excel_btn.clicked.connect(lambda: self.export())
        row.addWidget(self.excel_btn)
        pl.addLayout(row)
        self.count = QLabel()
        pl.addWidget(self.count)
        self.table = QTableWidget(0, len(SL.HEADER))
        self.table.setHorizontalHeaderLabels(SL.HEADER)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        pl.addWidget(self.table, 1)
        tabs.addTab(page, "Zahtevi")
        # rules
        page2 = QWidget()
        rl = QVBoxLayout(page2)
        hint = QLabel("Slučajevi za koje je propisano obavezno drugo čitanje. Lista je prazna dok je ne popunite. "
                      "Kada se pravilo odnosi na slučaj bez odgovorenog zahteva „Obavezno drugo čitanje”, potpis "
                      "prikazuje upozorenje (ili ga ne dozvoljava, prema podešavanju ispod).")
        hint.setWordWrap(True)
        rl.addWidget(hint)
        self.rule_list = QListWidget()
        rl.addWidget(self.rule_list, 1)
        rrow = QHBoxLayout()
        add = QPushButton("Dodaj pravilo…")
        add.clicked.connect(self.add_rule)
        self.remove_btn = QPushButton("Ukloni pravilo")
        self.remove_btn.clicked.connect(self.remove_rule)
        rrow.addWidget(add)
        rrow.addWidget(self.remove_btn)
        rrow.addStretch(1)
        rl.addLayout(rrow)
        box = QGroupBox("Podešavanja")
        bl = QVBoxLayout(box)
        self.block_box = QCheckBox("Ne dozvoli potpis bez obaveznog drugog čitanja (umesto upozorenja sa razlogom)")
        self.print_box = QCheckBox(f"Štampaj na izveštaju red „{SL.REPORT_LINE}” sa imenom drugog patologa")
        self.print_box.setToolTip("Važi za izveštaje potpisane od uključivanja; potpisani izveštaji se ne menjaju.")
        bl.addWidget(self.block_box)
        bl.addWidget(self.print_box)
        save = QPushButton("Sačuvaj podešavanja")
        save.clicked.connect(self.save_settings)
        srow = QHBoxLayout()
        srow.addStretch(1)
        srow.addWidget(save)
        bl.addLayout(srow)
        rl.addWidget(box)
        tabs.addTab(page2, "Pravila i podešavanja")
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        brow = QHBoxLayout()
        brow.addStretch(1)
        brow.addWidget(close)
        lay.addLayout(brow)
        self.resize(1100, 600)
        self.block_box.setChecked(SL.mode(db) == SL.BLOCK)
        self.print_box.setChecked(SL.prints(db))
        self.load_rules()
        self.load()

    def _range(self) -> tuple[str, str]:
        return self.d_from.date().toString("yyyy-MM-dd"), self.d_to.date().toString("yyyy-MM-dd")

    def load(self) -> None:
        ok, recs = guarded(self, "Druga mišljenja", SL.period, self.db.conn, *self._range(), self.user)
        if not ok:
            return
        kind = self.kind.currentData()
        self.recs = [r for r in recs if kind is None or r["kind"] == kind]
        rows = SL.table_rows(self.recs)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for c, v in enumerate(r):
                self.table.setItem(i, c, QTableWidgetItem(v))
        self.table.resizeColumnsToContents()
        self.count.setText(f"Zahteva: {len(rows)}")
        self.excel_btn.setEnabled(bool(rows))

    def export(self, path: str | None = None) -> bool:
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel", "druga_misljenja.xlsx", "Excel (*.xlsx)")
            if not path:
                return False
        ok, passes = guarded(self, "Druga mišljenja", SL.passes, self.db.conn, *self._range(), self.user)
        if not ok:
            return False
        try:
            SL.to_xlsx(path, self.recs, passes)
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, "Izvoz u Excel", xlsx_out.failure(e))
            return False
        return True

    def load_rules(self) -> None:
        self.rule_list.clear()
        try:
            rules = SL.rules(self.db.conn)
        except storage.Errors:
            return
        for r in rules:
            it = QListWidgetItem(SL.rule_label(r, self.protocols))
            it.setData(Qt.UserRole, r["id"])
            self.rule_list.addItem(it)
        self.remove_btn.setEnabled(bool(rules))

    def add_rule(self) -> bool:
        d = RuleDialog(self.protocols, self)
        if not d.exec():
            return False
        ok, _ = guarded(self, "Pravilo", SL.add_rule, self.db.conn, protocols=self.protocols, user=self.user,
                        **d.values())
        self.load_rules()
        return ok

    def remove_rule(self) -> None:
        it = self.rule_list.currentItem()
        if it is None:
            return
        if QMessageBox.question(self, "Pravilo", f"Ukloniti pravilo „{it.text()}”?") != QMessageBox.Yes:
            return
        guarded(self, "Pravilo", SL.remove_rule, self.db.conn, it.data(Qt.UserRole), self.user)
        self.load_rules()

    def save_settings(self) -> bool:
        ok, _ = guarded(self, "Podešavanja", SL.set_settings, self.db.conn, self.block_box.isChecked(),
                        self.print_box.isChecked(), self.user)
        return ok


def show_admin(win) -> None:
    if not win._settings_allowed():
        return
    AdminDialog(win.db, win.protocols, _user(win), win).exec()
