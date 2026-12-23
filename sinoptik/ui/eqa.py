"""„Spoljašnja kontrola kvaliteta (EQA)” in the windows (L9; the rules are in sinoptik/eqa.py).

- The laboratory board's toolbar: „EQA…” (next to „Aparati…”); with rounds whose deadline is near or passed it reads
  „EQA (N)…” – a quiet counter, no pop-ups. It refreshes by itself once a minute and after the register closes.
- The register (EqaDialog): filters (scheme, area, year, status, result class, text), the list of rounds, the line
  of rounds due, „Novo kolo…”, „Otvori…”, „Obriši” (Administrator, a round without a result), „Pregled po godini…”,
  „Izvoz u Excel…”, „Šeme…” and, for the Administrator, „Podešavanja…”.
- A round (RoundDialog): every field, documents (blobs in the database), the history of result changes, „Zatvori
  kolo” / „Ponovo otvori” and, for a borderline or unsatisfactory result, „Upiši kao neusaglašenost…” – only when the
  non-conformance log (sinoptik/ui/nonconformance.py, draft PR 106) is present in this build.
Whoever only reads (a technician not named by the Administrator) sees everything and changes nothing.
No colours here: the windows use the theme of the program (tone "warn").
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QCompleter, QDateEdit, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
                               QPushButton, QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget)

from .. import eqa as E
from .. import storage
from .. import documents as D
from .. import xlsx_out
from . import theme
from .lab_window import DB_AWAY, PlainDialog
from . import dbguard

REFRESH_MS = 60_000


def guarded(parent, title: str, fn, *args, **kw) -> tuple[bool, object]:
    """(True, result) or (False, None) after the user was told why not."""
    try:
        return True, fn(*args, **kw)
    except E.EqaError as e:
        QMessageBox.warning(parent, title, str(e))
    except storage.Errors:
        QMessageBox.information(parent, title, DB_AWAY)
    return False, None


def nc_open_entry():
    """ui.nonconformance.open_entry when the non-conformance log is part of this build, else None."""
    try:
        from . import nonconformance as nc_ui  # noqa: PLC0415 - optional module (draft PR 106)
    except ImportError:
        return None
    fn = getattr(nc_ui, "open_entry", None)
    return fn if callable(fn) else None


# ---------------------------------------------------------------- the board's hook
def install(board, toolbar, before=None) -> QAction:
    """Puts „EQA…” on the board's toolbar (lab_window.LabWindow._build) and starts its quiet counter."""
    a = QAction(E.BUTTON, board)
    a.setToolTip(E.BUTTON_TIP)
    a.triggered.connect(lambda: open_register(board))
    if before is not None:
        toolbar.insertAction(before, a)
    else:
        toolbar.addAction(a)
    board.a_eqa = a
    timer = board.eqa_timer = QTimer(board)
    timer.setInterval(REFRESH_MS)
    timer.timeout.connect(dbguard.unless_away(lambda: update_board(board)))   # H1
    timer.start()
    return a


def update_board(board) -> None:
    """Visible to whoever works at the board (lab_work); the text carries the number of rounds due."""
    a = getattr(board, "a_eqa", None)
    if a is None:
        return
    user = getattr(board, "user", None)
    shown = E.may_read(user)
    a.setVisible(shown)
    if not shown:
        return
    try:
        n = E.count_due(board.db.conn)
    except Exception:  # noqa: BLE001 - the share is away for a moment; the board says so itself
        return
    a.setText(f"EQA ({n})…" if n else E.BUTTON)
    a.setToolTip(E.BUTTON_TIP + (f"\n{E.due_text(n)} (rok za {E.warn_days(board.db.conn)} dana ili prošao)"
                                 if n else ""))


def open_register(board) -> None:
    if not getattr(board, "can_act", True) or not E.may_read(getattr(board, "user", None)):
        return
    EqaDialog(board.db, board.user, board).exec()
    update_board(board)


# ---------------------------------------------------------------- small widgets
class DateField(QWidget):
    """An optional date: a tick and a date (unticked = no date)."""

    def __init__(self, iso: str | None = None, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.on = QCheckBox()
        self.edit = QDateEdit()
        self.edit.setCalendarPopup(True)
        self.edit.setDisplayFormat("dd.MM.yyyy.")
        lay.addWidget(self.on)
        lay.addWidget(self.edit)
        lay.addStretch(1)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.on.toggled.connect(self.edit.setEnabled)
        self.set_value(iso)

    def set_value(self, iso: str | None) -> None:
        self.on.setChecked(bool(iso))
        self.edit.setEnabled(bool(iso))
        self.edit.setDate(QDate.fromString(iso, Qt.ISODate) if iso else QDate.currentDate())

    def value(self) -> str | None:
        return self.edit.date().toString(Qt.ISODate) if self.on.isChecked() else None

    def setReadOnly(self, ro: bool) -> None:  # noqa: N802 - Qt naming
        self.on.setEnabled(not ro)
        self.edit.setReadOnly(ro)


def _completer(widget: QLineEdit, words: list[str]) -> None:
    if words:
        c = QCompleter(words, widget)
        c.setCaseSensitivity(Qt.CaseInsensitive)
        c.setFilterMode(Qt.MatchContains)
        widget.setCompleter(c)


def _item(text, data=None) -> QTableWidgetItem:
    it = QTableWidgetItem("" if text is None else str(text))
    if data is not None:
        it.setData(Qt.UserRole, data)
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    return it


# ---------------------------------------------------------------- one round
class RoundDialog(QDialog):
    """A round: every field, documents, history; save, close, reopen, non-conformance entry."""

    @dbguard.opening()
    def __init__(self, db, user, round_id: int | None = None, parent=None, scheme_id: int | None = None):
        super().__init__(parent)
        self.db, self.user, self.round_id = db, user, round_id
        self.manage = E.may_manage(db.conn, user)
        self.r = E.get_round(db.conn, round_id) if round_id else None
        self.setWindowTitle(f"{E.ONE} – " + (f"kolo {self.r['round_code']}" if self.r else "novo kolo"))
        self.resize(760, 720)
        lay = QVBoxLayout(self)
        self.state = QLabel()
        self.state.setWordWrap(True)
        lay.addWidget(self.state)
        tabs = self.tabs = QTabWidget()
        lay.addWidget(tabs, 1)

        # --- the round
        page = QWidget()
        form = QFormLayout(page)
        self.scheme = QComboBox()
        for s in E.schemes(db.conn):
            if s["active"] or (self.r and s["id"] == self.r["scheme_id"]) or s["id"] == scheme_id:
                self.scheme.addItem(s["name"] + ("" if s["active"] else " (van upotrebe)"), s["id"])
        form.addRow("Šema:", self.scheme)
        self.round_code = QLineEdit()
        self.round_code.setPlaceholderText("npr. Run 72, 2026/2, B3")
        form.addRow("Oznaka kola:", self.round_code)
        self.topic = QLineEdit()
        self.topic.setPlaceholderText("marker, bojenje ili tema (npr. HER2, PAS, Ki-67)")
        abs_ = E.antibody_suggestions(db.conn)
        self._antibodies = {a["name"].casefold(): a for a in abs_}
        _completer(self.topic, sorted({*E.used_values(db.conn, "topic"), *(a["name"] for a in abs_)}, key=str.casefold))
        form.addRow("Marker / tema:", self.topic)
        self.received = DateField()
        form.addRow("Primljeno:", self.received)
        self.deadline = DateField()
        form.addRow("Rok za slanje:", self.deadline)
        self.sent = DateField()
        form.addRow("Poslato:", self.sent)
        self.responsible = QLineEdit()
        names = [u.display for u in db.users.all() if u.active and (u.can("lab_work") or u.can(E.PERMISSION))]
        _completer(self.responsible, sorted({*names, *E.used_values(db.conn, "responsible")}, key=str.casefold))
        form.addRow("Odgovorna osoba:", self.responsible)
        proto = QGroupBox("Protokol koji je laboratorija koristila")
        pform = QFormLayout(proto)
        self.antibody = QLineEdit()
        _completer(self.antibody, [a["name"] for a in abs_])
        self.antibody.editingFinished.connect(self._antibody_picked)
        pform.addRow("Antitelo / bojenje:", self.antibody)
        self.clone = QLineEdit()
        _completer(self.clone, E.used_values(db.conn, "clone"))
        pform.addRow("Klon:", self.clone)
        self.dilution = QLineEdit()
        _completer(self.dilution, E.used_values(db.conn, "dilution"))
        pform.addRow("Razblaženje:", self.dilution)
        self.platform = QLineEdit()
        _completer(self.platform, E.used_values(db.conn, "platform"))
        pform.addRow("Platforma / aparat:", self.platform)
        form.addRow(proto)
        tabs.addTab(page, "Kolo")

        # --- the result
        page = QWidget()
        form = QFormLayout(page)
        self.result_at = DateField()
        form.addRow("Rezultat stigao:", self.result_at)
        self.result_class = QComboBox()
        self.result_class.addItem("— nije upisana —", None)
        for k, v in E.CLASSES.items():
            self.result_class.addItem(v, k)
        self.result_class.currentIndexChanged.connect(self._update_state)
        form.addRow("Ocena:", self.result_class)
        self.result_text = QPlainTextEdit()
        self.result_text.setPlaceholderText("rezultat rečima šeme (npr. „Good”, „Borderline – weak staining”)")
        self.result_text.setFixedHeight(64)
        form.addRow("Rezultat (tekst šeme):", self.result_text)
        self.comment = QPlainTextEdit()
        self.comment.setFixedHeight(80)
        form.addRow("Komentar ocenjivača:", self.comment)
        self.cause = QPlainTextEdit()
        self.cause.setFixedHeight(64)
        self.l_cause = QLabel("Uzrok:")
        form.addRow(self.l_cause, self.cause)
        self.action = QPlainTextEdit()
        self.action.setFixedHeight(64)
        self.l_action = QLabel("Korektivna mera:")
        form.addRow(self.l_action, self.action)
        self.need_line = QLabel()
        self.need_line.setWordWrap(True)
        theme.set_tone(self.need_line, "warn")
        form.addRow(self.need_line)
        tabs.addTab(page, "Rezultat")

        # --- documents
        page = QWidget()
        dlay = QVBoxLayout(page)
        self.docs = QListWidget()
        self.docs.itemDoubleClicked.connect(lambda _i: self.open_document())
        dlay.addWidget(self.docs, 1)
        row = QHBoxLayout()
        self.b_doc_add = QPushButton("Dodaj dokument…")
        self.b_doc_add.clicked.connect(self.add_document)
        self.b_doc_open = QPushButton("Otvori")
        self.b_doc_open.clicked.connect(self.open_document)
        self.b_doc_save = QPushButton("Sačuvaj kao…")
        self.b_doc_save.clicked.connect(self.save_document)
        self.b_doc_remove = QPushButton("Ukloni")
        self.b_doc_remove.clicked.connect(self.remove_document)
        for b in (self.b_doc_add, self.b_doc_open, self.b_doc_save, self.b_doc_remove):
            row.addWidget(b)
        row.addStretch(1)
        dlay.addLayout(row)
        self.docs_note = QLabel("Dokumenti (npr. izveštaj sa rezultatom u PDF-u) čuvaju se u bazi; prvo sačuvajte "
                                "kolo.")
        self.docs_note.setWordWrap(True)
        theme.set_tone(self.docs_note, "muted")
        dlay.addWidget(self.docs_note)
        self.docs_tab = tabs.addTab(page, "Dokumenti")

        # --- history
        page = QWidget()
        hlay = QVBoxLayout(page)
        self.hist = QListWidget()
        hlay.addWidget(self.hist)
        self.hist_tab = tabs.addTab(page, "Istorija izmena")

        # --- buttons
        row = QHBoxLayout()
        self.b_nc = QPushButton("Upiši kao neusaglašenost…")
        self.b_nc.setToolTip("Otvara upis u evidenciju neusaglašenosti sa podacima ovog kola")
        self.b_nc.clicked.connect(self.make_nc)
        self.b_close = QPushButton("Zatvori kolo")
        self.b_close.clicked.connect(self.close_round)
        self.b_reopen = QPushButton("Ponovo otvori")
        self.b_reopen.clicked.connect(self.reopen_round)
        row.addWidget(self.b_nc)
        row.addWidget(self.b_close)
        row.addWidget(self.b_reopen)
        row.addStretch(1)
        self.b_save = QPushButton("Sačuvaj")
        self.b_save.clicked.connect(self.save)
        self.b_cancel = QPushButton("Zatvori")
        self.b_cancel.clicked.connect(self.reject)
        row.addWidget(self.b_save)
        row.addWidget(self.b_cancel)
        lay.addLayout(row)
        self.changed = False
        self._fill(scheme_id)

    # ------------------------------------------------------------ helpers
    def _antibody_picked(self) -> None:
        a = self._antibodies.get(self.antibody.text().strip().casefold())
        if a and not self.clone.text().strip() and a.get("clone"):
            self.clone.setText(a["clone"])

    def _texts(self) -> dict:
        return {"scheme_id": self.scheme.currentData(), "round_code": self.round_code.text(),
                "topic": self.topic.text(), "received": self.received.value(), "deadline": self.deadline.value(),
                "sent": self.sent.value(), "result_at": self.result_at.value(),
                "result_text": self.result_text.toPlainText(), "result_class": self.result_class.currentData(),
                "comment": self.comment.toPlainText(), "antibody": self.antibody.text(), "clone": self.clone.text(),
                "dilution": self.dilution.text(), "platform": self.platform.text(),
                "responsible": self.responsible.text(), "cause": self.cause.toPlainText(),
                "corrective_action": self.action.toPlainText()}

    def _fill(self, scheme_id: int | None = None) -> None:
        r = self.r or {}
        i = self.scheme.findData(r.get("scheme_id") or scheme_id)
        self.scheme.setCurrentIndex(max(0, i))
        self.round_code.setText(r.get("round_code") or "")
        self.topic.setText(r.get("topic") or "")
        self.received.set_value(r.get("received") or (None if self.r else date.today().isoformat()))
        self.deadline.set_value(r.get("deadline"))
        self.sent.set_value(r.get("sent"))
        self.responsible.setText(r.get("responsible") or ("" if self.r or self.user is None else self.user.display))
        self.antibody.setText(r.get("antibody") or "")
        self.clone.setText(r.get("clone") or "")
        self.dilution.setText(r.get("dilution") or "")
        self.platform.setText(r.get("platform") or "")
        self.result_at.set_value(r.get("result_at"))
        self.result_class.setCurrentIndex(max(0, self.result_class.findData(r.get("result_class"))))
        self.result_text.setPlainText(r.get("result_text") or "")
        self.comment.setPlainText(r.get("comment") or "")
        self.cause.setPlainText(r.get("cause") or "")
        self.action.setPlainText(r.get("corrective_action") or "")
        self.docs.clear()
        if self.round_id:
            for d in E.documents(self.db.conn, self.round_id):
                it = QListWidgetItem(f"{d['name']}  ·  {E.size_text(d['size'])}  ·  {E.when_text(d['added_at'])}"
                                     f"  ·  {d['added_by'] or ''}")
                it.setData(Qt.UserRole, d["id"])
                self.docs.addItem(it)
        self.hist.clear()
        if self.round_id:
            for h in E.history(self.db.conn, self.round_id):
                self.hist.addItem(E.history_line(h))
        self._update_state()

    def _update_state(self, _i=None) -> None:
        r = self.r or {}
        closed = r.get("status") == "zatvoreno"
        editable = self.manage and not closed
        for w in (self.round_code, self.topic, self.responsible, self.antibody, self.clone, self.dilution,
                  self.platform):
            w.setReadOnly(not editable)
        for w in (self.result_text, self.comment, self.cause, self.action):
            w.setReadOnly(not editable)
        for w in (self.received, self.deadline, self.sent, self.result_at):
            w.setReadOnly(not editable)
        self.scheme.setEnabled(editable)
        self.result_class.setEnabled(editable)
        cls = self.result_class.currentData()
        need = cls in E.NEEDS_ACTION
        self.l_cause.setText("Uzrok (obavezno):" if need else "Uzrok:")
        self.l_action.setText("Korektivna mera (obavezno):" if need else "Korektivna mera:")
        self.need_line.setText("Za ocenu „granično” ili „nezadovoljavajuće” kolo se zatvara tek kada su upisani uzrok "
                               "i korektivna mera." if need else "")
        self.need_line.setVisible(need)
        has_id = bool(self.round_id)
        self.b_save.setVisible(editable)
        self.b_close.setVisible(self.manage and has_id and not closed)
        self.b_reopen.setVisible(self.manage and has_id and closed)
        nc = nc_open_entry()
        self.b_nc.setVisible(bool(nc) and self.manage and has_id and (r.get("result_class") in E.NEEDS_ACTION))
        self.b_nc.setEnabled(not r.get("nc_id"))
        if r.get("nc_id"):
            self.b_nc.setToolTip(f"Neusaglašenost je već upisana (br. {r['nc_id']}).")
        self.b_doc_add.setEnabled(self.manage and has_id)
        self.b_doc_remove.setEnabled(self.manage and has_id and not closed)
        self.docs_note.setVisible(not has_id)
        if not self.r:
            self.state.setText("Novo kolo." if self.manage else "")
            theme.set_tone(self.state, None)
            return
        st = E.STATUSES.get(r["status"], r["status"])
        bits = [f"<b>{st}</b>"]
        if r["status"] == "primljeno" and r.get("deadline"):
            bits.append(f"rok za slanje {E.date_text(r['deadline'])} ({E.deadline_text(r)})")
        if r.get("nc_id"):
            bits.append(f"neusaglašenost br. {r['nc_id']}")
        if not self.manage:
            bits.append("samo pregled – registar vode administrator i osobe koje on odredi")
        self.state.setText(" · ".join(bits))
        late = r["status"] == "primljeno" and r.get("deadline") and r["deadline"] < date.today().isoformat()
        theme.set_tone(self.state, "warn" if late else None)

    def _reload(self) -> None:
        if self.round_id:
            self.r = E.get_round(self.db.conn, self.round_id)
            if self.r is None:
                QMessageBox.information(self, E.ONE, "Kolo je obrisano na drugom računaru.")
                self.done(QDialog.Accepted if self.changed else QDialog.Rejected)
                return
            self.setWindowTitle(f"{E.ONE} – kolo {self.r['round_code']}")
        self._fill()

    def _dirty(self) -> bool:
        if not self.manage or (self.r and self.r.get("status") == "zatvoreno"):
            return False
        now = self._texts()
        if not self.r:
            return bool(now["round_code"].strip())
        for k, v in now.items():
            old = self.r.get(k)
            if (str(old).strip() if old not in (None, "") else "") != (str(v).strip() if v not in (None, "") else ""):
                return True
        return False

    # ------------------------------------------------------------ actions
    def save(self) -> bool:
        ok, rid = guarded(self, E.ONE, E.save_round, self.db.conn, self.user, self.round_id,
                          opened=self.r if self.round_id else None, **self._texts())   # C42S: as it was opened
        if not ok:
            return False
        self.round_id, self.changed = rid, True
        self._reload()
        return True

    def close_round(self) -> None:
        if self._dirty() and not self.save():
            return
        ok, _ = guarded(self, E.ONE, E.close_round, self.db.conn, self.user, self.round_id)
        if ok:
            self.changed = True
            self._reload()

    def reopen_round(self) -> None:
        ok, _ = guarded(self, E.ONE, E.reopen_round, self.db.conn, self.user, self.round_id)
        if ok:
            self.changed = True
            self._reload()

    def make_nc(self) -> None:
        fn = nc_open_entry()
        if fn is None or not self.round_id:
            return
        if self._dirty() and not self.save():
            return
        r = self.r
        try:
            nc_id = fn(self, self.db, self.user, place=E.nc_place(r), description=E.nc_description(r),
                       source=E.NC_SOURCE)
        except TypeError:          # an older signature: only what every version takes
            nc_id = fn(self, self.db, self.user, description=E.nc_description(r))
        if nc_id:
            ok, _ = guarded(self, E.ONE, E.set_nc, self.db.conn, self.user, self.round_id, int(nc_id))
            if ok:
                self.changed = True
                self._reload()

    def _doc_id(self) -> int | None:
        it = self.docs.currentItem()
        return it.data(Qt.UserRole) if it else None

    def add_document(self) -> None:
        if not self.round_id:
            return
        path, _f = QFileDialog.getOpenFileName(self, "Dokument kola", "", D.FILTER)     # E1: the allowed kinds only
        if not path:
            return
        try:
            data = Path(path).read_bytes()
        except OSError as e:
            QMessageBox.warning(self, E.ONE, f"Datoteka se ne može pročitati: {e}")
            return
        ok, _ = guarded(self, E.ONE, E.add_document, self.db.conn, self.user, self.round_id, Path(path).name, data)
        if ok:
            self.changed = True
            self._reload()

    def _doc(self):
        doc_id = self._doc_id()
        if doc_id is None:
            return None
        try:
            return E.document_data(self.db.conn, doc_id)
        except storage.Errors:
            QMessageBox.information(self, E.ONE, DB_AWAY)
            return None

    def open_document(self) -> None:
        d = self._doc()
        if d is None:
            return
        name, data = d
        try:                                              # E1: only an allowed document, opened by its type
            path = D.open_copy(name, data)
        except D.DocumentError as e:
            QMessageBox.warning(self, E.ONE, f"{e}\n\nDokument se može sačuvati na disk („Sačuvaj kao…”).")
            return
        except OSError as e:
            QMessageBox.warning(self, E.ONE, f"Dokument nije otvoren: {e}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def save_document(self) -> None:
        d = self._doc()
        if d is None:
            return
        name, data = d
        path, _f = QFileDialog.getSaveFileName(self, "Sačuvaj dokument", name)
        if path:
            try:
                Path(path).write_bytes(data)
            except OSError as e:
                QMessageBox.warning(self, E.ONE, f"Dokument nije sačuvan: {e}")

    def remove_document(self) -> None:
        doc_id = self._doc_id()
        if doc_id is None:
            return
        if QMessageBox.question(self, E.ONE, "Ukloniti izabrani dokument iz kola? (U istoriji ostaje zapis.)") \
                != QMessageBox.Yes:
            return
        ok, _ = guarded(self, E.ONE, E.remove_document, self.db.conn, self.user, doc_id)
        if ok:
            self.changed = True
            self._reload()

    def reject(self):
        if self._dirty():
            ans = QMessageBox.question(self, E.ONE, "Sačuvati izmene kola?",
                                       QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
            if ans == QMessageBox.Cancel:
                return
            if ans == QMessageBox.Save and not self.save():
                return
        self.done(QDialog.Accepted if self.changed else QDialog.Rejected)


# ---------------------------------------------------------------- schemes
class SchemeDialog(QDialog):
    def __init__(self, s: dict | None = None, parent=None, read_only: bool = False):
        super().__init__(parent)
        self.setWindowTitle("Šema EQA" if s else "Nova šema EQA")
        self.resize(520, 360)
        form = QFormLayout(self)
        s = s or {}
        self.name = QLineEdit(s.get("name") or "")
        form.addRow("Naziv:", self.name)
        self.provider = QLineEdit(s.get("provider") or "")
        form.addRow("Organizator:", self.provider)
        self.area = QComboBox()
        for k, v in E.AREAS.items():
            self.area.addItem(v, k)
        self.area.setCurrentIndex(max(0, self.area.findData(s.get("area") or "ihh")))
        form.addRow("Oblast:", self.area)
        self.contact = QPlainTextEdit(s.get("contact") or "")
        self.contact.setFixedHeight(60)
        form.addRow("Kontakt:", self.contact)
        self.notes = QPlainTextEdit(s.get("notes") or "")
        self.notes.setFixedHeight(60)
        form.addRow("Napomena:", self.notes)
        for w in (self.name, self.provider):
            w.setReadOnly(read_only)
        self.contact.setReadOnly(read_only)
        self.notes.setReadOnly(read_only)
        self.area.setEnabled(not read_only)
        bb = QDialogButtonBox(QDialogButtonBox.Close if read_only else QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def values(self) -> dict:
        return {"name": self.name.text(), "provider": self.provider.text(), "area": self.area.currentData(),
                "contact": self.contact.toPlainText(), "notes": self.notes.toPlainText()}


class SchemesDialog(PlainDialog):
    """„Šeme…”: the list of schemes; a manager adds, edits and takes them in or out of use."""

    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.manage = E.may_manage(db.conn, user)
        self.setWindowTitle("Šeme spoljašnje kontrole kvaliteta")
        self.resize(820, 440)
        lay = QVBoxLayout(self)
        note = QLabel("Početni spisak čestih organizatora isporučuje se uz program; nijedna šema nije u upotrebi dok "
                      "je ne uključite („U upotrebi”).")
        note.setWordWrap(True)
        theme.set_tone(note, "muted")
        lay.addWidget(note)
        t = self.table = QTableWidget(0, 4)
        t.setHorizontalHeaderLabels(["Naziv", "Organizator", "Oblast", "U upotrebi"])
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.verticalHeader().setVisible(False)
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        t.itemDoubleClicked.connect(lambda _i: self.edit())
        t.itemSelectionChanged.connect(self._enable)
        lay.addWidget(t, 1)
        row = QHBoxLayout()
        self.b_add = QPushButton("Nova šema…")
        self.b_add.clicked.connect(self.add)
        self.b_edit = QPushButton("Izmeni…" if self.manage else "Otvori…")
        self.b_edit.clicked.connect(self.edit)
        self.b_toggle = QPushButton("U upotrebi / van upotrebe")
        self.b_toggle.clicked.connect(self.toggle)
        for b in (self.b_add, self.b_edit, self.b_toggle):
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.b_add.setVisible(self.manage)
        self.b_toggle.setVisible(self.manage)
        self.load()

    def load(self, select: int | None = None) -> None:
        cur = select or self.current_id()
        self.table.setRowCount(0)
        for s in E.schemes(self.db.conn):
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.table.setItem(r, 0, _item(s["name"], s["id"]))
            self.table.setItem(r, 1, _item(s["provider"] or ""))
            self.table.setItem(r, 2, _item(E.AREAS.get(s["area"], s["area"])))
            it = _item("da" if s["active"] else "ne")
            if not s["active"]:
                theme.set_item_tone(it, "inactive")
            self.table.setItem(r, 3, it)
            if s["id"] == cur:
                self.table.selectRow(r)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self._enable()

    def current_id(self) -> int | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        return self.table.item(rows[0].row(), 0).data(Qt.UserRole)

    def _enable(self) -> None:
        has = self.current_id() is not None
        self.b_edit.setEnabled(has)
        self.b_toggle.setEnabled(has)

    def add(self) -> None:
        d = SchemeDialog(parent=self)
        while d.exec():
            ok, sid = guarded(self, "Šema", E.add_scheme, self.db.conn, self.user, **d.values())
            if ok:
                self.load(sid)
                return

    def edit(self) -> None:
        sid = self.current_id()
        s = E.scheme(self.db.conn, sid) if sid else None
        if s is None:
            return
        d = SchemeDialog(s, self, read_only=not self.manage)
        while d.exec() and self.manage:
            ok, _ = guarded(self, "Šema", E.update_scheme, self.db.conn, self.user, sid, **d.values())
            if ok:
                self.load(sid)
                return

    def toggle(self) -> None:
        sid = self.current_id()
        s = E.scheme(self.db.conn, sid) if sid else None
        if s is None:
            return
        ok, _ = guarded(self, "Šema", E.update_scheme, self.db.conn, self.user, sid, active=not s["active"])
        if ok:
            self.load(sid)


# ---------------------------------------------------------------- summary
class SummaryDialog(PlainDialog):
    """„Pregled po godini…”: per year and marker/topic, the rounds and their classes."""

    def __init__(self, db, parent=None, year: str | None = None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("EQA – pregled po godini i markeru")
        self.resize(860, 480)
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Godina:"))
        self.year = QComboBox()
        self.year.addItem("Sve godine", None)
        for y in E.years(db.conn):
            self.year.addItem(y, y)
        self.year.setCurrentIndex(max(0, self.year.findData(year)))
        self.year.currentIndexChanged.connect(self.load)
        row.addWidget(self.year)
        row.addStretch(1)
        lay.addLayout(row)
        heads = ["Godina", "Marker / tema", "Kola", *E.CLASSES.values(), "Bez ocene upisane"]
        t = self.table = QTableWidget(0, len(heads))
        t.setHorizontalHeaderLabels(heads)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        lay.addWidget(t, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)
        self.load()

    def load(self, _i=None) -> None:
        rows = E.summary(self.db.conn, self.year.currentData())
        self.table.setRowCount(0)
        for g in rows:
            r = self.table.rowCount()
            self.table.insertRow(r)
            vals = [g["year"], g["topic"], g["total"], *(g[c] for c in E.CLASSES), g["none"]]
            for c, v in enumerate(vals):
                it = _item(v if v != 0 or c < 2 else "")
                if c >= 2:
                    it.setTextAlignment(Qt.AlignCenter)
                if c in (5, 6) and v:                   # granično, nezadovoljavajuće
                    theme.set_item_tone(it, "warn")
                self.table.setItem(r, c, it)
        self.table.resizeColumnsToContents()


# ---------------------------------------------------------------- the Administrator's settings
class SettingsDialog(QDialog):
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("EQA – podešavanja")
        self.resize(460, 420)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.days = QSpinBox()
        self.days.setRange(E.MIN_WARN_DAYS, E.MAX_WARN_DAYS)
        self.days.setSuffix(" dana")
        self.days.setValue(E.warn_days(db.conn))
        form.addRow("Brojač: rok za slanje u narednih", self.days)
        lay.addLayout(form)
        lay.addWidget(QLabel("Pored administratora, registar vode (npr. šef laboratorije):"))
        self.people = QListWidget()
        chosen = set(E.managers(db.conn))
        for u in db.users.all():
            if not u.active or not u.can("lab_work") or u.can(E.PERMISSION):
                continue
            it = QListWidgetItem(f"{u.display} ({u.username}) · {u.level_label}")
            it.setData(Qt.UserRole, u.username)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if u.username in chosen else Qt.Unchecked)
            self.people.addItem(it)
        lay.addWidget(self.people, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def chosen(self) -> list[str]:
        return [self.people.item(i).data(Qt.UserRole) for i in range(self.people.count())
                if self.people.item(i).checkState() == Qt.Checked]

    def accept(self):
        ok, _ = guarded(self, "EQA – podešavanja", E.set_settings, self.db.conn, self.user,
                        days=self.days.value(), manager_names=self.chosen())
        if ok:
            super().accept()


# ---------------------------------------------------------------- the register
COLUMNS = ("Šema", "Kolo", "Marker / tema", "Primljeno", "Rok", "Poslato", "Rezultat", "Ocena", "Status",
           "Odgovorna osoba", "Dok.")


class EqaDialog(PlainDialog):
    """The register: filters, the list of rounds, the rounds due; everything else opens from here."""

    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.manage = E.may_manage(db.conn, user)
        self.admin = E.is_admin(user)
        self.setWindowTitle(E.ONE)
        self.resize(1180, 640)
        lay = QVBoxLayout(self)
        self.due_line = QLabel()
        self.due_line.setWordWrap(True)
        theme.set_tone(self.due_line, "warn")
        lay.addWidget(self.due_line)

        f = QHBoxLayout()
        self.f_scheme = QComboBox()
        self.f_area = QComboBox()
        self.f_year = QComboBox()
        self.f_status = QComboBox()
        self.f_class = QComboBox()
        self.f_text = QLineEdit()
        self.f_text.setPlaceholderText("Traži: kolo, marker, antitelo, osoba…")
        self.f_text.setClearButtonEnabled(True)
        for label, w in (("Šema:", self.f_scheme), ("Oblast:", self.f_area), ("Godina:", self.f_year),
                         ("Status:", self.f_status), ("Ocena:", self.f_class)):
            f.addWidget(QLabel(label))
            f.addWidget(w)
        f.addWidget(self.f_text, 1)
        lay.addLayout(f)
        self._fill_filters()
        for w in (self.f_scheme, self.f_area, self.f_year, self.f_status, self.f_class):
            w.currentIndexChanged.connect(lambda _i: self.load())
        dbguard.on_typing(self, self.f_text, self.load)          # H1: one read after the typing stops

        t = self.table = QTableWidget(0, len(COLUMNS))
        t.setHorizontalHeaderLabels(COLUMNS)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.itemDoubleClicked.connect(lambda _i: self.open_round())
        t.itemSelectionChanged.connect(self._enable)
        lay.addWidget(t, 1)
        self.count_line = QLabel()
        theme.set_tone(self.count_line, "muted")
        lay.addWidget(self.count_line)

        row = QHBoxLayout()
        self.b_new = QPushButton("Novo kolo…")
        self.b_new.clicked.connect(self.new_round)
        self.b_open = QPushButton("Otvori…")
        self.b_open.clicked.connect(self.open_round)
        self.b_delete = QPushButton("Obriši")
        self.b_delete.setToolTip("Samo kolo bez rezultata (upisano greškom) – administrator")
        self.b_delete.clicked.connect(self.delete_round)
        self.b_summary = QPushButton("Pregled po godini…")
        self.b_summary.clicked.connect(self.show_summary)
        self.b_export = QPushButton("Izvoz u Excel…")
        self.b_export.clicked.connect(self.export)
        self.b_schemes = QPushButton("Šeme…")
        self.b_schemes.clicked.connect(self.show_schemes)
        self.b_settings = QPushButton("Podešavanja…")
        self.b_settings.clicked.connect(self.show_settings)
        for b in (self.b_new, self.b_open, self.b_delete, self.b_summary, self.b_export, self.b_schemes,
                  self.b_settings):
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.b_new.setVisible(self.manage)
        self.b_delete.setVisible(self.admin)
        self.b_settings.setVisible(self.admin)
        if not self.manage:
            ro = QLabel("Samo pregled: registar vode administrator i osobe koje on odredi.")
            theme.set_tone(ro, "muted")
            lay.insertWidget(1, ro)
        self.rows: list[dict] = []
        self.load()

    def _fill_filters(self) -> None:
        keep = {w: w.currentData() for w in (self.f_scheme, self.f_area, self.f_year, self.f_status, self.f_class)}
        for w in keep:
            w.blockSignals(True)
            w.clear()
        self.f_scheme.addItem("Sve", None)
        for s in E.schemes(self.db.conn):
            self.f_scheme.addItem(s["name"] + ("" if s["active"] else " (van upotrebe)"), s["id"])
        self.f_area.addItem("Sve", None)
        for k, v in E.AREAS.items():
            self.f_area.addItem(v, k)
        self.f_year.addItem("Sve", None)
        for y in E.years(self.db.conn):
            self.f_year.addItem(y, y)
        self.f_status.addItem("Sva", None)
        self.f_status.addItem("Otvorena (nisu zatvorena)", "otvoreno")
        for k, v in E.STATUSES.items():
            self.f_status.addItem(v, k)
        self.f_class.addItem("Sve", None)
        for k, v in E.CLASSES.items():
            self.f_class.addItem(v, k)
        self.f_class.addItem("— nije upisana —", "-")
        for w, v in keep.items():
            w.setCurrentIndex(max(0, w.findData(v)))
            w.blockSignals(False)

    def filters(self) -> dict:
        return {"scheme_id": self.f_scheme.currentData(), "area": self.f_area.currentData(),
                "year": self.f_year.currentData(), "status": self.f_status.currentData(),
                "result_class": self.f_class.currentData(), "text": self.f_text.text()}

    def load(self, select: int | None = None) -> None:
        dbguard.settle(self)
        cur = select or self.current_id()
        try:
            self.rows = E.rounds(self.db.conn, **self.filters())
            due = E.due(self.db.conn)
            days = E.warn_days(self.db.conn)
            total = self.db.conn.execute("SELECT COUNT(*) FROM eqa_rounds").fetchone()[0]
        except storage.Errors:
            self.count_line.setText(DB_AWAY)
            return
        if due:
            items = ", ".join(f"{d['scheme_name']} {d['round_code']} ({E.deadline_text(d)})" for d in due[:6])
            more = f" i još {len(due) - 6}" if len(due) > 6 else ""
            self.due_line.setText(f"{E.due_text(len(due))} (rok za {days} dana ili prošao): {items}{more}")
        self.due_line.setVisible(bool(due))
        due_ids = {d["id"] for d in due}
        t = self.table
        t.setRowCount(0)
        for r in self.rows:
            i = t.rowCount()
            t.insertRow(i)
            vals = (r["scheme_name"] or "", r["round_code"], r["topic"] or "", E.date_text(r["received"]),
                    E.date_text(r["deadline"]), E.date_text(r["sent"]), r["result_text"] or "",
                    E.CLASSES.get(r["result_class"] or "", ""), E.STATUSES.get(r["status"], r["status"]),
                    r["responsible"] or "", str(r["documents"] or "") if r["documents"] else "")
            for c, v in enumerate(vals):
                it = _item(v.splitlines()[0] if c == 6 and v else v, r["id"] if c == 0 else None)
                if c == 4 and r["id"] in due_ids:
                    theme.set_item_tone(it, "warn")
                if c == 7 and r["result_class"] in E.NEEDS_ACTION:
                    theme.set_item_tone(it, "warn")
                if c == 8 and r["status"] == "zatvoreno":
                    theme.set_item_tone(it, "muted")
                t.setItem(i, c, it)
            if r["id"] == cur:
                t.selectRow(i)
        t.resizeColumnsToContents()
        t.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        self.count_line.setText(f"Prikazano {len(self.rows)} od {total} kola." if total else
                                "Još nema upisanih kola." + (" Prvo uključite šemu („Šeme…”), pa „Novo kolo…”."
                                                             if self.manage else ""))
        self._enable()

    def current_id(self) -> int | None:
        sel = self.table.selectionModel()
        rows = sel.selectedRows() if sel else []
        if not rows:
            return None
        return self.table.item(rows[0].row(), 0).data(Qt.UserRole)

    @dbguard.quietly("EQA")
    def _enable(self) -> None:
        rid = self.current_id()
        self.b_open.setEnabled(rid is not None)
        r = next((x for x in self.rows if x["id"] == rid), None)
        self.b_delete.setEnabled(bool(r) and not (r["result_class"] or r["result_text"] or r["result_at"])
                                 and r["status"] != "zatvoreno")
        self.b_new.setEnabled(bool(E.schemes(self.db.conn, active_only=True)))
        if not self.b_new.isEnabled():
            self.b_new.setToolTip("Nijedna šema nije u upotrebi – uključite je u „Šeme…”.")
        else:
            self.b_new.setToolTip("")

    def new_round(self) -> None:
        d = RoundDialog(self.db, self.user, None, self, scheme_id=self.f_scheme.currentData())
        d.exec()
        if d.round_id:
            self._fill_filters()
            self.load(d.round_id)

    def open_round(self) -> None:
        rid = self.current_id()
        if rid is None:
            return
        d = RoundDialog(self.db, self.user, rid, self)
        d.exec()
        self._fill_filters()
        self.load(rid)

    def delete_round(self) -> None:
        rid = self.current_id()
        if rid is None:
            return
        if QMessageBox.question(self, E.ONE, "Obrisati izabrano kolo (upisano greškom)?") != QMessageBox.Yes:
            return
        ok, _ = guarded(self, E.ONE, E.delete_round, self.db.conn, self.user, rid)
        if ok:
            self._fill_filters()
            self.load()

    def show_summary(self) -> None:
        SummaryDialog(self.db, self, year=self.f_year.currentData()).exec()

    def show_schemes(self) -> None:
        SchemesDialog(self.db, self.user, self).exec()
        self._fill_filters()
        self.load()

    def show_settings(self) -> None:
        if SettingsDialog(self.db, self.user, self).exec():
            self.load()

    def export(self) -> None:
        path, _f = QFileDialog.getSaveFileName(self, "Izvoz u Excel", E.export_name(), "Excel (*.xlsx)")
        if not path:
            return
        if not path.lower().endswith(".xlsx"):
            path += ".xlsx"
        try:
            E.export_xlsx(self.db.conn, path, self.rows, year=self.f_year.currentData())
        except ImportError:
            QMessageBox.warning(self, "Izvoz", "Za Excel izvoz potreban je paket openpyxl.")
            return
        except storage.Errors:
            QMessageBox.information(self, "Izvoz", DB_AWAY)
            return
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, "Izvoz", xlsx_out.failure(e))
            return
        QMessageBox.information(self, "Izvoz", f"Sačuvano: {path}")
