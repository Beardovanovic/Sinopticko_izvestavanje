"""„Zalihe…” on the laboratory's board: the stock of every consumable (L7).

The logic is in sinoptik/supplies.py; this is only the window. Technicians and the Administrator book receipts,
use, write-offs and counts; only the Administrator edits the categories, the items and the settings (the days of
the expiry warning, the automatic deduction). The antibodies keep their own window („Antitela…”); here they only
appear in the list „Ispod minimuma / ističe uskoro”.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from .. import lab as L
from .. import storage
from .. import supplies as S
from .. import xlsx_out
from . import theme
from .lab_window import DB_AWAY, PlainDialog
from . import dbguard

TITLE = S.TITLE
COLUMNS = ("Kategorija", "Naziv", "Stanje", "Jedinica", "Minimum", "Lot", "Rok trajanja", "Dobavljač / kat. broj",
           "Mesto čuvanja", "Upozorenje")
ALL = "Sve kategorije"


def _ask(parent, dialog, save) -> bool:
    """Shows `dialog` until its values are saved or it is cancelled; a refusal keeps it open with the text."""
    while dialog.exec():
        try:
            save(dialog.values())
            return True
        except L.LabError as e:
            QMessageBox.warning(parent, TITLE, str(e))
        except storage.Errors:
            QMessageBox.information(parent, TITLE, DB_AWAY)
            return False
    return False


def _buttons(dialog, lay, ok: str = "Sačuvaj"):
    bb = QDialogButtonBox()
    bb.addButton(ok, QDialogButtonBox.AcceptRole).setDefault(True)
    bb.addButton("Odustani", QDialogButtonBox.RejectRole)
    bb.accepted.connect(dialog.accept)
    bb.rejected.connect(dialog.reject)
    lay.addWidget(bb)


class MoveDialog(QDialog):
    """One movement of an item: prijem, utrošeno, otpis or korekcija (prebrojano)."""

    def __init__(self, item: dict, kind: str, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.setWindowTitle(f"{S.KINDS[kind].capitalize()} – {item['name']}")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Sada po evidenciji: <b>{S.fmt_qty(item['qty'])} {item['unit']}</b>"))
        form = QFormLayout()
        self.qty = QLineEdit()
        self.qty.setPlaceholderText("npr. 10 ili 2,5")
        form.addRow(("Prebrojano ukupno" if kind == "correction" else "Količina") + f" ({item['unit']}):", self.qty)
        self.lot = self.expires = None
        if kind == "received":
            self.lot = QLineEdit(item.get("lot") or "")
            form.addRow("Lot:", self.lot)
            self.expires = QLineEdit(L.fmt_date(item["expires"]) if item.get("expires") else "")
            self.expires.setPlaceholderText("dd.mm.gggg. ili mm/gggg; prazno = bez roka")
            form.addRow("Rok trajanja:", self.expires)
        self.note = QLineEdit()
        self.note.setPlaceholderText({"received": "npr. broj otpremnice", "used": "npr. za šta je utrošeno",
                                      "written_off": "npr. istekao rok, oštećeno",
                                      "correction": "npr. mesečni popis"}[kind])
        form.addRow("Napomena:", self.note)
        lay.addLayout(form)
        if kind == "correction":
            hint = QLabel("Upisuje se koliko ima sada; razlika prema evidenciji ostaje zapisana.")
            hint.setObjectName("hint")
            hint.setWordWrap(True)
            lay.addWidget(hint)
        _buttons(self, lay)

    def values(self) -> dict:
        v = {"kind": self.kind, "qty": self.qty.text(), "note": self.note.text()}
        if self.lot is not None:
            v.update(lot=self.lot.text(), expires=self.expires.text())
        return v


class ItemDialog(QDialog):
    """A new item or a change of one (Administrator)."""

    def __init__(self, categories: list[dict], item: dict | None = None, parent=None, category_id=None):
        super().__init__(parent)
        it = item or {}
        self.setWindowTitle("Izmena stavke" if item else "Nova stavka")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.category = QComboBox()
        for c in categories:
            self.category.addItem(c["name"], c["id"])
        self.category.setCurrentIndex(max(0, self.category.findData(it.get("category_id") or category_id)))
        form.addRow("Kategorija:", self.category)
        self.name = QLineEdit(it.get("name") or "")
        form.addRow("Naziv:", self.name)
        self.unit = QComboBox()
        self.unit.setEditable(True)
        self.unit.addItems(["kom", "pak", "kutija", "l", "ml", "kg", "g", "test", "rolna"])
        self.unit.setCurrentText(it.get("unit") or S.DEFAULT_UNIT)
        form.addRow("Jedinica:", self.unit)
        self.min_qty = QLineEdit(S.fmt_qty(it["min_qty"]) if it.get("min_qty") else "")
        self.min_qty.setPlaceholderText("prazno = bez minimuma")
        form.addRow("Minimum:", self.min_qty)
        self.supplier = QLineEdit(it.get("supplier") or "")
        form.addRow("Dobavljač:", self.supplier)
        self.catalog_no = QLineEdit(it.get("catalog_no") or "")
        form.addRow("Kataloški broj:", self.catalog_no)
        self.place = QLineEdit(it.get("place") or "")
        self.place.setPlaceholderText("npr. ormar 2, frižider")
        form.addRow("Mesto čuvanja:", self.place)
        self.lot = QLineEdit(it.get("lot") or "")
        form.addRow("Lot:", self.lot)
        self.expires = QLineEdit(L.fmt_date(it["expires"]) if it.get("expires") else "")
        self.expires.setPlaceholderText("dd.mm.gggg. ili mm/gggg; prazno = bez roka")
        form.addRow("Rok trajanja:", self.expires)
        self.auto = QComboBox()
        self.auto.addItem("ne – samo ručno", None)
        for key, text in S.AUTO.items():
            self.auto.addItem(text, key)
        self.auto.setCurrentIndex(max(0, self.auto.findData(it.get("auto"))))
        self.auto.setToolTip("Važi samo kada je u „Podešavanja…” uključeno automatsko skidanje sa zalihe. "
                             "Pazite da ista pločica ne bude vezana dva puta (IHC pločica i nalepnica pločice).")
        form.addRow("Automatski skidaj za:", self.auto)
        self.auto_per = QLineEdit(S.fmt_qty(it["auto_per"]) if it.get("auto_per") else "1")
        form.addRow("Količina po upotrebi:", self.auto_per)
        lay.addLayout(form)
        _buttons(self, lay)

    def values(self) -> dict:
        return {"category_id": self.category.currentData(), "name": self.name.text(),
                "unit": self.unit.currentText(), "min_qty": self.min_qty.text() or 0,
                "supplier": self.supplier.text(), "catalog_no": self.catalog_no.text(), "place": self.place.text(),
                "lot": self.lot.text(), "expires": self.expires.text(), "auto": self.auto.currentData(),
                "auto_per": self.auto_per.text()}


class SettingsDialog(QDialog):
    """Podešavanja zaliha (Administrator): days of the expiry warning, the automatic deduction switch."""

    @dbguard.opening(TITLE)
    def __init__(self, conn, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Zalihe – podešavanja")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.days = QSpinBox()
        self.days.setRange(0, S.MAX_EXPIRY_DAYS)
        self.days.setValue(S.expiry_days(conn))
        self.days.setSuffix(" dana")
        form.addRow("Upozori na rok trajanja:", self.days)
        lay.addLayout(form)
        self.auto = QCheckBox("Automatski skidaj sa zalihe ono što BRPIS zna (IHC pločice, odštampane nalepnice)")
        self.auto.setChecked(S.auto_on(conn))
        lay.addWidget(self.auto)
        hint = QLabel("Skida se samo za stavke kojima je u „Izmeni…” izabrano za šta se automatski skidaju, i samo "
                      "od trenutka uključivanja. Nalepnice se broje kada se pošalju na štampač, ne kada se sačuvaju "
                      "kao PDF.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        _buttons(self, lay)

    def values(self) -> dict:
        return {"days": self.days.value(), "auto": self.auto.isChecked()}


class MovesDialog(QDialog):
    """Kretanja: every movement of an item, newest first (read only)."""

    @dbguard.opening(TITLE)
    def __init__(self, conn, item: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Kretanja – {item['name']}")
        self.resize(820, 480)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Stanje: <b>{S.fmt_qty(item['qty'])} {item['unit']}</b>"))
        rows = S.moves(conn, item["id"])
        self.table = QTableWidget(len(rows), 5)
        self.table.setHorizontalHeaderLabels(("Vreme", "Vrsta", "Količina", "Ko", "Napomena"))
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        for i, m in enumerate(rows):
            qty = ("prebrojano " + S.fmt_qty(m["counted"]) + f" (razlika {S.fmt_qty(m['qty'])})"
                   if m["kind"] == "correction" else ("+" if m["qty"] > 0 else "") + S.fmt_qty(m["qty"]))
            note = m["note"] or ""
            if m.get("lot") or m.get("expires"):
                note = "; ".join(t for t in (f"lot {m['lot']}" if m.get("lot") else "",
                                             f"rok {L.fmt_date(m['expires'])}" if m.get("expires") else "", note) if t)
            when = L.fmt_date(m["at"][:10]) + " " + m["at"][11:16]
            for j, text in enumerate((when, S.move_text(m), qty, m["name"] or "", note)):
                cell = QTableWidgetItem(text)
                if j == 2:
                    cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(i, j, cell)
        lay.addWidget(self.table)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        lay.addWidget(close, 0, Qt.AlignRight)


class CategoriesDialog(PlainDialog):
    """Kategorije (Administrator): add, rename, take off the list."""

    def __init__(self, conn, user, parent=None):
        super().__init__(parent)
        self.conn, self.user = conn, user
        self.setWindowTitle("Kategorije potrošnog materijala")
        self.resize(460, 420)
        lay = QVBoxLayout(self)
        self.list = QListWidget()
        lay.addWidget(self.list)
        row = QHBoxLayout()
        for text, slot in (("Nova…", self.add), ("Preimenuj…", self.rename), ("Ukloni sa spiska", self.remove)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.refresh()

    @dbguard.guard(TITLE)
    def refresh(self):
        self.list.clear()
        for c in S.categories(self.conn):
            it = QListWidgetItem(c["name"])
            it.setData(Qt.UserRole, c["id"])
            self.list.addItem(it)

    def _id(self):
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else None

    def _run(self, fn, *args) -> bool:
        try:
            fn(self.conn, self.user, *args)
        except L.LabError as e:
            QMessageBox.warning(self, TITLE, str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return False
        self.refresh()
        return True

    def add(self, name: str | None = None):
        if name is None:
            name, ok = QInputDialog.getText(self, "Nova kategorija", "Naziv:")
            if not ok:
                return
        self._run(S.add_category, name)

    def rename(self, name: str | None = None):
        cid = self._id()
        if cid is None:
            return
        if name is None:
            name, ok = QInputDialog.getText(self, "Preimenuj kategoriju", "Naziv:", text=self.list.currentItem().text())
            if not ok:
                return
        self._run(S.rename_category, cid, name)

    def remove(self):
        cid = self._id()
        if cid is not None:
            self._run(S.set_category_active, cid, False)


class SuppliesDialog(PlainDialog):
    """„Zalihe potrošnog materijala”: the list, the movements, the warnings, the Excel exports."""

    def __init__(self, db, user, parent=None, warnings_only: bool = False, today_: str | None = None):
        super().__init__(parent)
        self.db, self.user, self.today = db, user, today_
        self.rows: list[dict] = []
        self.setWindowTitle(TITLE)
        self.resize(1240, 720)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.category = QComboBox()
        self.category.currentIndexChanged.connect(lambda _i: self.show_rows())     # SU1: filters in memory
        top.addWidget(self.category)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Traži po nazivu, dobavljaču, kataloškom broju ili mestu…")
        self._typed = dbguard.Debounce(self, self.show_rows)        # SU1: no database read at a key press
        self.search.textChanged.connect(self._typed)
        top.addWidget(self.search, 1)
        self.only_warn = QCheckBox("Samo ispod minimuma / ističe uskoro")
        self.only_warn.setChecked(warnings_only)
        self.only_warn.toggled.connect(lambda _on: self.reload())
        top.addWidget(self.only_warn)
        lay.addLayout(top)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._selection)
        self.table.doubleClicked.connect(lambda _i: self.show_moves())
        lay.addWidget(self.table, 1)
        self.summary = QLabel()
        self.summary.setObjectName("hint")
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        book = QHBoxLayout()
        self.move_buttons = {}
        for kind, text in (("received", "Prijem…"), ("used", "Utrošeno…"), ("written_off", "Otpis…"),
                           ("correction", "Korekcija (prebrojano)…")):
            b = QPushButton(text)
            b.clicked.connect(lambda _c=False, k=kind: self.book(k))
            book.addWidget(b)
            self.move_buttons[kind] = b
        self.b_moves = QPushButton("Kretanja…")
        self.b_moves.clicked.connect(lambda: self.show_moves())
        book.addWidget(self.b_moves)
        book.addStretch(1)
        self.b_export = QPushButton("Izvoz zaliha u Excel…")
        self.b_export.clicked.connect(lambda: self.export("stock"))
        self.b_order = QPushButton("Predlog narudžbine (Excel)…")
        self.b_order.clicked.connect(lambda: self.export("order"))
        book.addWidget(self.b_export)
        book.addWidget(self.b_order)
        lay.addLayout(book)
        admin = QHBoxLayout()
        self.b_new = QPushButton("Nova stavka…")
        self.b_new.clicked.connect(lambda: self.edit_item(new=True))
        self.b_edit = QPushButton("Izmeni…")
        self.b_edit.clicked.connect(lambda: self.edit_item())
        self.b_remove = QPushButton("Ukloni sa spiska")
        self.b_remove.clicked.connect(self.remove_item)
        self.b_categories = QPushButton("Kategorije…")
        self.b_categories.clicked.connect(self.show_categories)
        self.b_settings = QPushButton("Podešavanja…")
        self.b_settings.clicked.connect(self.edit_settings)
        self.admin_buttons = (self.b_new, self.b_edit, self.b_remove, self.b_categories, self.b_settings)
        for b in self.admin_buttons:
            admin.addWidget(b)
            b.setVisible(S.may_admin(user))
        admin.addStretch(1)
        self.status = QLabel()
        admin.addWidget(self.status)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        admin.addWidget(close)
        lay.addLayout(admin)
        for b in self.move_buttons.values():
            b.setVisible(S.may_book(user))
        self._fill_categories()
        self.reload()

    # ------------------------------------------------------------------ the table
    def _fill_categories(self):
        keep = self.category.currentData()
        self.category.blockSignals(True)
        self.category.clear()
        self.category.addItem(ALL, None)
        try:
            for c in S.categories(self.db.conn):
                self.category.addItem(c["name"], c["id"])
        except storage.Errors:
            pass
        self.category.setCurrentIndex(max(0, self.category.findData(keep)))
        self.category.blockSignals(False)

    def _matches(self, r: dict) -> bool:
        cid = self.category.currentData()
        if cid is not None and r.get("category_id") != cid:
            return False
        q = self.search.text().strip().casefold()
        if q and not any(q in str(r.get(k) or "").casefold() for k in ("name", "supplier", "catalog_no", "place",
                                                                       "category")):
            return False
        return True

    def reload(self):
        """Reads the register (and books the IHC usage); the search field and the category only filter what was
        read (SU1: typing used to read everything again, twice, at every key)."""
        try:
            S.sync_ihc(self.db.conn)
            days = S.expiry_days(self.db.conn)
            warnings = S.warnings(self.db.conn, self.today)
            if self.only_warn.isChecked():
                rows = warnings
            else:
                rows = [{**it, "reasons": S.item_reasons(it, self.today, days), "antibody": False}
                        for it in S.items(self.db.conn)]
            auto = S.auto_on(self.db.conn)
        except dbguard.errors():
            dbguard.tell(self, TITLE, DB_AWAY)
            return
        self._read = (rows, days, len(warnings), auto)
        self.show_rows()

    def show_rows(self):
        """The rows read last, filtered by the category and the search text (no database read)."""
        if self._typed.pending:
            self._typed.timer.stop()
        rows, days, n_warn, auto = getattr(self, "_read", None) or ([], 0, 0, False)
        keep = self._selected()
        self.rows = [r for r in rows if self._matches(r)]
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            if r["antibody"]:
                cells = (r["category"], r["name"], "", "", "", "", "", "", "„Antitela…”", ", ".join(r["reasons"]))
            else:
                cells = (r["category"] or "", r["name"], S.fmt_qty(r["qty"]), r["unit"],
                         S.fmt_qty(r["min_qty"]) if r["min_qty"] else "", r["lot"] or "",
                         L.fmt_date(r["expires"]) if r["expires"] else "",
                         " · ".join(t for t in (r["supplier"], r["catalog_no"]) if t), r["place"] or "",
                         ", ".join(r["reasons"]))
            tone = None
            if r["reasons"]:
                tone = "alarm" if any("istek" in x or "nije" in x for x in r["reasons"]) or \
                    (not r["antibody"] and r["qty"] <= 0) else "warn"
            for j, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                if j in (2, 4):
                    cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if r["antibody"]:
                    cell.setToolTip("Antitela se vode u „Antitela…” (Imunolab).")
                if tone and j in (2, 9):
                    theme.set_item_tone(cell, tone)
                self.table.setItem(i, j, cell)
        if keep is not None:
            i = next((i for i, r in enumerate(self.rows) if r["id"] == keep["id"] and not r["antibody"]), -1)
            if i >= 0:
                self.table.selectRow(i)
        auto = " Automatsko skidanje sa zalihe je uključeno." if auto else ""
        self.summary.setText(f"Ispod minimuma ili ističe uskoro (u narednih {days} dana): {n_warn}.{auto} "
                             "Stanje je zbir svih prijema, utrošaka, otpisa i korekcija; rad laboratorije se ne "
                             "zaustavlja ni kada je stanje nula.")
        self._selection()

    def _selected(self) -> dict | None:
        rows = {i.row() for i in self.table.selectedIndexes()}
        return self.rows[min(rows)] if rows and min(rows) < len(self.rows) else None

    @dbguard.guard(TITLE)
    def _item(self) -> dict | None:
        r = self._selected()
        if r is None or r["antibody"]:
            return None
        return S.item(self.db.conn, r["id"])

    def _selection(self):
        on = self._item() is not None
        for b in (*self.move_buttons.values(), self.b_moves, self.b_edit, self.b_remove):
            b.setEnabled(on)

    def select_item(self, item_id: int) -> bool:
        i = next((i for i, r in enumerate(self.rows) if r["id"] == item_id and not r["antibody"]), -1)
        if i >= 0:
            self.table.selectRow(i)
        return i >= 0

    # ------------------------------------------------------------------ actions
    def book(self, kind: str, values: dict | None = None) -> bool:
        it = self._item()
        if it is None:
            return False

        def save(v):
            S.book(self.db.conn, self.user, it["id"], v["kind"], v["qty"], v.get("note", ""), v.get("lot", ""),
                   v.get("expires", ""))
        if values is not None:
            ok = self._direct(save, values)
        else:
            ok = _ask(self, MoveDialog(it, kind, self), save)
        if ok:
            self.reload()
        return ok

    def _direct(self, save, values) -> bool:
        """For tests and scripted use: the save of a dialog without showing it."""
        try:
            save(values)
            return True
        except L.LabError as e:
            self.status.setText(str(e))
        except storage.Errors:
            self.status.setText(DB_AWAY)
        return False

    def show_moves(self):
        it = self._item()
        if it is not None:
            MovesDialog(self.db.conn, it, self).exec()

    @dbguard.guard(TITLE, default=False)
    def edit_item(self, new: bool = False, values: dict | None = None) -> bool:
        it = None if new else self._item()
        if not new and it is None:
            return False
        cats = S.categories(self.db.conn)

        def save(v):
            self._saved = S.save_item(self.db.conn, self.user, None if new else it["id"], **v)
        ok = self._direct(save, values) if values is not None else \
            _ask(self, ItemDialog(cats, it, self, category_id=self.category.currentData()), save)
        if ok:
            self.reload()
            self.select_item(self._saved)
        return ok

    def remove_item(self):
        it = self._item()
        if it is None:
            return
        if QMessageBox.question(self, TITLE, f"Ukloniti „{it['name']}” sa spiska? Kretanja ostaju zapisana.") \
                != QMessageBox.Yes:
            return
        if self._direct(lambda _v: S.set_item_active(self.db.conn, self.user, it["id"], False), {}):
            self.reload()

    def show_categories(self):
        CategoriesDialog(self.db.conn, self.user, self).exec()
        self._fill_categories()
        self.reload()

    def edit_settings(self, values: dict | None = None) -> bool:
        def save(v):
            S.set_expiry_days(self.db.conn, self.user, v["days"])
            S.set_auto(self.db.conn, self.user, v["auto"])
        ok = self._direct(save, values) if values is not None else \
            _ask(self, SettingsDialog(self.db.conn, self), save)
        if ok:
            self.reload()
        return ok

    def export(self, kind: str, path: str | None = None) -> str | None:
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel",
                                                  str(Path.home() / S.export_name(kind, self.today)), "Excel (*.xlsx)")
            if not path:
                return None
        try:
            n = S.export_stock_xlsx(self.db.conn, path, self.today) if kind == "stock" else \
                S.export_order_xlsx(self.db.conn, path)
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return None
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, TITLE, xlsx_out.failure(e))
            return None
        self.status.setText(f"Sačuvano ({n} {'stavka' if n % 10 == 1 and n % 100 != 11 else 'stavki'}): {path}")
        return path


def counter_text(n: int) -> str:
    """The board's action: „Zalihe…” or „Zalihe (3)…” when something is below its minimum or expires soon."""
    return f"Zalihe ({n})…" if n else "Zalihe…"
