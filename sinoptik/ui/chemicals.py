"""„Hemikalije…” in the windows (L13; the rules are in sinoptik/chemicals.py).

- The laboratory board's toolbar: „Hemikalije…”; with lots expired or expiring, safety data sheets missing or old,
  or a chemical above its largest quantity it reads „Hemikalije (N)…” – a quiet counter, no pop-ups. It refreshes by
  itself once a minute and after the register closes.
- The register (ChemDialog), in tabs: „Registar” (the chemicals and what each needs), „Količine po mestu”,
  „Rok trajanja” (lots), „Bezbednosni listovi”, „Otpad” (a period, with its own Excel export) and „Kretanja” (every
  movement, with „Poništi unos…”). Buttons for the selected chemical: „Prijem…”, „Otvoreno…”, „Utrošeno…”,
  „Predato kao otpad…” and – only when the non-conformance log (ui/nonconformance.py, draft PR 106) is part of this
  build – „Prosipanje / izlaganje…”, which opens a prefilled non-conformance entry.
- A chemical (ItemDialog): data, GHS pictograms and H / P statements from the fixed list, safety data sheets (PDF in
  the database, with the issue date), its movements and the history of changes. Read only for whoever does not edit
  the register; laboratory users still book movements from the register window.
No colours here: the windows use the theme of the program (tones "warn", "muted").
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QCompleter, QDateEdit, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget)

from .. import chemicals as C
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
    except C.ChemError as e:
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
    """Puts „Hemikalije…” on the board's toolbar (lab_window.LabWindow._build) and starts its quiet counter."""
    a = QAction(C.BUTTON, board)
    a.setToolTip(C.BUTTON_TIP)
    a.triggered.connect(lambda: open_register(board))
    if before is not None:
        toolbar.insertAction(before, a)
    else:
        toolbar.addAction(a)
    board.a_chem = a
    timer = board.chem_timer = QTimer(board)
    timer.setInterval(REFRESH_MS)
    timer.timeout.connect(dbguard.unless_away(lambda: update_board(board)))   # H1
    timer.start()
    return a


@dbguard.quietly("tabla laboratorije")
def update_board(board) -> None:
    """Visible to whoever works at the board (lab_work); the text carries the number of things to look at."""
    a = getattr(board, "a_chem", None)
    if a is None:
        return
    shown = C.may_read(getattr(board, "user", None))
    a.setVisible(shown)
    if not shown:
        return
    try:
        p = C.problems(board.db.conn)
    except Exception:  # noqa: BLE001 - the share is away for a moment; the board says so itself
        return
    n = sum(len(v) for v in p.values())
    a.setText(f"Hemikalije ({n})…" if n else C.BUTTON)
    a.setToolTip(C.BUTTON_TIP + (f"\nZa proveru: {C.problems_text(p)}" if n else ""))


def open_register(board) -> None:
    if not getattr(board, "can_act", True) or not C.may_read(getattr(board, "user", None)):
        return
    ChemDialog(board.db, board.user, board).exec()
    update_board(board)


# ---------------------------------------------------------------- small helpers
def _item(text, data=None) -> QTableWidgetItem:
    it = QTableWidgetItem("" if text is None else str(text))
    if data is not None:
        it.setData(Qt.UserRole, data)
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    return it


def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    return t


def _fill(t: QTableWidget, rows: list[tuple], tones: list[dict] | None = None, stretch: int | None = None) -> None:
    """rows: (data for column 0, value, value, ...); tones: per row {column: tone}."""
    t.setRowCount(0)
    for i, (data, *vals) in enumerate(rows):
        t.insertRow(i)
        for c, v in enumerate(vals):
            it = _item(v, data if c == 0 else None)
            tone = (tones[i] if tones else {}).get(c)
            if tone:
                theme.set_item_tone(it, tone)
            t.setItem(i, c, it)
    t.resizeColumnsToContents()
    if stretch is not None:
        t.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.Stretch)


def _selected(t: QTableWidget):
    sel = t.selectionModel()
    rows = sel.selectedRows() if sel else []
    if not rows:
        return None
    it = t.item(rows[0].row(), 0)
    return it.data(Qt.UserRole) if it else None


def _completer(widget: QLineEdit, words: list[str]) -> None:
    if words:
        c = QCompleter(words, widget)
        c.setCaseSensitivity(Qt.CaseInsensitive)
        c.setFilterMode(Qt.MatchContains)
        widget.setCompleter(c)


def _date_edit(iso: str | None = None) -> QDateEdit:
    d = QDateEdit()
    d.setCalendarPopup(True)
    d.setDisplayFormat("dd.MM.yyyy.")
    d.setDate(QDate.fromString(iso, Qt.ISODate) if iso else QDate.currentDate())
    return d


def _iso(d: QDateEdit) -> str:
    return d.date().toString(Qt.ISODate)


def _open_bytes(parent, name: str, data: bytes) -> None:
    """Opens a copy in the PC's temporary folder with the program Windows uses for it – only a PDF, DOCX, XLSX,
    PNG, JPG, TIFF or TXT whose content matches its type (E1)."""
    try:
        path = D.open_copy(name, data)
    except D.DocumentError as e:
        QMessageBox.warning(parent, C.ONE, f"{e}\n\nDatoteka se može sačuvati na disk („Sačuvaj kopiju…”).")
        return
    except OSError as e:
        QMessageBox.warning(parent, C.ONE, f"Datoteka nije otvorena: {e}")
        return
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


# ---------------------------------------------------------------- the code lists
class CodeList(QWidget):
    """A filter and a checkable list of codes with their text (H or P statements)."""

    def __init__(self, known: dict[str, str], chosen: list[str], parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Traži oznaku ili tekst…")
        self.filter.setClearButtonEnabled(True)
        self.only = QCheckBox("Samo izabrane")
        top = QHBoxLayout()
        top.addWidget(self.filter, 1)
        top.addWidget(self.only)
        lay.addLayout(top)
        self.list = QListWidget()
        for code, text in known.items():
            it = QListWidgetItem(f"{code}  {text}")
            it.setData(Qt.UserRole, code)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if code in chosen else Qt.Unchecked)
            self.list.addItem(it)
        lay.addWidget(self.list, 1)
        self.filter.textChanged.connect(self._apply)
        self.only.toggled.connect(self._apply)

    def _apply(self, *_a) -> None:
        needle = self.filter.text().strip().casefold()
        for i in range(self.list.count()):
            it = self.list.item(i)
            hide = (needle and needle not in it.text().casefold()) or (
                self.only.isChecked() and it.checkState() != Qt.Checked)
            it.setHidden(bool(hide))

    def codes(self) -> list[str]:
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.Checked]

    def set_read_only(self, ro: bool) -> None:
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setFlags((it.flags() & ~Qt.ItemIsUserCheckable) if ro else (it.flags() | Qt.ItemIsUserCheckable))
        if ro:
            self.only.setChecked(True)


# ---------------------------------------------------------------- one chemical
class ItemDialog(QDialog):
    @dbguard.opening()
    def __init__(self, db, user, item_id: int | None = None, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.item_id = item_id
        self.manage = C.may_manage(db.conn, user)
        self.changed = False
        it = C.item(db.conn, item_id) if item_id else None
        self.it = it or {}
        self.setWindowTitle(f"Hemikalija – {it['name']}" if it else "Nova hemikalija")
        self.resize(860, 640)
        lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)

        # data
        w = QWidget()
        f = QFormLayout(w)
        self.e_name = QLineEdit(self.it.get("name") or "")
        self.e_cas = QLineEdit(self.it.get("cas") or "")
        self.e_cas.setPlaceholderText("npr. 50-00-0")
        self.c_signal = QComboBox()
        self.c_signal.addItem("—", None)
        for s in C.SIGNALS:
            self.c_signal.addItem(s, s)
        self.c_signal.setCurrentIndex(max(0, self.c_signal.findData(self.it.get("signal"))))
        self.c_place = QComboBox()
        self.c_place.setEditable(True)
        self.c_place.addItems(C.places(db.conn))
        self.c_place.setCurrentText(self.it.get("storage_place") or "")
        self.e_cond = QLineEdit(self.it.get("storage_conditions") or "")
        self.e_cond.setPlaceholderText("npr. ormar za zapaljive tečnosti, digestor, 15–25 °C, pod ključem")
        self.e_max = QLineEdit(C.qty_text(self.it.get("max_qty")))
        self.e_max.setPlaceholderText("prazno = bez ograničenja")
        self.c_unit = QComboBox()
        self.c_unit.addItems(C.units())
        self.c_unit.setCurrentText(self.it.get("unit") or "L")
        max_row = QHBoxLayout()
        max_row.addWidget(self.e_max)
        max_row.addWidget(self.c_unit)
        self.e_resp = QLineEdit(self.it.get("responsible") or "")
        _completer(self.e_resp, C.used_values(db.conn, "responsible"))
        self.e_notes = QPlainTextEdit(self.it.get("notes") or "")
        self.e_notes.setMaximumHeight(90)
        self.active = QCheckBox("U upotrebi (laboratorija upisuje kretanja)")
        self.active.setChecked(bool(self.it.get("active", 1)))
        f.addRow("Naziv:", self.e_name)
        f.addRow("CAS broj:", self.e_cas)
        f.addRow("Reč upozorenja:", self.c_signal)
        f.addRow("Mesto čuvanja:", self.c_place)
        f.addRow("Uslovi čuvanja:", self.e_cond)
        f.addRow("Najveća količina:", max_row)
        f.addRow("Odgovorna osoba:", self.e_resp)
        f.addRow("Napomena:", self.e_notes)
        f.addRow("", self.active)
        self.qty_line = QLabel()
        theme.set_tone(self.qty_line, "muted")
        f.addRow("Količina sada:", self.qty_line)
        self.tabs.addTab(w, "Podaci")

        # hazards
        w = QWidget()
        v = QVBoxLayout(w)
        rules = QLabel(C.SDS_RULES)
        rules.setWordWrap(True)
        theme.set_tone(rules, "warn")
        v.addWidget(rules)
        grid = QGridLayout()
        self.pict_boxes: dict[str, QCheckBox] = {}
        chosen = C.codes(self.it.get("pictograms"))
        for i, (code, name) in enumerate(C.pictograms().items()):
            b = QCheckBox(f"{code} – {name}")
            b.setChecked(code in chosen)
            self.pict_boxes[code] = b
            grid.addWidget(b, i // 2, i % 2)
        v.addLayout(grid)
        sub = QTabWidget()
        self.h_list = CodeList(C.hazards(), C.codes(self.it.get("hazard")))
        self.p_list = CodeList(C.precautions(), C.codes(self.it.get("precaution")))
        sub.addTab(self.h_list, "H oznake (obaveštenja o opasnosti)")
        sub.addTab(self.p_list, "P oznake (mere predostrožnosti)")
        v.addWidget(sub, 1)
        self.tabs.addTab(w, "Opasnosti (GHS)")

        # safety data sheets
        w = QWidget()
        v = QVBoxLayout(w)
        self.sds_line = QLabel()
        self.sds_line.setWordWrap(True)
        v.addWidget(self.sds_line)
        self.sds_table = _table(["Datoteka", "Izdanje", "Veličina", "Dodao", "Dodato"])
        self.sds_table.itemDoubleClicked.connect(lambda _i: self.open_sds())
        v.addWidget(self.sds_table, 1)
        row = QHBoxLayout()
        self.b_sds_add = QPushButton("Dodaj bezbednosni list (PDF)…")
        self.b_sds_add.clicked.connect(self.add_sds)
        self.b_sds_open = QPushButton("Otvori")
        self.b_sds_open.clicked.connect(self.open_sds)
        self.b_sds_save = QPushButton("Sačuvaj kopiju…")
        self.b_sds_save.clicked.connect(self.save_sds)
        self.b_sds_remove = QPushButton("Ukloni")
        self.b_sds_remove.clicked.connect(self.remove_sds)
        for b in (self.b_sds_add, self.b_sds_open, self.b_sds_save, self.b_sds_remove):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        self.tabs.addTab(w, "Bezbednosni list")

        # movements and history
        self.moves_table = _table(["Datum", "Vrsta", "Količina", "Lot", "Rok", "Mesto", "Upisao", "Napomena"])
        self.tabs.addTab(self.moves_table, "Kretanja")
        self.history = QListWidget()
        self.tabs.addTab(self.history, "Istorija izmena")

        buttons = QDialogButtonBox()
        self.b_save = buttons.addButton("Sačuvaj", QDialogButtonBox.AcceptRole)
        self.b_save.clicked.connect(self._save_and_close)
        close = buttons.addButton("Zatvori", QDialogButtonBox.RejectRole)
        close.clicked.connect(self.reject)
        lay.addWidget(buttons)
        if not self.manage:
            ro = QLabel("Samo pregled: registar menjaju administrator i osobe koje on odredi.")
            theme.set_tone(ro, "muted")
            lay.insertWidget(0, ro)
        self._set_read_only(not self.manage)
        self._loaded = self._values()
        self._reload_side()

    def _set_read_only(self, ro: bool) -> None:
        for e in (self.e_name, self.e_cas, self.e_cond, self.e_max, self.e_resp):
            e.setReadOnly(ro)
        self.e_notes.setReadOnly(ro)
        for w in (self.c_signal, self.c_place, self.c_unit, self.active, *self.pict_boxes.values()):
            w.setEnabled(not ro)
        self.h_list.set_read_only(ro)
        self.p_list.set_read_only(ro)
        self.b_save.setVisible(not ro)
        self.b_sds_add.setVisible(not ro)
        self.b_sds_remove.setVisible(not ro)

    def _values(self) -> dict:
        return {"name": self.e_name.text(), "cas": self.e_cas.text().strip(), "signal": self.c_signal.currentData(),
                "storage_place": self.c_place.currentText(), "storage_conditions": self.e_cond.text(),
                "max_qty": self.e_max.text(), "unit": self.c_unit.currentText(),
                "responsible": self.e_resp.text(), "notes": self.e_notes.toPlainText(),
                "pictograms": [c for c, b in self.pict_boxes.items() if b.isChecked()],
                "hazard": self.h_list.codes(), "precaution": self.p_list.codes(),
                "active": self.active.isChecked()}

    def dirty(self) -> bool:
        return self.manage and self._values() != self._loaded

    def save(self) -> bool:
        vals = self._values()
        active = vals.pop("active")
        ok, new_id = guarded(self, C.ONE, C.save_item, self.db.conn, self.user, self.item_id, active=active,
                             opened=self.it if self.item_id else None, **vals)      # C42S: as it was opened
        if not ok:
            return False
        self.item_id = new_id
        self.it = C.item(self.db.conn, new_id) or {}
        self.changed = True
        self.setWindowTitle(f"Hemikalija – {self.it.get('name', '')}")
        self._loaded = self._values()
        self._reload_side()
        return True

    def _save_and_close(self) -> None:
        if self.save():
            self.accept()

    def _reload_side(self) -> None:
        has = bool(self.item_id)
        for b in (self.b_sds_add, self.b_sds_open, self.b_sds_save, self.b_sds_remove):
            b.setEnabled(has)
        if not has:
            self.sds_line.setText("Bezbednosni list se dodaje kada se hemikalija sačuva.")
            self.qty_line.setText("")
            return
        conn = self.db.conn
        try:
            state, issued = C.sds_state(conn, self.item_id)
            years = C.sds_years(conn)
            sheets = C.sds_list(conn, self.item_id)
            mv = C.moves(conn, item_id=self.item_id)
            hist = C.item_log(conn, self.item_id)
            per_place = C.stock(conn, self.item_id)
        except storage.Errors:
            self.sds_line.setText(DB_AWAY)
            return
        unit = self.it.get("unit") or ""
        self.qty_line.setText("; ".join(f"{g['place'] or 'bez mesta'}: {C.qty_text(g['qty'], unit)}"
                                        for g in per_place) or "nije upisan prijem")
        if state == "ok":
            self.sds_line.setText(f"Važeći bezbednosni list: izdanje {C.date_text(issued)}.")
            theme.set_tone(self.sds_line, "muted")
        else:
            self.sds_line.setText(("Nema bezbednosnog lista." if state == "nema" else
                                   f"Bezbednosni list je stariji od {years} god. (izdanje {C.date_text(issued)}): "
                                   "zatražite novi od dobavljača."))
            theme.set_tone(self.sds_line, "warn")
        _fill(self.sds_table, [(s["id"], s["name"], C.date_text(s["issued"]), C.size_text(s["size"]),
                                s["added_by"] or "", C.when_text(s["added_at"])) for s in sheets], stretch=0)
        rows, tones = [], []
        for m in mv:
            rows.append((m["id"], C.date_text(m["day"]), C.KINDS.get(m["kind"], m["kind"]),
                         C.qty_text(m["qty"], m["unit"] or ""), m["lot"] or "", C.date_text(m["expiry"]),
                         m["place"] or "", m["user_name"] or m["username"] or "", _move_note(m)))
            tones.append({c: "muted" for c in range(8)} if m["cancelled"] or m["kind"] == "storno" else {})
        _fill(self.moves_table, rows, tones, stretch=7)
        self.history.clear()
        for h in hist:
            self.history.addItem(C.log_line(h))

    def _sds_id(self):
        return _selected(self.sds_table)

    def add_sds(self) -> None:
        if not self.item_id:
            return
        path, _f = QFileDialog.getOpenFileName(self, "Bezbednosni list", "", D.FILTER)     # E1: the allowed kinds only
        if not path:
            return
        d = QDialog(self)
        d.setWindowTitle("Datum izdanja bezbednosnog lista")
        f = QFormLayout(d)
        when = _date_edit()
        f.addRow("Datum izdanja (revizije) sa lista:", when)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        f.addRow(bb)
        if not d.exec():
            return
        try:
            data = Path(path).read_bytes()
        except OSError as e:
            QMessageBox.warning(self, C.ONE, f"Datoteka nije pročitana: {e}")
            return
        ok, _ = guarded(self, C.ONE, C.add_sds, self.db.conn, self.user, self.item_id, path, data, _iso(when))
        if ok:
            self.changed = True
            self._reload_side()

    def _sds(self):
        sid = self._sds_id()
        if sid is None:
            return None
        try:
            return C.sds_data(self.db.conn, sid)
        except storage.Errors:
            QMessageBox.information(self, C.ONE, DB_AWAY)
            return None

    def open_sds(self) -> None:
        got = self._sds()
        if got:
            _open_bytes(self, *got)

    def save_sds(self) -> None:
        got = self._sds()
        if not got:
            return
        path, _f = QFileDialog.getSaveFileName(self, "Sačuvaj kopiju", got[0])
        if not path:
            return
        try:
            Path(path).write_bytes(got[1])
        except OSError as e:
            QMessageBox.warning(self, C.ONE, f"Datoteka nije sačuvana: {e}")

    def remove_sds(self) -> None:
        sid = self._sds_id()
        if sid is None:
            return
        if QMessageBox.question(self, C.ONE, "Ukloniti izabrani bezbednosni list?") != QMessageBox.Yes:
            return
        ok, _ = guarded(self, C.ONE, C.remove_sds, self.db.conn, self.user, sid)
        if ok:
            self.changed = True
            self._reload_side()

    def reject(self):
        if self.dirty():
            r = QMessageBox.question(self, C.ONE, "Sačuvati izmene?",
                                     QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
            if r == QMessageBox.Cancel:
                return
            if r == QMessageBox.Save and not self.save():
                return
        super().reject()


def _move_note(m: dict) -> str:
    parts = []
    if m["kind"] == "prijem" and m.get("supplier"):
        parts.append(f"dobavljač: {m['supplier']}")
    if m["kind"] == "otpad":
        parts.append(f"{m.get('waste_code') or ''}, preuzeo: {m.get('taken_by') or ''}"
                     + (f", dok. {m['document_no']}" if m.get("document_no") else "")
                     + (", sa zalihe" if m.get("from_stock") else ""))
    if m["kind"] == "storno":
        parts.append(f"poništava unos br. {m.get('cancels')}")
    if m.get("note"):
        parts.append(m["note"])
    if m.get("cancelled"):
        parts.append("(poništeno)")
    return "; ".join(parts)


# ---------------------------------------------------------------- one movement
class MoveDialog(QDialog):
    """Books one movement of a chemical: received, opened, used up or handed over as waste."""

    def __init__(self, db, user, item: dict, kind: str, parent=None):
        super().__init__(parent)
        self.db, self.user, self.item, self.kind = db, user, item, kind
        self.move_id: int | None = None
        unit = item.get("unit") or ""
        self.setWindowTitle(f"{C.KINDS[kind]} – {item['name']}")
        f = QFormLayout(self)
        self.day = _date_edit()
        self.day.setMaximumDate(QDate.currentDate())
        f.addRow("Datum:", self.day)
        self.qty = QLineEdit()
        self.qty.setPlaceholderText(unit)
        if kind != "otvoreno":
            f.addRow(f"Količina ({unit}):", self.qty)
        self.lot = QComboBox()
        self.lot.setEditable(True)
        if kind != "prijem":
            try:
                for g in C.lots_with_stock(db.conn, item["id"]):
                    label = g["lot"] or "(bez lota)"
                    self.lot.addItem(f"{label} – preostalo {C.qty_text(g['left'], unit)}"
                                     + (f", rok {C.date_text(g['expiry'])}" if g["expiry"] else ""), g["lot"])
            except storage.Errors:
                pass
            self.lot.setCurrentIndex(0 if self.lot.count() else -1)
        f.addRow("Lot:", self.lot)
        self.expiry = _date_edit()
        self.expiry_on = QCheckBox("ima rok trajanja")
        self.expiry_on.setChecked(True)
        self.expiry_on.toggled.connect(self.expiry.setEnabled)
        self.supplier = QLineEdit()
        _completer(self.supplier, C.used_values(db.conn, "supplier"))
        if kind == "prijem":
            exp = QHBoxLayout()
            exp.addWidget(self.expiry_on)
            exp.addWidget(self.expiry)
            exp.addStretch(1)
            f.addRow("Rok trajanja:", exp)
            f.addRow("Dobavljač:", self.supplier)
        self.place = QComboBox()
        self.place.setEditable(True)
        self.place.addItems(C.places(db.conn))
        self.place.setCurrentText(item.get("storage_place") or "")
        f.addRow("Mesto:", self.place)
        self.waste = QComboBox()
        for code in C.waste_codes():
            self.waste.addItem(C.waste_label(code), code)
        self.from_stock = QCheckBox("Neiskorišćena hemikalija – skini i sa zalihe")
        self.taken_by = QLineEdit()
        self.taken_by.setPlaceholderText("firma ili osoba koja je preuzela otpad")
        _completer(self.taken_by, C.used_values(db.conn, "taken_by"))
        self.document_no = QLineEdit()
        self.document_no.setPlaceholderText("npr. broj dokumenta o kretanju otpada")
        if kind == "otpad":
            f.addRow("Kategorija otpada:", self.waste)
            f.addRow("", self.from_stock)
            f.addRow("Preuzeo:", self.taken_by)
            f.addRow("Broj dokumenta:", self.document_no)
        self.note = QLineEdit()
        f.addRow("Napomena:", self.note)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        ok = bb.addButton("Upiši", QDialogButtonBox.AcceptRole)
        ok.clicked.connect(self.book)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def lot_value(self) -> str:
        i = self.lot.currentIndex()
        if i >= 0 and self.lot.currentText() == self.lot.itemText(i):
            return self.lot.itemData(i) or ""
        return self.lot.currentText().strip()

    def book(self) -> None:
        ok, mid = guarded(self, C.ONE, C.book, self.db.conn, self.user, self.item["id"], self.kind,
                          day=_iso(self.day), qty=self.qty.text(), lot=self.lot_value(),
                          expiry=_iso(self.expiry) if self.expiry_on.isChecked() else None,
                          supplier=self.supplier.text(), place=self.place.currentText(),
                          waste_code=self.waste.currentData() or "", from_stock=self.from_stock.isChecked(),
                          taken_by=self.taken_by.text(), document_no=self.document_no.text(), note=self.note.text())
        if ok:
            self.move_id = mid
            self.accept()


# ---------------------------------------------------------------- settings
class SettingsDialog(QDialog):
    @dbguard.opening()
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Hemikalije – podešavanja")
        f = QFormLayout(self)
        self.days = QSpinBox()
        self.days.setRange(C.MIN_WARN_DAYS, C.MAX_WARN_DAYS)
        self.days.setValue(C.warn_days(db.conn))
        self.days.setSuffix(" dana")
        self.years = QSpinBox()
        self.years.setRange(C.MIN_SDS_YEARS, C.MAX_SDS_YEARS)
        self.years.setValue(C.sds_years(db.conn))
        self.years.setSuffix(" god.")
        f.addRow("Upozori na rok trajanja lota pre:", self.days)
        f.addRow("Bezbednosni list je star posle:", self.years)
        self.people = QListWidget()
        chosen = set(C.managers(db.conn))
        for u in db.users.all():
            if not u.active or not u.can("lab_work") or u.can(C.PERMISSION):
                continue
            it = QListWidgetItem(f"{u.display} ({u.username}) · {u.level_label}")
            it.setData(Qt.UserRole, u.username)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if u.username in chosen else Qt.Unchecked)
            self.people.addItem(it)
        f.addRow("I registar menjaju:", self.people)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def chosen(self) -> list[str]:
        return [self.people.item(i).data(Qt.UserRole) for i in range(self.people.count())
                if self.people.item(i).checkState() == Qt.Checked]

    def accept(self):
        ok, _ = guarded(self, C.ONE, C.set_settings, self.db.conn, self.user, days=self.days.value(),
                        years=self.years.value(), manager_names=self.chosen())
        if ok:
            super().accept()


# ---------------------------------------------------------------- the register
REG_COLUMNS = ["Naziv", "CAS", "Piktogrami", "Mesto čuvanja", "Količina", "Najviše", "Bezbednosni list",
               "Odgovorna osoba", "Za proveru"]


class ChemDialog(PlainDialog):
    @dbguard.opening()
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.manage = C.may_manage(db.conn, user)
        self.admin = C.is_admin(user)
        self.book_ok = C.may_book(user)
        self.nc = nc_open_entry()
        self.setWindowTitle(C.ONE)
        self.resize(1200, 680)
        lay = QVBoxLayout(self)
        self.warn_line = QLabel()
        self.warn_line.setWordWrap(True)
        theme.set_tone(self.warn_line, "warn")
        lay.addWidget(self.warn_line)
        rules = QLabel(C.SDS_RULES)
        rules.setWordWrap(True)
        theme.set_tone(rules, "muted")
        lay.addWidget(rules)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)

        # register
        w = QWidget()
        v = QVBoxLayout(w)
        top = QHBoxLayout()
        self.f_text = QLineEdit()
        self.f_text.setPlaceholderText("Traži: naziv, CAS, mesto, osoba, H oznaka…")
        self.f_text.setClearButtonEnabled(True)
        self.f_all = QCheckBox("Prikaži i one van upotrebe")
        top.addWidget(self.f_text, 1)
        top.addWidget(self.f_all)
        v.addLayout(top)
        self.reg = _table(REG_COLUMNS)
        self.reg.itemDoubleClicked.connect(lambda _i: self.open_item())
        self.reg.itemSelectionChanged.connect(self._enable)
        v.addWidget(self.reg, 1)
        row = QHBoxLayout()
        self.b_new = QPushButton("Nova hemikalija…")
        self.b_new.clicked.connect(self.new_item)
        self.b_open = QPushButton("Otvori…")
        self.b_open.clicked.connect(self.open_item)
        row.addWidget(self.b_new)
        row.addWidget(self.b_open)
        row.addSpacing(16)
        self.move_buttons: dict[str, QPushButton] = {}
        for kind, text in (("prijem", "Prijem…"), ("otvoreno", "Otvoreno…"), ("utroseno", "Utrošeno…"),
                           ("otpad", "Predato kao otpad…")):
            b = QPushButton(text)
            b.clicked.connect(lambda _c=False, k=kind: self.book(k))
            self.move_buttons[kind] = b
            row.addWidget(b)
        self.b_incident = QPushButton("Prosipanje / izlaganje…")
        self.b_incident.setToolTip("Upis neusaglašenosti sa podacima izabrane hemikalije")
        self.b_incident.clicked.connect(self.incident)
        row.addWidget(self.b_incident)
        row.addStretch(1)
        v.addLayout(row)
        self.tabs.addTab(w, "Registar")
        dbguard.on_typing(self, self.f_text, self.load)          # H1: one read after the typing stops
        self.f_all.toggled.connect(lambda _b: self.load())

        self.stock_table = _table(["Hemikalija", "Mesto", "Količina", "Napomena"])
        self.tabs.addTab(self.stock_table, "Količine po mestu")

        w = QWidget()
        v = QVBoxLayout(w)
        self.f_soon = QCheckBox("Samo istekli i oni kojima rok uskoro ističe")
        self.f_soon.toggled.connect(lambda _b: self.load())
        v.addWidget(self.f_soon)
        self.lot_table = _table(["Hemikalija", "Lot", "Primljeno", "Preostalo", "Rok trajanja", "Otvoreno", "Mesto",
                                 "Stanje"])
        v.addWidget(self.lot_table, 1)
        self.tabs.addTab(w, "Rok trajanja")

        self.sds_table = _table(["Hemikalija", "Bezbednosni list", "Izdanje"])
        self.sds_table.itemDoubleClicked.connect(lambda _i: self.open_item(_selected(self.sds_table)))
        self.tabs.addTab(self.sds_table, "Bezbednosni listovi")

        w = QWidget()
        v = QVBoxLayout(w)
        top = QHBoxLayout()
        today = date.today()
        self.w_from = _date_edit(date(today.year, 1, 1).isoformat())
        self.w_to = _date_edit(today.isoformat())
        self.b_waste_export = QPushButton("Izvoz otpada u Excel…")
        self.b_waste_export.clicked.connect(self.export_waste)
        top.addWidget(QLabel("Od:"))
        top.addWidget(self.w_from)
        top.addWidget(QLabel("do:"))
        top.addWidget(self.w_to)
        top.addStretch(1)
        top.addWidget(self.b_waste_export)
        v.addLayout(top)
        self.waste_table = _table(["Datum", "Hemikalija", "Količina", "Kategorija otpada", "Sa zalihe", "Preuzeo",
                                   "Dokument", "Upisao"])
        v.addWidget(self.waste_table, 1)
        self.waste_total = QLabel()
        self.waste_total.setWordWrap(True)
        theme.set_tone(self.waste_total, "muted")
        v.addWidget(self.waste_total)
        self.w_from.dateChanged.connect(lambda _d: self.load())
        self.w_to.dateChanged.connect(lambda _d: self.load())
        self.tabs.addTab(w, "Otpad")

        w = QWidget()
        v = QVBoxLayout(w)
        self.moves_table = _table(["Datum", "Hemikalija", "Vrsta", "Količina", "Lot", "Mesto", "Upisao", "Napomena"])
        self.moves_table.itemSelectionChanged.connect(self._enable)
        v.addWidget(self.moves_table, 1)
        row = QHBoxLayout()
        self.b_cancel = QPushButton("Poništi unos…")
        self.b_cancel.setToolTip("Unos ostaje zapisan; dodaje se red koji ga poništava, sa razlogom")
        self.b_cancel.clicked.connect(self.cancel_move)
        row.addWidget(self.b_cancel)
        row.addStretch(1)
        v.addLayout(row)
        self.tabs.addTab(w, "Kretanja")

        row = QHBoxLayout()
        self.b_export = QPushButton("Izvoz registra u Excel…")
        self.b_export.clicked.connect(self.export)
        self.b_settings = QPushButton("Podešavanja…")
        self.b_settings.clicked.connect(self.show_settings)
        row.addWidget(self.b_export)
        row.addWidget(self.b_settings)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.b_new.setVisible(self.manage)
        self.b_settings.setVisible(self.admin)
        self.b_incident.setVisible(self.nc is not None and self.book_ok)
        for b in self.move_buttons.values():
            b.setVisible(self.book_ok)
        self.b_cancel.setVisible(self.book_ok)
        self.reg_rows: list[dict] = []
        self.move_rows: list[dict] = []
        self.load()

    # ------------------------------------------------------------ loading
    def load(self, select: int | None = None) -> None:
        dbguard.settle(self)
        cur = select or _selected(self.reg)
        conn = self.db.conn
        try:
            self.reg_rows = C.items(conn, active_only=not self.f_all.isChecked(), text=self.f_text.text())
            p = C.problems(conn)
            per_place = C.stock(conn)
            all_lots = C.lots(conn)
            days, years = C.warn_days(conn), C.sds_years(conn)
            sds = {it["id"]: C.sds_state(conn, it["id"], years=years) for it in self.reg_rows}
            waste = C.waste(conn, _iso(self.w_from), _iso(self.w_to))
            self.move_rows = C.moves(conn)
        except storage.Errors:
            self.warn_line.setText(DB_AWAY)
            self.warn_line.show()
            return
        text = C.problems_text(p)
        self.warn_line.setText(f"Za proveru: {text}." if text else "")
        self.warn_line.setVisible(bool(text))
        totals: dict[int, float] = {}
        for g in per_place:
            totals[g["item_id"]] = round(totals.get(g["item_id"], 0.0) + g["qty"], 3)
        expiring = {g["item_id"] for g in p["expiring"]}
        over = {o["id"] for o in p["over"]}
        below = {g["item_id"] for g in p["below"]}

        rows, tones = [], []
        for it in self.reg_rows:
            state, issued = sds[it["id"]]
            flags = []
            if it["active"]:
                if state != "ok":
                    flags.append(C.SDS_TEXT[state])
                if it["id"] in expiring:
                    flags.append("rok trajanja")
                if it["id"] in over:
                    flags.append("iznad najveće količine")
                if it["id"] in below:
                    flags.append("količina ispod nule")
            else:
                flags.append("van upotrebe")
            rows.append((it["id"], it["name"], it["cas"] or "", " ".join(C.codes(it["pictograms"])),
                         it["storage_place"] or "", C.qty_text(totals.get(it["id"], 0.0), it["unit"]),
                         C.qty_text(it["max_qty"], it["unit"]),
                         C.date_text(issued) if state == "ok" else C.SDS_TEXT[state] + (
                             f" ({C.date_text(issued)})" if issued else ""),
                         it["responsible"] or "", ", ".join(flags)))
            tone = {}
            if not it["active"]:
                tone = {c: "muted" for c in range(len(REG_COLUMNS))}
            elif flags:
                tone = {8: "warn"}
                if state != "ok":
                    tone[6] = "warn"
                if it["id"] in over or it["id"] in below:
                    tone[4] = "warn"
            tones.append(tone)
        _fill(self.reg, rows, tones, stretch=8)
        for i in range(self.reg.rowCount()):
            if self.reg.item(i, 0).data(Qt.UserRole) == cur:
                self.reg.selectRow(i)

        _fill(self.stock_table,
              [(g["item_id"], g["item_name"], g["place"] or "(bez mesta)", C.qty_text(g["qty"], g["unit"]),
                "ispod nule – proverite unos" if g["qty"] < 0 else
                ("iznad najveće količine" if g["item_id"] in over else "")) for g in per_place],
              [{3: "warn"} if g["qty"] < 0 or g["item_id"] in over else {} for g in per_place], stretch=3)

        shown = [g for g in all_lots if g["left"] > 0 or g["received"] == 0]
        if self.f_soon.isChecked():
            shown = [g for g in shown if C.expiry_state(g, days)]
        _fill(self.lot_table,
              [(g["item_id"], g["item_name"], g["lot"] or "(bez lota)", C.qty_text(g["received"], g["unit"]),
                C.qty_text(g["left"], g["unit"]), C.date_text(g["expiry"]), C.date_text(g["opened"]), g["places"],
                C.expiry_text(g) if C.expiry_state(g, days) else "") for g in shown],
              [{7: "warn", 4: "warn"} if C.expiry_state(g, days) else {} for g in shown], stretch=6)

        _fill(self.sds_table, [(s["id"], s["name"], C.SDS_TEXT[s["sds_state"]], C.date_text(s["sds_issued"]))
                               for s in p["sds"]], stretch=1)

        _fill(self.waste_table,
              [(m["id"], C.date_text(m["day"]), m["item_name"], C.qty_text(m["qty"], m["unit"]),
                C.waste_label(m["waste_code"]),
                "da" if m["from_stock"] else "", m["taken_by"] or "", m["document_no"] or "",
                m["user_name"] or m["username"] or "") for m in waste], stretch=4)
        totals_text = "; ".join(f"{g['item_name']} ({g['waste_code']}): {C.qty_text(g['qty'], g['unit'])}"
                                for g in C.waste_totals(waste))
        self.waste_total.setText(f"Ukupno u periodu: {totals_text}" if totals_text else "U periodu nema predatog otpada.")

        _fill(self.moves_table,
              [(m["id"], C.date_text(m["day"]), m["item_name"], C.KINDS.get(m["kind"], m["kind"]),
                C.qty_text(m["qty"], m["unit"] or ""), m["lot"] or "", m["place"] or "",
                m["user_name"] or m["username"] or "", _move_note(m)) for m in self.move_rows],
              [{c: "muted" for c in range(8)} if m["cancelled"] or m["kind"] == "storno" else {}
               for m in self.move_rows], stretch=7)
        self._enable()

    def _enable(self) -> None:
        iid = _selected(self.reg)
        it = next((r for r in self.reg_rows if r["id"] == iid), None)
        self.b_open.setEnabled(it is not None)
        for b in self.move_buttons.values():
            b.setEnabled(bool(it) and bool(it["active"]))
        self.b_incident.setEnabled(it is not None)
        mid = _selected(self.moves_table)
        m = next((r for r in self.move_rows if r["id"] == mid), None)
        self.b_cancel.setEnabled(bool(m) and m["kind"] != "storno" and not m["cancelled"])

    # ------------------------------------------------------------ actions
    def current_item(self) -> dict | None:
        iid = _selected(self.reg)
        return next((r for r in self.reg_rows if r["id"] == iid), None)

    def new_item(self) -> None:
        d = ItemDialog(self.db, self.user, None, self)
        d.exec()
        if d.item_id:
            self.load(d.item_id)

    def open_item(self, item_id: int | None = None) -> None:
        iid = item_id or _selected(self.reg)
        if iid is None:
            return
        ItemDialog(self.db, self.user, iid, self).exec()
        self.load(iid)

    def book(self, kind: str) -> None:
        it = self.current_item()
        if it is None:
            return
        d = MoveDialog(self.db, self.user, it, kind, self)
        d.exec()
        if d.move_id:
            self.load(it["id"])

    def incident(self) -> None:
        it = self.current_item()
        if it is None or self.nc is None:
            return
        try:
            self.nc(self, self.db, self.user, place=C.NC_PLACE, description=C.nc_description(it),
                    source=C.NC_SOURCE)
        except TypeError:          # an older signature: only what every version takes
            self.nc(self, self.db, self.user, description=C.nc_description(it))

    def cancel_move(self) -> None:
        mid = _selected(self.moves_table)
        if mid is None:
            return
        reason, ok = QInputDialog.getText(self, "Poništi unos", "Razlog poništavanja (unos ostaje zapisan):")
        if not ok:
            return
        done, _ = guarded(self, C.ONE, C.cancel, self.db.conn, self.user, mid, reason)
        if done:
            self.load()

    def show_settings(self) -> None:
        if SettingsDialog(self.db, self.user, self).exec():
            self.load()

    def _export(self, title: str, name: str, fn, *args) -> None:
        path, _f = QFileDialog.getSaveFileName(self, title, name, "Excel (*.xlsx)")
        if not path:
            return
        if not path.lower().endswith(".xlsx"):
            path += ".xlsx"
        try:
            fn(self.db.conn, path, *args)
        except ImportError:
            QMessageBox.warning(self, title, "Za Excel izvoz potreban je paket openpyxl.")
            return
        except storage.Errors:
            QMessageBox.information(self, title, DB_AWAY)
            return
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, title, xlsx_out.failure(e))
            return
        QMessageBox.information(self, title, f"Sačuvano: {path}")

    def export(self) -> None:
        self._export("Izvoz registra", C.export_name("registar"), C.export_register)

    def export_waste(self) -> None:
        self._export("Izvoz otpada", C.export_name("otpad"), C.export_waste, _iso(self.w_from), _iso(self.w_to))
