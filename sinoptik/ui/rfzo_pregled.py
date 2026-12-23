"""RFZO 4c windows: the „RFZO pregled” strip of a case, the dialog that picks a Pregled code from ALL codes of the RFZO
list (suggestions first, search by any word or part of a word, diacritics ignored) and the Administrator's
„Predlozi pregleda” tab. The logic is in sinoptik/rfzo_pregled.py."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from .. import rfzo_pregled as P
from .. import storage
from ..auth import AuthError
from .lab_window import DB_AWAY, PlainDialog
from . import dbguard

TITLE = "RFZO pregled"
STAR = "★ "


def context_of(db, case: dict | None, number: str | None = None) -> dict:
    """What the suggestions read for a saved case (db.get row)."""
    if not case:
        return P.context(None, None)
    protocol = (getattr(db, "protocols", None) or {}).get(case.get("protocol_id"))
    return P.context(protocol, case.get("answers") or {}, number)


class PickDialog(PlainDialog):
    """One Pregled code for a PH number (or the whole range): every code of the list, suggestions first."""

    @dbguard.opening(TITLE)
    def __init__(self, db, user, case_number: str, ctx: dict, number: str | None = None, parent=None):
        super().__init__(parent)
        self.db, self.user, self.case_number, self.ctx = db, user, case_number, ctx
        self.line_id = None
        self.setWindowTitle(f"{TITLE} – {case_number}")
        self.resize(760, 560)
        lay = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Traži po šifri ili po reči iz naziva (npr. „stit”, „larin cel”)…")
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._enter)
        lay.addWidget(self.search)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda _i: self.save())
        lay.addWidget(self.list, 1)
        self.choices = P.choices(db.conn, ctx)
        for c in self.choices:
            item = QListWidgetItem((STAR if c["suggested"] else "") + f"{c['code']} – {c['name']}")
            item.setData(Qt.UserRole, c["code"])
            item.setToolTip("predlog" if c["suggested"] else "")
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)
        form = QFormLayout()
        self.scope = QComboBox()
        nums = P.numbers(case_number)
        for n in nums:
            self.scope.addItem(n, (P.NUM, n))
        if len(nums) > 1:
            self.scope.addItem(f"ceo raspon {case_number} (unosi se jednom)", (P.RANGE, nums[0]))
        self.scope.setCurrentIndex(max(0, self.scope.findText(number or "")))
        form.addRow("Za broj:", self.scope)
        lay.addLayout(form)
        note = QLabel("★ = predlog prema šablonu, postupku i opisu materijala; ranije izabrane šifre za isti šablon "
                      "i postupak idu napred. Lista sadrži sve RFZO šifre.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        lay.addWidget(note)
        bb = QDialogButtonBox()
        bb.addButton("Upiši šifru", QDialogButtonBox.AcceptRole)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.search.setFocus()

    def visible_codes(self) -> list[str]:
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())
                if not self.list.item(i).isHidden()]

    def _filter(self, text: str):
        first = None
        for i, c in enumerate(self.choices):
            hide = not P.matches(text, c["code"], c["name"])
            self.list.item(i).setHidden(hide)
            if not hide and first is None:
                first = i
        if first is not None:
            self.list.setCurrentRow(first)

    def _enter(self):
        if self.visible_codes():
            self.save()

    def save(self, code: str | None = None) -> int | None:
        if code is None:
            item = self.list.currentItem()
            if item is None or item.isHidden():
                return None
            code = item.data(Qt.UserRole)
        scope, num = self.scope.currentData()
        try:
            self.line_id = P.add(self.db.conn, self.user, self.case_number, code, num, scope, self.ctx)
        except (AuthError, P.PregledError) as e:
            QMessageBox.warning(self, TITLE, str(e))
            return None
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return None
        self.accept()
        return self.line_id


class CaseStrip(QWidget):
    """Under the case header: the Pregled codes of the open case, the top suggestion and „Dodaj šifru…”.
    win: the main window (db, user, case_id)."""

    def __init__(self, win, parent=None):
        super().__init__(parent)
        self.win = win
        self.case = None
        self.suggestion = None
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(QLabel("RFZO pregled:"))
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        h.addWidget(self.text, 1)
        self.b_confirm = QPushButton("Potvrdi predlog")
        self.b_confirm.setToolTip("Upisuje predloženu šifru (ništa se ne upisuje samo od sebe)")
        self.b_confirm.clicked.connect(lambda: self.confirm())
        h.addWidget(self.b_confirm)
        self.b_add = QPushButton("Dodaj šifru…")
        self.b_add.setToolTip("Sve RFZO šifre, predlozi prvi; više šifara na isti broj ili na ceo raspon")
        self.b_add.clicked.connect(lambda: self.add())
        h.addWidget(self.b_add)
        self.b_remove = QToolButton()
        self.b_remove.setText("Ukloni ▾")
        self.b_remove.setPopupMode(QToolButton.InstantPopup)
        self.b_remove.setMenu(QMenu(self.b_remove))
        h.addWidget(self.b_remove)
        self.hide()

    def set_case(self, case_id) -> None:
        user, db = self.win.user, self.win.db
        self.case = None
        if case_id is None or not P.may_set(user):
            self.hide()
            return
        try:
            case = db.get(case_id)
        except storage.Errors:
            self.hide()
            return
        if not case or not P.applies(case.get("protocol_id")) or not P.numbers(case.get("case_number") or ""):
            self.hide()
            return
        self.case = case
        self.refresh()
        self.show()

    def refresh(self) -> None:
        if self.case is None:
            return
        conn = self.win.db.conn
        try:
            self.lines = P.case_lines(conn, self.case["case_number"])
            ctx = context_of(self.win.db, self.case)
            sug = P.suggest(conn, ctx, 1)
        except storage.Errors:
            self.text.setText(DB_AWAY)
            return
        self.ctx = ctx
        names = {}
        if sug:
            from .. import rfzo as R
            names = R.code_names(conn)
        self.suggestion = sug[0][0] if sug and not self.lines else None
        if self.lines:
            self.text.setText("; ".join(P.line_text(x) for x in self.lines))
        elif self.suggestion:
            self.text.setText(f"<i>nema šifre</i> · predlog: <b>{self.suggestion}</b> – {names.get(self.suggestion, '')}")
        else:
            self.text.setText("<i>nema šifre pregleda</i>")
        self.b_confirm.setVisible(self.suggestion is not None)
        menu = self.b_remove.menu()
        menu.clear()
        for x in self.lines:
            menu.addAction(P.line_text(x), lambda lid=x["id"]: self.remove(lid))
        self.b_remove.setVisible(bool(self.lines))

    def confirm(self) -> bool:
        if not self.suggestion or self.case is None:
            return False
        try:
            P.add(self.win.db.conn, self.win.user, self.case["case_number"], self.suggestion, ctx=self.ctx)
        except (AuthError, P.PregledError) as e:
            QMessageBox.warning(self, TITLE, str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return False
        self.refresh()
        return True

    def dialog(self) -> PickDialog:
        return PickDialog(self.win.db, self.win.user, self.case["case_number"], self.ctx, parent=self)

    def add(self, code: str | None = None) -> bool:
        if self.case is None:
            return False
        d = self.dialog()
        ok = d.save(code) is not None if code else bool(d.exec())
        self.refresh()
        return ok

    def remove(self, line_id: int) -> bool:
        try:
            P.remove(self.win.db.conn, self.win.user, line_id)
        except AuthError as e:
            QMessageBox.warning(self, TITLE, str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return False
        self.refresh()
        return True


class SuggestionsTab(QWidget):
    """„Predlozi pregleda” (Administrator): the words and templates of each organ, and the organ, kind and „samo uz”
    words of each code. Saved over the shipped list; a later version of the list keeps them."""

    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        v = QVBoxLayout(self)
        v.addWidget(QLabel("<b>Organi</b> – reči (korenovi, bez kvačica) koje se traže u materijalu i šabloni "
                           "(id, odvojeni zarezom)"))
        self.organs = QTableWidget(0, 3)
        self.organs.setHorizontalHeaderLabels(("Organ", "Reči u materijalu", "Šabloni"))
        self.organs.verticalHeader().setVisible(False)
        self.organs.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        v.addWidget(self.organs, 2)
        b_org = QPushButton("Sačuvaj organe")
        b_org.clicked.connect(lambda: self.save_organs())
        v.addWidget(b_org, 0, Qt.AlignLeft)
        v.addWidget(QLabel("<b>Šifra</b> – organ(i), vrsta (bx, part, whole, tumor, margins) i reči bez kojih se ne "
                           "predlaže"))
        f = QFormLayout()
        self.code = QComboBox()
        self.code.setEditable(True)
        self.code.setInsertPolicy(QComboBox.NoInsert)
        from .. import rfzo as R
        for c in R.codes(db.conn):
            self.code.addItem(f"{c['code']} – {c['name']}", c["code"])
        self.code.completer().setFilterMode(Qt.MatchContains)
        self.code.currentIndexChanged.connect(lambda _i: self._show_code())
        f.addRow("Šifra:", self.code)
        self.c_organ = QLineEdit()
        self.c_organ.setPlaceholderText("nazivi organa iz tabele, odvojeni sa ;")
        self.c_kind = QLineEdit()
        self.c_only = QLineEdit()
        self.c_only.setPlaceholderText("prazno = predlaže se uvek kada organ odgovara")
        f.addRow("Organ(i):", self.c_organ)
        f.addRow("Vrsta:", self.c_kind)
        f.addRow("Samo uz reči:", self.c_only)
        v.addLayout(f)
        b_code = QPushButton("Sačuvaj šifru")
        b_code.clicked.connect(lambda: self.save_code())
        v.addWidget(b_code, 0, Qt.AlignLeft)
        self.load()

    @dbguard.guard(TITLE)
    def load(self):
        self.data = P.data(self.db.conn)
        self.organs.setRowCount(len(self.data["organi"]))
        for i, o in enumerate(self.data["organi"]):
            for j, val in enumerate((o["organ"], ", ".join(o["reci"]), ", ".join(o["sabloni"]))):
                item = QTableWidgetItem(val)
                if j == 0:
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                self.organs.setItem(i, j, item)
        self._show_code()

    def _show_code(self):
        code = self.code.currentData()
        v = self.data["sifre"].get(code) or {}
        self.c_organ.setText("; ".join(v.get("organ") or []))
        self.c_kind.setText(", ".join(v.get("vrsta") or []))
        self.c_only.setText(", ".join(self.data.get("samo_uz", {}).get(code) or []))

    @staticmethod
    def _split(text: str, sep: str = ",") -> list[str]:
        return [P.fold(x) if sep == "," else x.strip() for x in (text or "").split(sep) if x.strip()]

    def _save(self, changes: dict) -> bool:
        try:
            P.save_overrides(self.db.conn, self.user, changes)
        except (AuthError, P.PregledError) as e:
            QMessageBox.warning(self, TITLE, str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return False
        self.load()
        return True

    def save_organs(self) -> bool:
        changed = {}
        for i, o in enumerate(self.data["organi"]):
            words = self._split(self.organs.item(i, 1).text())
            templates = [t.strip() for t in self.organs.item(i, 2).text().split(",") if t.strip()]
            if words != o["reci"] or templates != o["sabloni"]:
                changed[o["organ"]] = dict(reci=words, sabloni=templates)
        return bool(changed) and self._save({"organi": changed})

    def save_code(self) -> bool:
        code = self.code.currentData()
        if not code:
            return False
        known = {o["organ"] for o in self.data["organi"]}
        organs = self._split(self.c_organ.text(), ";")
        bad = [o for o in organs if o not in known]
        if bad:
            QMessageBox.warning(self, TITLE, "Nepoznat organ: " + ", ".join(bad))
            return False
        return self._save({"sifre": {code: dict(organ=organs, vrsta=self._split(self.c_kind.text()))},
                           "samo_uz": {code: self._split(self.c_only.text())}})
