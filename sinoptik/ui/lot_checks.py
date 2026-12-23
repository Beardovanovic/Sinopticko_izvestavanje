"""„Verifikacija lotova…” (L2): the window of new antibody lots, the record of a verification, its confirmation,
the Administrator's rule per antibody and the Excel export; plus the warning lines other windows show.

The logic is in sinoptik/lot_checks.py; this is only the window. The technician (Imunolab) and the Administrator
enter records from the lab board; a pathologist or the Administrator confirms them from the main window's menu
„Laboratorija”. Warnings never block anything.
"""
from __future__ import annotations

from datetime import date
from html import escape as esc
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import lab as L
from .. import lot_checks as C
from .. import storage
from .. import xlsx_out
from . import theme
from . import dbguard

TITLE = "Verifikacija lotova"
COLUMNS = ("Antitelo", "Lot", "Rok", "Status", "Prvi put upisan", "Verifikacija", "Rezultat", "Uradio", "Potvrdio")
TONE = {C.PENDING: "warn", C.WAITING: "warn", C.BAD: "alarm", C.OK: "ok"}
DB_AWAY = "Baza trenutno nije dostupna, pa izmena nije sačuvana. Pokušajte ponovo za nekoliko trenutaka."


def tone_of(status: str | None) -> str:
    return "alarm" if status == C.BAD else "warn"


# ---------------------------------------------------------------- warning lines of other windows
def line_warnings(conn, order: dict) -> dict[int, str]:
    """{n: „lot 123 nije verifikovan”} of the antibody lines of one order (for „Na bojenju…”)."""
    try:
        states = C.line_states(conn, [order])
    except storage.Errors:
        return {}
    return {n: LotLine(C.warning_text(st, lot), st) for (_o, n), (st, lot) in states.items()}


class LotLine(str):
    """The text of a lot warning that also carries its status (TH2: the colour is chosen by the status, never by
    looking for words in the text)."""

    def __new__(cls, text: str, status: str | None = None):
        obj = super().__new__(cls, text)
        obj.status = status
        return obj


def annotate(conn, data: dict) -> None:
    """The board's reload: order["lot_warn"] = {n: (status, lot)} on the IHC cards in work and finished."""
    orders = [o for k in ("working", "done") for o in data.get(k) or () if o.get("kind") == "antibodies"]
    if not orders:
        return
    try:
        states = C.line_states(conn, orders)
    except storage.Errors:
        return
    for o in orders:
        mine = {n: v for (oid, n), v in states.items() if oid == o["id"]}
        if mine:
            o["lot_warn"] = mine


def card_line(lay, order: dict) -> None:
    """One line on an IHC card whose lines are stained with a lot that is not verified (or must not be used)."""
    warn = order.get("lot_warn") or {}
    if not warn:
        return
    names = {a["n"]: a["name"] for a in order.get("antibodies") or ()}
    parts = [f"{names.get(n, '?')} – {C.warning_text(st, lot)}" for n, (st, lot) in sorted(warn.items())]
    label = QLabel("Lot: " + esc("; ".join(parts)))
    label.setObjectName("labLotWarn")
    label.setWordWrap(True)
    label.setToolTip("Verifikacija lotova… na traci table")
    theme.set_tone(label, "alarm" if any(st == C.BAD for st, _l in warn.values()) else "warn")
    lay.addWidget(label)


def staining_line(box, text: str) -> None:
    """Under an antibody line of „Na bojenju…”."""
    if not text:
        return
    label = QLabel(esc(text))
    label.setObjectName("labLotWarn")
    label.setContentsMargins(22, 0, 0, 2)
    status = getattr(text, "status", None)
    if status is None:                              # a plain text (older callers): the words decide, as before
        status = C.BAD if C.warning_text(C.BAD, "").split(":", 1)[-1].strip() in text else C.PENDING
    theme.set_tone(label, "alarm" if status == C.BAD else "warn")
    box.addWidget(label)


def board_line(board, outer) -> QLabel:
    """The count of lots waiting, under the stock line of the Imunolab board (hidden while there are none)."""
    label = QLabel()
    label.setObjectName("labLotCount")
    label.setTextInteractionFlags(Qt.LinksAccessibleByMouse | Qt.LinksAccessibleByKeyboard)
    label.linkActivated.connect(lambda _href: board.show_lot_checks())
    theme.set_tone(label, "warn")
    label.hide()
    outer.addWidget(label)
    return label


def update_board_line(board) -> None:
    label = getattr(board, "lot_line", None)
    if label is None:
        return
    text = ""
    if board._shows_imuno():
        try:
            text = C.board_text(C.waiting_count(board.db.conn))
        except storage.Errors:
            return
    label.setText(esc(text) + (' – <a href="#lotovi">prikaži</a>' if board.can_act else "") if text else "")
    label.setVisible(bool(text))


def mark_section(section, db, orders) -> None:
    """Under the pathologist's IHC rows: „lot nije verifikovan” (never printed, never blocks)."""
    widgets = getattr(getattr(section, "list", None), "widgets", None) or []
    if not widgets:
        return
    try:
        states = C.line_states(db.conn, orders or [])
    except storage.Errors:
        return
    for w in widgets:
        key = (w.base.get("order"), w.base.get("n"))
        st, lot = states.get(key, (None, ""))
        label = getattr(w, "lot_label", None)
        if label is None:
            if not st:
                continue
            label = QLabel()
            label.setObjectName("ihcNotice")
            label.setWordWrap(True)
            w.layout().addWidget(label)
            w.lot_label = label
        label.setText(C.warning_text(st, lot) if st else "")
        theme.set_tone(label, tone_of(st))
        label.setVisible(bool(st))


def refresh_menu(win) -> None:
    """„Verifikacija lotova…” in the main window's menu „Laboratorija”: always for the Administrator; for a
    pathologist only while a record waits for him to confirm it (else his button stays a plain „Narudžbenice”)."""
    action = getattr(win, "a_lot_checks", None)
    if action is None:
        return
    user = win.user
    n = 0
    show = False
    if C.may_confirm(user) and win.shows("lab"):
        try:
            n = C.to_confirm(win.db.conn, user)
        except storage.Errors:
            return
        show = user is None or user.role == "admin" or n > 0
    action.setText("Verifikacija lotova" + (f" ({n})" if n else "") + "…")
    if action.isVisible() == show and getattr(win, "_lot_menu_set", False):
        return
    action.setVisible(show)
    win._lot_menu_set = True
    many = sum(a.isVisible() for a in win.lab_menu.actions()) > 1
    if (win.lab_btn.menu() is not None) != many:
        from PySide6.QtWidgets import QToolButton
        win.lab_btn.setMenu(win.lab_menu if many else None)
        win.lab_btn.setPopupMode(QToolButton.InstantPopup if many else QToolButton.DelayedPopup)
        update = getattr(win, "_update_lab_count", None)
        if update is not None:
            update()


# ---------------------------------------------------------------- dialogs
class RecordDialog(QDialog):
    """The record of one lot's verification."""

    @dbguard.opening()
    def __init__(self, row: dict, previous: str = "", parent=None, today_: date | None = None):
        super().__init__(parent)
        self.setWindowTitle(f"Verifikacija lota – {row['name']}")
        today_ = today_ or date.today()
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"<b>{esc(row['name'])}</b> · lot <b>{esc(row['lot'])}</b>"
                             + (f" · klon {esc(row['clone'])}" if row.get("clone") else "")))
        form = QFormLayout()
        day = date.fromisoformat(row["checked_on"]) if row.get("checked_on") else today_
        self.day = QDateEdit(QDate(day.year, day.month, day.day))
        self.day.setCalendarPopup(True)
        self.day.setDisplayFormat("dd.MM.yyyy.")
        self.day.setMaximumDate(QDate(today_.year, today_.month, today_.day))
        form.addRow("Datum:", self.day)
        self.tissue = QLineEdit(row.get("tissue") or "")
        self.tissue.setMaxLength(C.MAX_TEXT)
        self.tissue.setPlaceholderText("npr. tonzila, kalup 1234/26 A1")
        form.addRow("Kontrolno tkivo / kalup:", self.tissue)
        self.compared = QCheckBox("Upoređeno sa prethodnim lotom")
        self.compared.setChecked(bool(row.get("compared")) if row.get("compared") is not None else bool(previous))
        form.addRow("", self.compared)
        self.previous = QLineEdit(row.get("previous_lot") or previous)
        self.previous.setMaxLength(60)
        form.addRow("Prethodni lot:", self.previous)
        self.compared.toggled.connect(self.previous.setEnabled)
        self.previous.setEnabled(self.compared.isChecked())
        res = QHBoxLayout()
        self.ok = QRadioButton("Zadovoljava")
        self.bad = QRadioButton("Ne zadovoljava")
        if row.get("result") == "pass":
            self.ok.setChecked(True)
        elif row.get("result") == "fail":
            self.bad.setChecked(True)
        res.addWidget(self.ok)
        res.addWidget(self.bad)
        res.addStretch(1)
        form.addRow("Rezultat:", res)
        self.protocol = QLineEdit(row.get("protocol") or "")
        self.protocol.setMaxLength(C.MAX_TEXT)
        self.protocol.setPlaceholderText("nije obavezno, npr. 1:100, CC1 32 min")
        form.addRow("Razblaženje i protokol:", self.protocol)
        self.comment = QPlainTextEdit(row.get("comment") or "")
        self.comment.setMaximumHeight(80)
        form.addRow("Komentar:", self.comment)
        lay.addLayout(form)
        hint = QLabel("„Ne zadovoljava” odmah označava lot „Ne koristiti”. Upis potvrđuje patolog ili administrator "
                      "(druga osoba).")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        bb = QDialogButtonBox()
        bb.addButton("Sačuvaj", QDialogButtonBox.AcceptRole).setDefault(True)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def values(self) -> dict:
        result = "pass" if self.ok.isChecked() else "fail" if self.bad.isChecked() else ""
        return {"checked_on": self.day.date().toString(Qt.ISODate), "tissue": self.tissue.text(),
                "compared": self.compared.isChecked(), "previous": self.previous.text(), "result": result,
                "protocol": self.protocol.text(), "comment": self.comment.toPlainText()}


class RequiredDialog(QDialog):
    """„Zahteva verifikaciju lota”: one tick per antibody (Administrator)."""

    @dbguard.opening()
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Zahteva verifikaciju lota")
        self.resize(380, 520)
        lay = QVBoxLayout(self)
        hint = QLabel("Štiklirana antitela traže verifikaciju svakog novog lota. Bez kvačice novi lot nema upozorenje.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.list = QListWidget()
        off = C.switched_off(db.conn)
        for a in db.lab.antibodies():
            it = QListWidgetItem(a["name"])
            it.setData(Qt.UserRole, a["id"])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked if a["id"] in off else Qt.Checked)
            self.list.addItem(it)
        lay.addWidget(self.list, 1)
        bb = QDialogButtonBox()
        bb.addButton("Sačuvaj", QDialogButtonBox.AcceptRole).setDefault(True)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def values(self) -> dict[int, bool]:
        return {self.list.item(i).data(Qt.UserRole): self.list.item(i).checkState() == Qt.Checked
                for i in range(self.list.count())}


class LotChecksDialog(QDialog):
    """The lots: by default those waiting; „Svi lotovi” with a period for the Administrator's list and Excel."""

    @dbguard.opening()
    def __init__(self, db, user, parent=None, today_: date | None = None):
        super().__init__(parent)
        self.db, self.user, self.today = db, user, today_ or date.today()
        self.rows: list[dict] = []
        self.admin = user is None or user.role == "admin"
        self.setWindowTitle(TITLE)
        self.resize(1100, 600)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.only_open = QCheckBox("Samo lotovi koji čekaju verifikaciju ili potvrdu")
        self.only_open.setChecked(True)
        self.only_open.toggled.connect(lambda _on: self.reload())
        top.addWidget(self.only_open)
        top.addStretch(1)
        start = self.today.replace(month=1, day=1)
        self.d_from = QDateEdit(QDate(start.year, start.month, start.day))
        self.d_to = QDateEdit(QDate(self.today.year, self.today.month, self.today.day))
        self.period_label = QLabel("Period:")
        top.addWidget(self.period_label)
        for d in (self.d_from, self.d_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd.MM.yyyy.")
            d.dateChanged.connect(lambda _d: self.reload())
            top.addWidget(d)
        lay.addLayout(top)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._buttons)
        self.table.itemDoubleClicked.connect(lambda _it: self.enter() if self.b_enter.isEnabled() else None)
        lay.addWidget(self.table, 1)
        self.detail = QLabel()
        self.detail.setObjectName("hint")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.detail)
        row = QHBoxLayout()
        self.b_enter = QPushButton("Upiši verifikaciju…")
        self.b_enter.setToolTip("Imunolab: datum, kontrolno tkivo, poređenje sa prethodnim lotom, rezultat")
        self.b_enter.clicked.connect(self.enter)
        self.b_enter.setVisible(C.may_enter(user))
        self.b_confirm = QPushButton("Potvrdi…")
        self.b_confirm.setToolTip("Patolog ili administrator potvrđuje upisanu verifikaciju (druga osoba)")
        self.b_confirm.clicked.connect(self.confirm)
        self.b_confirm.setVisible(C.may_confirm(user))
        self.b_rules = QPushButton("Zahteva verifikaciju…")
        self.b_rules.setToolTip("Administrator: za koja antitela se traži verifikacija novog lota")
        self.b_rules.clicked.connect(self.rules)
        self.b_rules.setVisible(self.admin)
        self.b_export = QPushButton("Izvoz u Excel…")
        self.b_export.setToolTip("Svi lotovi perioda sa zapisom verifikacije – za inspekciju")
        self.b_export.clicked.connect(lambda: self.export())
        self.b_export.setVisible(self.admin)
        for b in (self.b_enter, self.b_confirm, self.b_rules):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.b_export)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.reload()

    def period(self) -> tuple[str, str]:
        a, b = self.d_from.date().toString(Qt.ISODate), self.d_to.date().toString(Qt.ISODate)
        return (a, b) if a <= b else (b, a)

    def reload(self) -> None:
        open_ = self.only_open.isChecked()
        for w in (self.period_label, self.d_from, self.d_to):
            w.setEnabled(not open_)
        try:
            self.rows = C.lots(self.db.conn, only_open=True) if open_ else C.lots(self.db.conn, *self.period())
        except storage.Errors:
            QMessageBox.information(self, TITLE, "Baza trenutno nije dostupna. Pokušajte ponovo.")
            self.rows = []
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            cells = (r["name"], r["lot"], L.fmt_date(r.get("expires")) if r.get("expires") else "",
                     C.STATUS_TEXT.get(r["status"], r["status"]) + ("" if r["required"] or r["status"] == C.BAD
                                                                    else " (ne zahteva)"),
                     L.fmt_date(r["seen_at"][:10]), L.fmt_date(r["checked_on"]) if r.get("checked_on") else "",
                     C.RESULTS.get(r.get("result") or "", ""), r.get("done_name") or "",
                     r.get("confirmed_name") or "")
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                if c == 3 and r["status"] in TONE and (r["required"] or r["status"] in (C.BAD, C.OK)):
                    theme.set_item_tone(it, TONE.get(r["status"]))
                self.table.setItem(i, c, it)
        self._buttons()

    def selected(self) -> dict | None:
        i = self.table.currentRow()
        return self.rows[i] if 0 <= i < len(self.rows) and self.table.selectedItems() else None

    def _buttons(self) -> None:
        r = self.selected()
        self.b_enter.setEnabled(bool(r) and not r.get("confirmed_at") and r["status"] != C.OLD)
        self.b_confirm.setEnabled(bool(r) and C.may_confirm(self.user, r))
        if not r:
            self.detail.setText("")
            return
        parts = [f"Klon: {r.get('clone') or '–'}", f"proizvođač: {r.get('maker') or '–'}"]
        if r.get("done_at"):
            parts.append(f"kontrolno tkivo: {r.get('tissue') or '–'}")
            parts.append("upoređeno sa prethodnim lotom: " + (f"da ({r['previous_lot']})" if r.get("compared") and
                                                               r.get("previous_lot") else "da" if r.get("compared")
                                                               else "ne"))
            if r.get("protocol"):
                parts.append(f"razblaženje i protokol: {r['protocol']}")
            if r.get("comment"):
                parts.append(f"komentar: {r['comment']}")
        self.detail.setText(" · ".join(parts))

    def _run(self, fn, *args, **kw) -> bool:
        try:
            fn(*args, **kw)
        except C.LotError as e:
            QMessageBox.warning(self, TITLE, str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return False
        return True

    def _select(self, antibody_id: int, lot: str) -> None:
        for i, r in enumerate(self.rows):
            if r["antibody_id"] == antibody_id and r["lot"] == lot:
                self.table.selectRow(i)
                return

    @dbguard.guard(text=dbguard.AWAY_SAVE)
    def enter(self) -> None:
        r = self.selected()
        if not r:
            return
        d = RecordDialog(r, r.get("previous_lot") or C.previous_lot(self.db.conn, r["antibody_id"], r["lot"]), self,
                         self.today)
        while d.exec():
            if self._run(C.record, self.db.lab, r["antibody_id"], r["lot"], self.user, seen_status=r["status"],
                         **d.values()):
                break
        self.reload()
        self._select(r["antibody_id"], r["lot"])

    @dbguard.guard(text=dbguard.AWAY_SAVE)
    def confirm(self) -> None:
        r = self.selected()
        if not r or not C.may_confirm(self.user, r):
            return
        result = C.RESULTS.get(r.get("result") or "", "")
        text = (f"{r['name']}, lot {r['lot']}\n\nRezultat: {result}\nKontrolno tkivo: {r.get('tissue') or '–'}\n"
                f"Uradio: {r.get('done_name') or '?'}, {L.fmt_date(r.get('checked_on'))}\n\nPotvrditi verifikaciju?")
        if QMessageBox.question(self, TITLE, text, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        self._run(C.confirm, self.db.lab, r["antibody_id"], r["lot"], self.user, seen_status=r["status"])
        self.reload()
        self._select(r["antibody_id"], r["lot"])

    @dbguard.guard()
    def rules(self) -> None:
        d = RequiredDialog(self.db, self.user, self)
        if d.exec():
            off = C.switched_off(self.db.conn)
            for antibody_id, on in d.values().items():
                if (antibody_id not in off) != on and not self._run(C.set_required, self.db.lab, antibody_id, on,
                                                                    self.user):
                    break
        self.reload()

    def export(self, path: str | None = None) -> str | None:
        period = self.period()
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel", str(Path.home() / C.export_name(*period)),
                                                  "Excel (*.xlsx)")
            if not path:
                return None
        try:
            n = C.export_xlsx(self.db.conn, path, *period)
        except storage.Errors:
            QMessageBox.information(self, TITLE, "Baza trenutno nije dostupna. Pokušajte ponovo.")
            return None
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, TITLE, xlsx_out.failure(e))
            return None
        QMessageBox.information(self, TITLE, f"Sačuvano ({n} lotova): {path}")
        return path
