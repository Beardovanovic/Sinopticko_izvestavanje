"""„Nova narudžbenica sa uputnice…” (v0.60.1): the laboratory enters an order a doctor wrote by hand on a paper
Uputnica.

The technician types the PH number (the usual rules, casenum), picks what is ordered from his own laboratory's
analyses – Imunolab: antibodies and block with the same menus as the pathologist's ordering, „Dodaj kalup”
included – and writes (or picks) the doctor who ordered on paper. A case already in Sinoptik gives the patient ID,
the organ and its pathologist, and the order shows on that case like any other; without one the order lives in the
laboratory's register only, and the patient ID is typed from the paper. No patient names (v0.32).

The order is then an ordinary order: it waits in „Naručene”, and the card and the printed order say
„Sa uputnice (doktor) · upisala laboratorija: tehničar, vreme” (lab.PAPER_ACTION).
"""
from __future__ import annotations

from html import escape as esc

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from .. import casenum
from .. import lab as L
from .. import storage
from ..auth import UNASSIGNED, ui_visible
from ..db import organ_name
from .lab_orders import AntibodyGrid, BlockSection, _antibody_area, ask_expired, fill_num_combo, num_combo
from .lab_window import DB_AWAY, PlainDialog

TITLE = "Narudžbenica sa uputnice"
NO_CASE = ("Slučaj sa ovim brojem nije u BRPIS-u. Narudžbenica se vodi samo u laboratoriji – ID pacijenta "
           "prepišite sa uputnice.")


def find_case(db, text: str) -> tuple[dict | None, str]:
    """The case a typed PH number belongs to: ({case_id, case_number, patient_id, organ, pathologist,
    pathologist_user}, "") when it is in Sinoptik, (None, "") when it is a good number of no case yet, and
    (None, reason) when the text is not a PH number. A number inside a range finds the range; when several cases
    hold it, the one with exactly these numbers wins, else the first."""
    k, why = casenum.check(text)
    if k is None:
        return None, why
    found = db.numbered_cases(k.text())
    if not found:
        return None, ""
    hit = next((c for c in found if c["exact"]), found[0])
    row = db.conn.execute("SELECT id, case_number, patient_id, protocol_id, pathologist, assigned_to FROM cases"
                          " WHERE id=?", (hit["id"],)).fetchone()
    protocol = db.protocols.get(row["protocol_id"]) if row["protocol_id"] else None
    assigned = row["assigned_to"] if row["assigned_to"] and row["assigned_to"] != UNASSIGNED else None
    return {"case_id": row["id"], "case_number": row["case_number"], "patient_id": row["patient_id"] or "",
            "organ": organ_name(protocol) if protocol else "", "pathologist": row["pathologist"] or "",
            "pathologist_user": assigned}, ""


def doctors(db) -> list:
    """Who can order on paper: the active pathologists and residents, by name."""
    return [u for u in db.users.all() if u.active and u.role in ("pathologist", "resident")]


class PaperOrderDialog(PlainDialog):
    """The form. lab: the laboratory the board shows (imuno | histo | both) – the analyses offered are those of the
    user's own laboratories within it."""

    def __init__(self, db, user, lab: str = "both", parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.case: dict | None = None
        self.ids: list[int] = []
        self.extra: list[BlockSection] = []
        mine = L.user_labs(user)
        self.labs = tuple(k for k in mine if lab not in L.LABS or k == lab) or mine
        self.setWindowTitle(TITLE)
        self.resize(820, 560)
        lay = QVBoxLayout(self)
        intro = QLabel("Lekar je naručio na papirnoj uputnici: prepišite je ovde. Narudžbenica zatim ide u "
                       "„Naručene” kao svaka druga, sa oznakom „sa uputnice” i vašim imenom.")
        intro.setWordWrap(True)
        intro.setObjectName("hint")
        lay.addWidget(intro)
        form = QFormLayout()
        self.number = QLineEdit()
        self.number.setPlaceholderText("npr. 1234/26")
        self.number.setMaximumWidth(200)
        self._case_timer = QTimer(self, singleShot=True, interval=300)
        self._case_timer.timeout.connect(self._look_up)
        self.number.textChanged.connect(lambda _t: self._case_timer.start())
        self.number.textChanged.connect(lambda _t: self._numbers_changed())
        self.number.editingFinished.connect(self._look_up)
        form.addRow("Broj slučaja (PH):", self.number)
        self.case_note = QLabel()
        self.case_note.setWordWrap(True)
        self.case_note.setObjectName("hint")
        form.addRow("", self.case_note)
        self.patient = QLineEdit()
        self.patient.setMaximumWidth(200)
        self.patient.setToolTip("ID pacijenta bolnice (bez imena). Kada je slučaj u BRPIS-u, uzima se sa slučaja.")
        form.addRow("ID pacijenta:", self.patient)
        self.doctor = QComboBox()
        self.doctor.setEditable(True)
        self.doctor.setInsertPolicy(QComboBox.NoInsert)
        self.doctor.setMinimumWidth(300)
        self.doctor.lineEdit().setMaxLength(L.MAX_SENDOUT_TEXT)
        self.doctor.lineEdit().setPlaceholderText("izaberite ili upišite ime sa uputnice")
        try:
            people = doctors(db)
        except storage.Errors:
            people = []
        for u in people:
            self.doctor.addItem(u.display, u.username)
        self.doctor.setCurrentIndex(-1)
        self.doctor.setToolTip("Lekar koji je potpisao uputnicu: sa spiska korisnika ili upisan rukom")
        form.addRow("Lekar koji je naručio:", self.doctor)
        self.service = QComboBox()
        self.service.setMinimumWidth(340)
        self.service.currentIndexChanged.connect(self._service_changed)
        form.addRow("Analiza:", self.service)
        lay.addLayout(form)

        row = QHBoxLayout()
        self.num_label = QLabel("Broj:")              # schema 22: a range case – the number the block is from
        self.num = num_combo()
        self.block_label = QLabel("Kalup:")
        self.block = QLineEdit()
        self.block.setPlaceholderText("npr. A3")
        self.block.setMaximumWidth(130)
        self.levels_label = QLabel("Broj nivoa:")
        self.levels = QSpinBox()
        self.levels.setRange(1, L.MAX_LEVELS)
        self.levels.setValue(3)
        self.reserve_label = QLabel("Rezerva slučaja:")
        self.reserve = QLineEdit()
        self.reserve.setPlaceholderText("nnnn/yy")
        self.reserve.setMaximumWidth(130)
        for w in (self.num_label, self.num, self.block_label, self.block, self.levels_label, self.levels,
                  self.reserve_label, self.reserve):
            row.addWidget(w)
        row.addStretch(1)
        lay.addLayout(row)
        self.sendout_row = QWidget()
        sr = QHBoxLayout(self.sendout_row)
        sr.setContentsMargins(0, 0, 0, 0)
        self.send_blocks = QCheckBox("kalup(i)")
        self.send_slides = QCheckBox("pločice")
        self.request = QComboBox()
        self.dest = QComboBox()
        for combo, width in ((self.request, 200), (self.dest, 260)):
            combo.setEditable(True)
            combo.setInsertPolicy(QComboBox.NoInsert)
            combo.setMinimumWidth(width)
            combo.lineEdit().setMaxLength(L.MAX_SENDOUT_TEXT)
        for w in (QLabel("Šalje se:"), self.send_blocks, self.send_slides, QLabel("Tražena analiza:"), self.request,
                  QLabel("Odredište:"), self.dest):
            sr.addWidget(w)
        sr.addStretch(1)
        lay.addWidget(self.sendout_row)

        self.grid = AntibodyGrid()
        self.grid_area = _antibody_area(self.grid)
        lay.addWidget(self.grid_area)
        self.blocks_area = QScrollArea()
        self.blocks_area.setWidgetResizable(True)
        self.blocks_area.setFrameShape(QFrame.NoFrame)
        self.blocks_inner = QWidget()
        self.blocks_lay = QVBoxLayout(self.blocks_inner)
        self.blocks_lay.setContentsMargins(0, 0, 0, 0)
        self.blocks_lay.addStretch(1)
        self.blocks_area.setWidget(self.blocks_inner)
        self.blocks_inner.setAutoFillBackground(False)
        self.blocks_area.viewport().setAutoFillBackground(False)
        lay.addWidget(self.blocks_area, 1)
        self.add_block_btn = QPushButton("Dodaj kalup")
        self.add_block_btn.setObjectName("labSmall")
        self.add_block_btn.setToolTip("Još jedan kalup ovog slučaja, sa svojim antitelima – svaki kalup je posebna "
                                      "narudžbenica")
        self.add_block_btn.clicked.connect(lambda _=False: self.add_block())
        brow = QHBoxLayout()
        brow.addWidget(self.add_block_btn)
        brow.addStretch(1)
        lay.addLayout(brow)
        lay.addStretch(0)

        buttons = QDialogButtonBox()
        self.ok_btn = buttons.addButton("Upiši narudžbenicu", QDialogButtonBox.AcceptRole)
        buttons.addButton("Otkaži", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

        self._load_services()
        self._service_changed()
        self._look_up()

    # ------------------------------------------------------------------ the case
    def _look_up(self):
        text = self.number.text().strip()
        if not text:
            self.case = None
            self.case_note.setText("")
            self.patient.setReadOnly(False)
            return
        try:
            case, why = find_case(self.db, text)
        except storage.Errors:
            case, why = None, "Baza trenutno nije dostupna."
        before, self.case = self.case, case
        if case:
            bits = [f"<b>{esc(case['case_number'])}</b>", esc(case["organ"]), esc(case["pathologist"])]
            self.case_note.setText("Slučaj u BRPIS-u: " + " · ".join(b for b in bits if b))
            self.patient.setText(case["patient_id"])
            self.patient.setReadOnly(True)
            if not self.doctor.currentText().strip() and case["pathologist"]:
                i = self.doctor.findData(case["pathologist_user"]) if case["pathologist_user"] else -1
                if i >= 0:
                    self.doctor.setCurrentIndex(i)
                else:
                    self.doctor.setEditText(case["pathologist"])
        else:
            self.case_note.setText(esc(why) if why else NO_CASE)
            if before is not None:                 # the number no longer finds that case: its patient ID goes
                self.patient.clear()
            self.patient.setReadOnly(False)
        if self._kind() == "reserve" and not self.reserve.text().strip():
            self.reserve.setText(case["case_number"] if case else casenum.tidy(text))

    # ------------------------------------------------------------------ the analysis
    def _load_services(self):
        try:
            services = [s for s in self.db.lab.services() if s["lab"] in self.labs]
        except storage.Errors:
            services = []
        self.service.blockSignals(True)
        self.service.clear()
        self.service.addItem("— izaberite analizu —", None)
        last = None
        for s in services:
            if last is not None and s["lab"] != last:
                self.service.insertSeparator(self.service.count())
            last = s["lab"]
            self.service.addItem(L.service_label(s) if len(self.labs) > 1 else s["name"], s)
        self.service.blockSignals(False)
        try:
            antibodies = self.db.lab.antibodies()
        except storage.Errors:
            antibodies = []
        self.grid.set_antibodies(antibodies)

    def _kind(self) -> str | None:
        s = self.service.currentData()
        return s["kind"] if s else None

    def _blocks_allowed(self) -> bool:
        return self._kind() == "antibodies"

    def numbers(self) -> list[str]:
        """The numbers of the typed case when it is a range (11123-11128/26); [] for one number."""
        return L.range_numbers(self.number.text()) if hasattr(self, "number") else []

    def _numbers_changed(self) -> None:
        if not hasattr(self, "num"):
            return
        nums = self.numbers()
        fill_num_combo(self.num, nums)
        for section in self.extra:
            section.set_numbers(nums)
        self._service_changed()

    def _num_of(self, combo) -> str:
        return (combo.currentData() or "") if self.numbers() else ""

    def _part_nums(self) -> list[str]:
        """The number of a range case of the first block and of every block added (schema 22)."""
        return [self._num_of(self.num)] + [self._num_of(section.num) for section in self.extra]

    def _service_changed(self, _i=None):
        kind = self._kind()
        for w in (self.block_label, self.block):
            w.setVisible(kind in ("plain", "antibodies", "levels", "sendout"))
        from .lab_orders import _block_word
        _block_word(self.block_label, self.block, self.service.currentData())   # „Razmaz” on the cytology bench
        nums = self.numbers()
        if self.num.count() != (len(nums) + 1 if nums else 0):
            fill_num_combo(self.num, nums)
        for w in (self.num_label, self.num):           # every order of a range case names its number
            w.setVisible(bool(nums) and kind is not None)
        for w in (self.levels_label, self.levels):
            w.setVisible(kind == "levels")
        for w in (self.reserve_label, self.reserve):
            w.setVisible(kind == "reserve")
        if kind == "reserve" and not self.reserve.text().strip():
            self.reserve.setText(self.case["case_number"] if self.case else casenum.tidy(self.number.text()))
        self.sendout_row.setVisible(kind == "sendout")
        if kind == "sendout":
            self._load_sendout_lists()
        self.grid_area.setVisible(kind == "antibodies")
        if kind != "antibodies":
            self._clear_blocks()
        self.add_block_btn.setVisible(self._blocks_allowed())
        self.blocks_area.setVisible(self._blocks_allowed() and bool(self.extra))
        self.ok_btn.setEnabled(kind is not None)

    def _load_sendout_lists(self):
        s = self.service.currentData()
        try:
            items = self.db.lab.sendout_items(s["lab"])
        except storage.Errors:
            return
        for combo, kind in ((self.request, "request"), (self.dest, "dest")):
            text = combo.currentText()
            combo.clear()
            combo.addItems([i["name"] for i in items if i["kind"] == kind])
            combo.setCurrentIndex(-1)
            combo.setEditText(text)

    def add_block(self) -> BlockSection | None:
        if not self._blocks_allowed():
            return None
        section = BlockSection(self.grid.items, self.blocks_inner)
        section.set_numbers(self.numbers())
        section.remove_requested.connect(self.remove_block)
        self.blocks_lay.insertWidget(self.blocks_lay.count() - 1, section)
        self.extra.append(section)
        self.blocks_area.setVisible(True)
        section.block.setFocus()
        return section

    def remove_block(self, section) -> None:
        if section not in self.extra or not section.grid.empty():
            return
        self.extra.remove(section)
        self.blocks_lay.removeWidget(section)
        section.setParent(None)
        section.deleteLater()
        self.blocks_area.setVisible(bool(self.extra))

    def _clear_blocks(self) -> None:
        for section in self.extra:
            self.blocks_lay.removeWidget(section)
            section.setParent(None)
            section.deleteLater()
        self.extra = []

    def _material(self) -> str:
        blocks, slides = self.send_blocks.isChecked(), self.send_slides.isChecked()
        return "both" if blocks and slides else "blocks" if blocks else "slides" if slides else ""

    def _parts(self) -> list[tuple[str, list[int]]]:
        parts = [(self.block.text(), self.grid.picked() if self._kind() == "antibodies" else ())]
        for i, section in enumerate(self.extra, 2):
            try:
                parts.append((section.block.text(), section.grid.picked()))
            except L.LabError as e:
                name = " ".join(section.block.text().split()) or f"br. {i}"
                raise L.LabError(f"Kalup {name}: {e}") from None
        return parts

    def _doctor(self) -> tuple[str, str | None]:
        """(the name as written, the account of the doctor when one was picked from the list)."""
        text = " ".join(self.doctor.currentText().split())
        i = self.doctor.currentIndex()
        picked = self.doctor.itemData(i) if i >= 0 and self.doctor.itemText(i) == self.doctor.currentText() else None
        return text, picked

    # ------------------------------------------------------------------ saving
    def save(self):
        s = self.service.currentData()
        if not s:
            return
        self._look_up()
        k, why = casenum.check(self.number.text())
        if k is None:
            QMessageBox.warning(self, TITLE, why)
            return
        doctor, doctor_user = self._doctor()
        if not doctor:
            QMessageBox.warning(self, TITLE, "Upišite lekara koji je naručio na uputnici.")
            return
        try:
            parts = self._parts()
        except L.LabError as e:
            QMessageBox.warning(self, TITLE, str(e))
            return
        kind = s["kind"]
        fields = {"levels": self.levels.value() if kind == "levels" else None,
                  "reserve": self.reserve.text() if kind == "reserve" else ""}
        if kind == "sendout":
            fields.update(dest=self.dest.currentText(), material=self._material(), request=self.request.currentText())
        ids = list(dict.fromkeys(a for _b, picked in parts for a in picked))
        try:
            expired = self.db.lab.expired_antibodies(ids)
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return
        case = self.case or {"case_id": None, "case_number": k.text(), "patient_id": self.patient.text().strip(),
                             "organ": "", "pathologist": "", "pathologist_user": None}
        doctor_user = doctor_user if doctor_user is not None else case["pathologist_user"]
        nums = self._part_nums()
        try:
            self.db.lab.check_many(s["id"], parts, levels=fields["levels"], reserve=fields["reserve"],
                                   case_number=case["case_number"], nums=nums) \
                if kind == "antibodies" else self.db.lab.check(
                    s["id"], block=parts[0][0], antibodies=parts[0][1], case_number=case["case_number"],
                    num=nums[0], **fields)
            if not ask_expired(self, expired):
                return
            self.ids = self.db.lab.create_many(
                case_number=case["case_number"], service_id=s["id"], user=self.user, parts=parts,
                case_id=case["case_id"], patient_id=case["patient_id"], organ=case["organ"], pathologist=doctor,
                pathologist_user=doctor_user, paper=True, nums=nums, **fields)
        except L.LabError as e:
            QMessageBox.warning(self, TITLE, str(e))
            return
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return
        self.accept()


def open_dialog(board) -> list[int]:
    """From the board: the ids of the orders entered ([] when the user gave up)."""
    if not ui_visible(board.user, "lab_paper_order"):
        return []
    d = PaperOrderDialog(board.db, board.user, board.scope, board)
    d.exec()
    return d.ids
