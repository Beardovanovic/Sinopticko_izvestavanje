"""Biblioteka fraza – the windows (logic in sinoptik/phrases.py).

  PhrasesTab      the tab „Fraze” of the „✎ Predlog…” dialog (ui/wording.py): Moje / Grupa organa / Odeljenje
                  with a search box; „Umetni na mesto kursora” puts the phrase in at the field's cursor (nothing is
                  overwritten); own phrases are added, changed, deleted and proposed for sharing here
  SaveDialog      „Sačuvaj kao frazu…” (right click in Makroskopski / Mikroskopski opis, or „Nova fraza…”)
  LibraryWindow   Podešavanja → „Biblioteka fraza…” (Administrator): open proposals, the shared phrases, Excel
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QTabWidget, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .. import live
from . import dbguard
from .. import phrases as P
from ..auth import AuthError, ui_visible
from .. import xlsx_out

_ROLE = Qt.UserRole


def _one_line(text: str, n: int = 110) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[:n - 1] + "…"


def _default_name(text: str) -> str:
    words = " ".join((text or "").split()).split(" ")
    return _one_line(" ".join(words[:6]), P.MAX_NAME)


def _protocol_title(db, protocol_id: str | None) -> str:
    if not protocol_id:
        return ""
    p = (getattr(db, "protocols", None) or {}).get(protocol_id)
    return p.title if p is not None else protocol_id


def _warn(parent, title: str, e: Exception) -> None:
    QMessageBox.warning(parent, title, str(e))


# ================================================================ saving an own phrase
class SaveDialog(QDialog):
    """A new own phrase (optionally proposed for sharing at once), or a change of an own phrase."""

    def __init__(self, db, user, protocol, fld: str | None, text: str = "", phrase: P.Phrase | None = None,
                 parent=None):
        super().__init__(parent)
        self.db, self.user, self.protocol, self.fld, self.phrase = db, user, protocol, fld, phrase
        self.saved_id: int | None = None
        self.setWindowTitle("Izmena fraze" if phrase else "Sačuvaj kao frazu")
        self.resize(600, 460)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.f_name = QLineEdit(phrase.name if phrase else _default_name(text))
        self.f_name.setMaxLength(P.MAX_NAME)
        self.f_name.setPlaceholderText("kratak naziv, npr. „Uredna sluznica kolona”")
        form.addRow("Naziv:", self.f_name)
        self.f_text = QPlainTextEdit(phrase.text if phrase else (text or "").replace(" ", "\n").strip())
        form.addRow("Tekst:", self.f_text)
        self.f_field = QComboBox()
        if fld in P.FIELDS:
            self.f_field.addItem(f"Samo {P.FIELD_LABELS[fld]}", fld)
        for k in P.FIELDS:
            if k != fld:
                self.f_field.addItem(f"Samo {P.FIELD_LABELS[k]}", k)
        self.f_field.addItem("Oba polja", None)
        if phrase is not None:
            self.f_field.setCurrentIndex(max(0, self.f_field.findData(phrase.field)))
        form.addRow("Polje:", self.f_field)
        pid = phrase.protocol_id if phrase else (protocol.id if protocol is not None else None)
        title = _protocol_title(db, pid) or (protocol.title if protocol is not None else "")
        self.f_proto = QCheckBox(f"Samo u protokolu „{title}”" if title else "Samo u ovom protokolu")
        self.f_proto.setEnabled(bool(pid))
        self.f_proto.setChecked(bool(phrase.protocol_id) if phrase else False)
        self._pid = pid
        form.addRow("", self.f_proto)
        self.f_share = QComboBox()
        self.f_share.addItem("Samo za mene (Moje)", None)
        key = P.organ_group_of(pid)
        if key:
            self.f_share.addItem(f"Predloži za grupu organa: {P.groups().label(key)}", P.ORGAN)
        self.f_share.addItem("Predloži za odeljenje", P.DEPT)
        if phrase is not None and phrase.proposed_scope:
            self.f_share.setCurrentIndex(max(0, self.f_share.findData(phrase.proposed_scope)))
        form.addRow("Deljenje:", self.f_share)
        lay.addLayout(form, 1)
        note = QLabel(P.NO_PATIENT_DATA)
        note.setWordWrap(True)
        note.setObjectName("hint")
        lay.addWidget(note)
        self.warn = QLabel()
        self.warn.setObjectName("checkWarning")
        self.warn.setWordWrap(True)
        lay.addWidget(self.warn)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText("Sačuvaj")
        bb.button(QDialogButtonBox.Cancel).setText("Otkaži")
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.f_text.textChanged.connect(self._check)
        self._check()

    def _check(self):
        w = P.patient_warnings(self.f_text.toPlainText())
        self.warn.setText("⚠ Proverite da ovo nisu podaci pacijenta: " + ", ".join(w) + "." if w else "")
        self.warn.setVisible(bool(w))

    def _save(self):
        name, text, field = self.f_name.text(), self.f_text.toPlainText(), self.f_field.currentData()
        proto = self._pid if self.f_proto.isChecked() else None
        share = self.f_share.currentData()
        try:
            if self.phrase is None:
                pid = P.add_own(self.db.conn, self.user, name, text, field, proto)
            else:
                pid = self.phrase.id
                P.update_own(self.db.conn, self.user, pid, name, text, field, proto)
            if share:
                P.propose(self.db.conn, self.user, pid, share, protocol_id=self._pid)
            elif self.phrase is not None and self.phrase.proposed_scope:
                P.withdraw(self.db.conn, self.user, pid)
        except (ValueError, AuthError) as e:
            _warn(self, "Fraza", e)
            return
        self.saved_id = pid
        self.accept()


def attach_menu(item_widget) -> None:
    """Right click in Makroskopski / Mikroskopski opis (ui/form.py ItemWidget): the usual menu plus „Sačuvaj kao
    frazu…” with the selected text (or the whole field). Shown only in the reporting window, to a level that saves."""
    edit = item_widget.edit
    edit.setContextMenuPolicy(Qt.CustomContextMenu)
    edit.customContextMenuRequested.connect(lambda pos: _field_menu(item_widget, pos))


def _field_menu(item_widget, pos) -> None:
    edit = item_widget.edit
    menu = edit.createStandardContextMenu()
    act = save_action(item_widget, menu)
    if act is not None:
        menu.insertSeparator(menu.actions()[0])
        menu.insertAction(menu.actions()[0], act)
    menu.exec(edit.viewport().mapToGlobal(pos))
    menu.deleteLater()


def save_action(item_widget, menu: QMenu):
    """The action „Sačuvaj kao frazu…” for the field, or None where it does not belong."""
    from .. import gross, wording
    edit = item_widget.edit
    win = edit.window()
    user = getattr(win, "user", None)
    if getattr(win, "db", None) is None or getattr(win, "protocol", None) is None:
        return None
    if not (ui_visible(user, "phrases") and P.may_save(user)):
        return None
    fld = wording.ITEM_FIELD.get(gross.split_box_key(item_widget.key)[0])
    act = QAction("Sačuvaj kao frazu…", menu)

    def run():
        c = edit.textCursor()
        text = c.selectedText() if c.hasSelection() else edit.toPlainText()
        if not text.strip():
            QMessageBox.information(win, "Fraza", "Označite tekst koji želite da sačuvate kao frazu.")
            return
        dlg = SaveDialog(win.db, user, win.protocol, fld, text, parent=win)
        if dlg.exec() == QDialog.Accepted:
            win.statusBar().showMessage("Fraza je sačuvana (Predlog… → Fraze).", 5000)
    act.triggered.connect(run)
    return act


# ================================================================ the tab „Fraze”
class PhrasesTab(QWidget):
    """Moje / Grupa organa / Odeljenje for one field of the open case. insertRequested(phrase id, text)."""

    insertRequested = Signal(int, str)

    def __init__(self, db, user, protocol, fld: str, selected: str = "", parent=None):
        super().__init__(parent)
        self.db, self.user, self.protocol, self.fld, self.selected = db, user, protocol, fld, selected
        self.can_save = P.may_save(user)
        self.group = P.organ_group_of(protocol.id if protocol is not None else None)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.f_search = QLineEdit()
        self.f_search.setPlaceholderText("Pretraga fraza (naziv ili tekst)…")
        self.f_search.setClearButtonEnabled(True)
        self.f_search.textChanged.connect(self.refresh)
        top.addWidget(self.f_search, 1)
        lay.addLayout(top)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["Fraza", "Tekst", "Stanje"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tree.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tree.itemDoubleClicked.connect(lambda it, _c: self._insert(it))
        self.tree.currentItemChanged.connect(self._selected)
        lay.addWidget(self.tree, 2)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMaximumHeight(110)
        lay.addWidget(self.preview)
        row = QHBoxLayout()
        self.b_insert = QPushButton("Umetni na mesto kursora")
        self.b_insert.setToolTip("Fraza se umeće na mesto kursora u polju; postojeći tekst ostaje")
        self.b_insert.clicked.connect(lambda: self._insert(self.tree.currentItem()))
        row.addWidget(self.b_insert)
        row.addStretch()
        self.b_new = QPushButton("Nova fraza…")
        self.b_new.clicked.connect(self._new)
        self.b_edit = QPushButton("Izmeni…")
        self.b_edit.clicked.connect(self._edit)
        self.b_delete = QPushButton("Obriši")
        self.b_delete.clicked.connect(self._delete)
        self.b_propose = QToolButton(text="Predloži ▾")
        self.b_propose.setPopupMode(QToolButton.InstantPopup)
        m = QMenu(self.b_propose)
        self.a_organ = m.addAction("Predloži za grupu organa", lambda: self._propose(P.ORGAN))
        self.a_dept = m.addAction("Predloži za odeljenje", lambda: self._propose(P.DEPT))
        self.a_withdraw = m.addAction("Povuci predlog", self._withdraw)
        self.b_propose.setMenu(m)
        for b in (self.b_new, self.b_edit, self.b_delete, self.b_propose):
            row.addWidget(b)
            b.setVisible(self.can_save)
        lay.addLayout(row)
        hint = QLabel("Zajedničke fraze (grupa organa, odeljenje) odobrava administrator. Svoju frazu možete "
                      "predložiti za zajedničku.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        hint.setVisible(self.can_save)
        lay.addWidget(hint)
        self.refresh()

    # ------------------------------------------------------------ data
    def count(self) -> int:
        return sum(len(v) for v in self.groups.values())

    def refresh(self, *_):
        cur = self.current()
        keep = cur.id if cur else None
        pid = self.protocol.id if self.protocol is not None else None
        self.groups = P.available(self.db.conn, self.user, self.fld, pid, self.f_search.text())
        self.tree.clear()
        heads = []
        if self.can_save:
            heads.append((P.OWN, "Moje"))
        if self.group:
            heads.append((P.ORGAN, f"Grupa organa: {P.groups().label(self.group)}"))
        heads.append((P.DEPT, "Odeljenje"))
        select = None
        for scope, label in heads:
            rows = self.groups[scope]
            top = QTreeWidgetItem([f"{label} ({len(rows)})"])
            top.setFlags(Qt.ItemIsEnabled)
            f = top.font(0)
            f.setBold(True)
            top.setFont(0, f)
            self.tree.addTopLevelItem(top)
            for p in rows:
                it = QTreeWidgetItem([p.name, _one_line(p.text), p.status if scope == P.OWN else ""])
                it.setData(0, _ROLE, p.id)
                it.setToolTip(1, p.text)
                top.addChild(it)
                if p.id == keep or (select is None and keep is None):
                    select = it
            top.setExpanded(True)
        if select is not None:
            self.tree.setCurrentItem(select)
        self._selected()

    def current(self) -> P.Phrase | None:
        it = self.tree.currentItem() if hasattr(self, "tree") else None
        pid = it.data(0, _ROLE) if it is not None else None
        if pid is None:
            return None
        for rows in self.groups.values():
            for p in rows:
                if p.id == pid:
                    return p
        return None

    def _selected(self, *_):
        p = self.current()
        self.preview.setPlainText(p.text if p else "")
        mine = p is not None and p.scope == P.OWN
        self.b_insert.setEnabled(p is not None)
        self.b_edit.setEnabled(mine)
        self.b_delete.setEnabled(mine)
        self.b_propose.setEnabled(mine)
        if mine:
            self.a_organ.setEnabled(bool(P.organ_group_of(p.protocol_id) or self.group))
            self.a_withdraw.setEnabled(bool(p.proposed_scope))

    # ------------------------------------------------------------ actions
    def _insert(self, it):
        pid = it.data(0, _ROLE) if it is not None else None
        p = self.current() if pid is not None else None
        if p is not None:
            self.insertRequested.emit(p.id, p.text)

    def _new(self):
        dlg = SaveDialog(self.db, self.user, self.protocol, self.fld, self.selected, parent=self)
        if dlg.exec() == QDialog.Accepted:
            self.refresh()

    def _edit(self):
        p = self.current()
        if p is None or p.scope != P.OWN:
            return
        if SaveDialog(self.db, self.user, self.protocol, self.fld, phrase=p, parent=self).exec() == QDialog.Accepted:
            self.refresh()

    def _delete(self):
        p = self.current()
        if p is None or p.scope != P.OWN:
            return
        if QMessageBox.question(self, "Fraza", f"Obrisati frazu „{p.name}”?") != QMessageBox.Yes:
            return
        try:
            P.delete_own(self.db.conn, self.user, p.id)
        except (ValueError, AuthError) as e:
            _warn(self, "Fraza", e)
        self.refresh()

    def _propose(self, scope: str):
        p = self.current()
        if p is None:
            return
        try:
            P.propose(self.db.conn, self.user, p.id, scope,
                      protocol_id=self.protocol.id if self.protocol is not None else None)
        except (ValueError, AuthError) as e:
            _warn(self, "Fraza", e)
            return
        self.refresh()

    def _withdraw(self):
        p = self.current()
        if p is None:
            return
        try:
            P.withdraw(self.db.conn, self.user, p.id)
        except (ValueError, AuthError) as e:
            _warn(self, "Fraza", e)
        self.refresh()


def insert_into(edit, text: str) -> None:
    """The phrase into a QPlainTextEdit at its cursor (after a selection, which stays), as one undo step."""
    pos = edit.textCursor().selectionEnd()
    old = edit.toPlainText()
    new, end = P.insert_text(old, pos, text)
    piece = new[pos:pos + len(new) - len(old)]
    c = edit.textCursor()
    c.setPosition(pos)
    c.insertText(piece)
    c.setPosition(end)
    edit.setTextCursor(c)


# ================================================================ the Administrator's window
class EditDialog(QDialog):
    """A shared phrase as the Administrator sets it (new, changed, or a proposal corrected before approval)."""

    def __init__(self, db, phrase: P.Phrase | None = None, title: str = "Zajednička fraza", parent=None,
                 scope: str | None = None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle(title)
        self.resize(640, 480)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        g = P.groups()
        self.f_scope = QComboBox()
        for k in P.SHARED:
            self.f_scope.addItem(P.SCOPE_LABELS[k], k)
        self.f_group = QComboBox()
        for k in g.order:
            self.f_group.addItem(g.label(k), k)
        self.f_proto = QComboBox()
        self.f_proto.addItem("— svi protokoli —", None)
        protos = sorted((getattr(db, "protocols", None) or {}).values(), key=lambda p: p.title.lower())
        for p in protos:
            self.f_proto.addItem(p.title, p.id)
        self.f_field = QComboBox()
        self.f_field.addItem("Oba polja", None)
        for k in P.FIELDS:
            self.f_field.addItem(P.FIELD_LABELS[k], k)
        self.f_name = QLineEdit()
        self.f_name.setMaxLength(P.MAX_NAME)
        self.f_text = QPlainTextEdit()
        form.addRow("Opseg:", self.f_scope)
        form.addRow("Grupa organa:", self.f_group)
        form.addRow("Protokol:", self.f_proto)
        form.addRow("Polje:", self.f_field)
        form.addRow("Naziv:", self.f_name)
        form.addRow("Tekst:", self.f_text)
        lay.addLayout(form, 1)
        note = QLabel(P.NO_PATIENT_DATA)
        note.setWordWrap(True)
        note.setObjectName("hint")
        lay.addWidget(note)
        self.warn = QLabel()
        self.warn.setObjectName("checkWarning")
        self.warn.setWordWrap(True)
        lay.addWidget(self.warn)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Sačuvaj")
        bb.button(QDialogButtonBox.Cancel).setText("Otkaži")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        if phrase is not None:
            sc = scope or (phrase.scope if phrase.scope in P.SHARED else phrase.proposed_scope)
            self.f_scope.setCurrentIndex(max(0, self.f_scope.findData(sc)))
            key = phrase.organ_group or P.organ_group_of(phrase.protocol_id)
            if key:
                self.f_group.setCurrentIndex(max(0, self.f_group.findData(key)))
            i = self.f_proto.findData(phrase.protocol_id)
            if phrase.protocol_id and i < 0:
                self.f_proto.addItem(phrase.protocol_id, phrase.protocol_id)
                i = self.f_proto.count() - 1
            self.f_proto.setCurrentIndex(max(0, i))
            self.f_field.setCurrentIndex(max(0, self.f_field.findData(phrase.field)))
            self.f_name.setText(phrase.name)
            self.f_text.setPlainText(phrase.text)
        self.f_scope.currentIndexChanged.connect(self._scope)
        self.f_text.textChanged.connect(self._check)
        self._scope()
        self._check()

    def _scope(self, *_):
        self.f_group.setEnabled(self.f_scope.currentData() == P.ORGAN)

    def _check(self):
        w = P.patient_warnings(self.f_text.toPlainText())
        self.warn.setText("⚠ Proverite da ovo nisu podaci pacijenta: " + ", ".join(w) + "." if w else "")
        self.warn.setVisible(bool(w))

    def values(self) -> dict:
        scope = self.f_scope.currentData()
        return {"scope": scope, "organ_group": self.f_group.currentData() if scope == P.ORGAN else None,
                "protocol_id": self.f_proto.currentData(), "field": self.f_field.currentData(),
                "name": self.f_name.text(), "text": self.f_text.toPlainText()}


def _cell(text: str, tip: str | None = None, pid: int | None = None) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    if tip:
        it.setToolTip(tip)
    if pid is not None:
        it.setData(_ROLE, pid)
    return it


class LibraryWindow(QDialog):
    """Podešavanja → „Biblioteka fraza…”: the open proposals and every shared phrase (Administrator only)."""

    def __init__(self, db, user=None, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Biblioteka fraza")
        self.resize(1000, 640)
        lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        # -- proposals
        page = QWidget()
        pl = QVBoxLayout(page)
        h = QLabel("Fraze koje su patolozi i lekari na specijalizaciji predložili za zajedničke. Pre odobrenja "
                   "proverite da fraza nema podatke o pacijentu.")
        h.setWordWrap(True)
        h.setObjectName("hint")
        pl.addWidget(h)
        self.t_prop = self._table(["Autor", "Naziv", "Predloženo za", "Grupa organa", "Protokol", "Polje", "Tekst"])
        self.t_prop.itemSelectionChanged.connect(self._buttons)
        pl.addWidget(self.t_prop, 1)
        row = QHBoxLayout()
        self.b_approve = QPushButton("Odobri")
        self.b_approve.clicked.connect(self._approve)
        self.b_edit_approve = QPushButton("Izmeni i odobri…")
        self.b_edit_approve.clicked.connect(self._edit_approve)
        self.b_reject = QPushButton("Odbij")
        self.b_reject.clicked.connect(self._reject)
        for b in (self.b_approve, self.b_edit_approve, self.b_reject):
            row.addWidget(b)
        row.addStretch()
        pl.addLayout(row)
        self.tabs.addTab(page, "Predlozi")
        # -- shared phrases
        page2 = QWidget()
        p2 = QVBoxLayout(page2)
        self.t_shared = self._table(["Opseg", "Grupa organa", "Protokol", "Polje", "Naziv", "Tekst", "Stanje"])
        self.t_shared.itemSelectionChanged.connect(self._buttons)
        p2.addWidget(self.t_shared, 1)
        row2 = QHBoxLayout()
        self.f_retired = QCheckBox("Prikaži povučene")
        self.f_retired.toggled.connect(self.refresh)
        row2.addWidget(self.f_retired)
        row2.addStretch()
        self.b_new = QPushButton("Nova…")
        self.b_new.clicked.connect(self._new)
        self.b_edit = QPushButton("Izmeni…")
        self.b_edit.clicked.connect(self._edit)
        self.b_retire = QPushButton("Povuci")
        self.b_retire.clicked.connect(self._retire)
        self.b_up = QPushButton("▲")
        self.b_up.setToolTip("Pomeri gore (redosled u grupi)")
        self.b_up.clicked.connect(lambda: self._move(-1))
        self.b_down = QPushButton("▼")
        self.b_down.setToolTip("Pomeri dole (redosled u grupi)")
        self.b_down.clicked.connect(lambda: self._move(1))
        self.b_import = QPushButton("Uvezi iz Excela…")
        self.b_import.clicked.connect(self._import)
        self.b_export = QPushButton("Izvezi u Excel…")
        self.b_export.clicked.connect(self._export)
        for b in (self.b_new, self.b_edit, self.b_retire, self.b_up, self.b_down, self.b_import, self.b_export):
            row2.addWidget(b)
        p2.addLayout(row2)
        self.tabs.addTab(page2, "Zajedničke fraze")
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Close).setText("Zatvori")
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        # live: another PC proposes or the Administrator works on a second PC
        self._seen = self._counter()
        self.timer = QTimer(self)
        self.timer.setInterval(max(2, live.interval_seconds(db)) * 1000)
        self.timer.timeout.connect(dbguard.unless_away(self._tick))     # H1S: not while the server is away
        self.timer.start()
        self.refresh()

    @staticmethod
    def _table(heads: list[str]) -> QTableWidget:
        t = QTableWidget(0, len(heads))
        t.setHorizontalHeaderLabels(heads)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        hh = t.horizontalHeader()
        for c in range(len(heads)):
            hh.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(len(heads) - 2 if heads[-1] == "Stanje" else len(heads) - 1, QHeaderView.Stretch)
        return t

    def _counter(self):
        try:
            return live.counters(self.db.conn).get(live.PHRASES)
        except Exception:                       # noqa: BLE001 – a slow share must not close the window
            return None

    def _tick(self):
        n = self._counter()
        if n is not None and n != self._seen:
            self._seen = n
            self.refresh()

    # ------------------------------------------------------------ data
    def refresh(self, *_):
        g = P.groups()
        users = getattr(self.db, "users", None)

        def who(name):
            u = users.get(name) if users is not None and name else None
            return u.display if u else (name or "")
        keep = self._sel(self.t_prop)
        self.props = P.proposals(self.db.conn)
        self.t_prop.setRowCount(len(self.props))
        for i, p in enumerate(self.props):
            vals = [who(p.owner), p.name, P.SCOPE_LABELS[p.proposed_scope],
                    g.label(p.organ_group) if p.proposed_scope == P.ORGAN else "",
                    _protocol_title(self.db, p.protocol_id), P.FIELD_LABELS.get(p.field, "oba"), _one_line(p.text)]
            for c, v in enumerate(vals):
                self.t_prop.setItem(i, c, _cell(v, p.text if c == 6 else None, p.id if c == 0 else None))
        self._reselect(self.t_prop, keep)
        self.tabs.setTabText(0, f"Predlozi ({len(self.props)})")
        keep = self._sel(self.t_shared)
        self.rows = P.shared(self.db.conn, include_retired=self.f_retired.isChecked())
        self.t_shared.setRowCount(len(self.rows))
        for i, p in enumerate(self.rows):
            vals = [P.SCOPE_LABELS[p.scope], g.label(p.organ_group) if p.scope == P.ORGAN else "",
                    _protocol_title(self.db, p.protocol_id), P.FIELD_LABELS.get(p.field, "oba"), p.name,
                    _one_line(p.text), "povučena" if p.retired else ""]
            for c, v in enumerate(vals):
                self.t_shared.setItem(i, c, _cell(v, p.text if c == 5 else None, p.id if c == 0 else None))
        self._reselect(self.t_shared, keep)
        self._buttons()

    @staticmethod
    def _sel(table) -> int | None:
        r = table.currentRow()
        it = table.item(r, 0) if r >= 0 else None
        return it.data(_ROLE) if it is not None and table.selectionModel().hasSelection() else None

    @staticmethod
    def _reselect(table, pid):
        for r in range(table.rowCount()):
            if table.item(r, 0).data(_ROLE) == pid:
                table.selectRow(r)
                return

    def _prop(self) -> P.Phrase | None:
        pid = self._sel(self.t_prop)
        return next((p for p in self.props if p.id == pid), None)

    def _phrase(self) -> P.Phrase | None:
        pid = self._sel(self.t_shared)
        return next((p for p in self.rows if p.id == pid), None)

    def _buttons(self):
        has = self._prop() is not None
        for b in (self.b_approve, self.b_edit_approve, self.b_reject):
            b.setEnabled(has)
        p = self._phrase()
        for b in (self.b_edit, self.b_retire, self.b_up, self.b_down):
            b.setEnabled(p is not None)
        self.b_retire.setText("Vrati" if p is not None and p.retired else "Povuci")

    def _run(self, fn, *a, **k) -> bool:
        try:
            fn(self.db.conn, self.user, *a, **k)
        except (ValueError, AuthError) as e:
            _warn(self, "Biblioteka fraza", e)
            return False
        self.refresh()
        return True

    # ------------------------------------------------------------ proposals
    def _approve(self):
        p = self._prop()
        if p is not None:
            self._run(P.approve, p.id)

    def _edit_approve(self):
        p = self._prop()
        if p is None:
            return
        dlg = EditDialog(self.db, p, "Izmeni i odobri predlog", self)
        if dlg.exec() != QDialog.Accepted:
            return
        v = dlg.values()
        self._run(P.approve, p.id, name=v["name"], text=v["text"], scope=v["scope"], organ_group=v["organ_group"],
                  protocol_id=v["protocol_id"], field=v["field"])

    def _reject(self):
        p = self._prop()
        if p is None:
            return
        if QMessageBox.question(self, "Biblioteka fraza", f"Odbiti predlog „{p.name}”? Fraza ostaje autoru kao "
                                "njegova.") == QMessageBox.Yes:
            self._run(P.reject, p.id)

    # ------------------------------------------------------------ shared phrases
    def _new(self):
        dlg = EditDialog(self.db, None, "Nova zajednička fraza", self)
        if dlg.exec() == QDialog.Accepted:
            v = dlg.values()
            self._run(P.add_shared, v["scope"], v["name"], v["text"], organ_group=v["organ_group"],
                      protocol_id=v["protocol_id"], field=v["field"])

    def _edit(self):
        p = self._phrase()
        if p is None:
            return
        dlg = EditDialog(self.db, p, "Izmena zajedničke fraze", self)
        if dlg.exec() == QDialog.Accepted:
            self._run(P.edit_shared, p.id, **dlg.values())

    def _retire(self):
        p = self._phrase()
        if p is not None:
            self._run(P.retire, p.id, not p.retired)

    def _move(self, d: int):
        p = self._phrase()
        if p is not None:
            self._run(P.move, p.id, d)

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Izvoz fraza", "Biblioteka_fraza.xlsx", "Excel (*.xlsx)")
        if not path:
            return
        try:
            n = P.export_xlsx(self.db.conn, path, self.user)
        except (OSError, AuthError) as e:
            _warn(self, "Izvoz fraza", e)
            return
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, "Izvoz fraza", xlsx_out.failure(e))
            return
        QMessageBox.information(self, "Izvoz fraza", f"Izvezeno zajedničkih fraza: {n}.")

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, "Uvoz fraza", "", "Excel (*.xlsx)")
        if not path:
            return
        try:
            r = P.import_xlsx(self.db.conn, path, self.user, set(getattr(self.db, "protocols", {}) or {}) or None)
        except (OSError, ValueError, AuthError) as e:
            _warn(self, "Uvoz fraza", e)
            return
        except Exception as e:                  # noqa: BLE001 – a broken file (openpyxl) must not close the window
            _warn(self, "Uvoz fraza", ValueError(f"Datoteka nije učitana: {e}"))
            return
        self.refresh()
        msg = f"Dodato: {r['added']}, izmenjeno: {r['updated']}."
        if r["errors"]:
            msg += "\n\nPreskočeni redovi:\n" + "\n".join(f"red {n}: {why}" for n, why in r["errors"][:15])
            if len(r["errors"]) > 15:
                msg += f"\n… i još {len(r['errors']) - 15}"
        QMessageBox.information(self, "Uvoz fraza", msg)


def show_library(win) -> None:
    """Podešavanja → „Biblioteka fraza…” (Administrator)."""
    if not ui_visible(win.user, "phrases_admin"):
        QMessageBox.information(win, "Biblioteka fraza", P.ADMIN_ONLY)
        return
    LibraryWindow(win.db, win.user, win).exec()
