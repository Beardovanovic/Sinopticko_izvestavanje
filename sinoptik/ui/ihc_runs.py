"""„Kontrole bojenja…” on the laboratory board: the staining runs and their controls, the slides to stain again.
Imunolab (3a): also which slides a lot stained. Histolab (3b, 3c): the special stains and the daily HE control of
each stainer. The logic is in sinoptik/ihc_runs.py."""
from __future__ import annotations

from datetime import date, timedelta
from html import escape as esc

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDateEdit, QDialogButtonBox, QFileDialog, QFrame,
                               QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QScrollArea, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout,
                               QWidget)

from .. import ihc_runs as R
from .. import lab as L
from .. import storage
from .. import xlsx_out
from . import theme
from .lab_window import DB_AWAY, PlainDialog

TITLE = "Kontrole bojenja"
TICKS = (("—", None), ("u redu", True), ("nije u redu", False))
HINTS = {R.IMUNO: "Kontrola se upisuje za ER, PR, HER2 i PD-L1: jedna kontrolna pločica po turi bojenja. Tura je "
                  "dan + stainer + tura; pločice u nju idu iz „Na bojenju…”.",
         R.HISTO: "Specijalna bojenja: jedna kontrolna pločica po bojenju u turi. Pločica ulazi u današnju turu "
                  "kada je kartica „Završeno i predato”. Koja bojenja imaju kontrolu određuje administrator "
                  "(Analize…). HE: jedna kontrola dnevno za svaki stainer."}
EMPTY = {R.IMUNO: "Nema tura bojenja sa ER, PR, HER2 ili PD-L1 u ovom periodu.",
         R.HISTO: "Nema tura specijalnih bojenja u ovom periodu."}
STATE_TONE = {R.OK: "ok", R.FAILED: "alarm", R.PENDING: "warn", R.REPEATING: "warn"}


def tick_box(value) -> QComboBox:
    c = QComboBox()
    for text, v in TICKS:
        c.addItem(text, v)
    c.setCurrentIndex(0 if value is None else 1 if value else 2)
    return c


def slides_text(n: int) -> str:
    """„1 pločica”, „3 pločice”, „5 pločica” (Serbian counting)."""
    word = "pločice" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "pločica"
    return f"{n} {word}"


def _qdate(d: date) -> QDate:
    return QDate(d.year, d.month, d.day)


def _iso(q: QDate) -> str:
    return q.toString(Qt.ISODate)


class RunBox(QGroupBox):
    """One run: a row per controlled antibody (positive, negative, tissue, comment) and its two buttons."""

    def __init__(self, dialog, run: dict):
        super().__init__(R.run_label(run) + (" · specijalna bojenja" if run.get("lab") == R.HISTO else ""))
        self.dialog, self.run = dialog, run
        lay = QVBoxLayout(self)
        state = QLabel(R.STATE_TEXT[run["state"]] if run["state"] else "")
        theme.set_tone(state, STATE_TONE.get(run["state"]))
        lay.addWidget(state)
        self.state_label = state
        grid = QGridLayout()
        first = "Bojenje" if run.get("lab") == R.HISTO else "Antitelo"
        for col, head in enumerate((first, "Pozitivna", "Negativna", "Kontrolno tkivo / kalup", "Komentar", "")):
            grid.addWidget(QLabel(f"<b>{head}</b>"), 0, col)
        self.rows = []
        for i, c in enumerate(run["controls"], 1):
            pos, neg = tick_box(c["pos_ok"]), tick_box(c["neg_ok"])
            tissue, comment = QLineEdit(c.get("tissue") or ""), QLineEdit(c.get("comment") or "")
            for e in (tissue, comment):
                e.setMaxLength(R.MAX_TEXT)
            tissue.setPlaceholderText("npr. tonzila, K-12")
            who = QLabel(f"{esc(c['by_name'] or '')}, {L.fmt_dt(c['at'])}" if c.get("at") else "")
            who.setObjectName("hint")
            grid.addWidget(QLabel(f"{esc(c['antibody'])} ({slides_text(c['slides'])})"), i, 0)
            for col, w in enumerate((pos, neg, tissue, comment, who), 1):
                grid.addWidget(w, i, col)
            self.rows.append((c, pos, neg, tissue, comment))
        lay.addLayout(grid)
        buttons = QHBoxLayout()
        self.ok_all = QPushButton("Sve kontrole u redu")
        self.ok_all.setToolTip("Sve kontrole ove ture koje još nisu ocenjene: pozitivna i negativna u redu")
        self.ok_all.clicked.connect(self.all_ok)
        self.save_btn = QPushButton("Sačuvaj")
        self.save_btn.clicked.connect(self.save)
        buttons.addStretch(1)
        buttons.addWidget(self.ok_all)
        buttons.addWidget(self.save_btn)
        lay.addLayout(buttons)

    def save(self) -> None:
        def write():
            for c, pos, neg, tissue, comment in self.rows:
                values = (pos.currentData(), neg.currentData(), tissue.text().strip(), comment.text().strip())
                before = (c["pos_ok"] if c["pos_ok"] is None else bool(c["pos_ok"]),
                          c["neg_ok"] if c["neg_ok"] is None else bool(c["neg_ok"]),
                          c.get("tissue") or "", c.get("comment") or "")
                if values != before:
                    R.judge(self.dialog.db.conn, self.run["id"], c["antibody"], self.dialog.user, pos_ok=values[0],
                            neg_ok=values[1], tissue=values[2], comment=values[3])
        if self.dialog.guard(write):
            self.dialog.reload()

    def all_ok(self) -> None:
        tissue = next((t.text().strip() for _c, _p, _n, t, _m in self.rows if t.text().strip()), "")
        if self.dialog.guard(R.all_ok, self.dialog.db.conn, self.run["id"], self.dialog.user, tissue=tissue):
            self.dialog.reload()


class ControlsDialog(PlainDialog):
    def __init__(self, db, user, parent=None, lab: str | None = None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.labs = [k for k in (R.IMUNO, R.HISTO) if k in L.user_labs(user)] or [R.IMUNO]
        self.lab = lab if lab in self.labs else self.labs[0]
        self.setWindowTitle(TITLE)
        self.resize(980, 680)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.lab_box = QComboBox()
        for k in self.labs:
            self.lab_box.addItem(L.LABS[k], k)
        self.lab_box.setCurrentIndex(self.lab_box.findData(self.lab))
        self.lab_box.currentIndexChanged.connect(self._lab_changed)
        self.lab_label = QLabel("Laboratorija:")
        for w in (self.lab_label, self.lab_box):
            w.setVisible(len(self.labs) > 1)
            top.addWidget(w)
        today = date.today()
        self.date_from = QDateEdit(_qdate(today - timedelta(days=R.DAYS_SHOWN)))
        self.date_to = QDateEdit(_qdate(today))
        for d in (self.date_from, self.date_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd.MM.yyyy.")
            d.dateChanged.connect(lambda *_: self.reload())
        top.addWidget(QLabel("Od:"))
        top.addWidget(self.date_from)
        top.addWidget(QLabel("do:"))
        top.addWidget(self.date_to)
        top.addStretch(1)
        lay.addLayout(top)
        hint = QLabel(HINTS[self.lab])
        self.hint = hint
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        # runs
        self.runs_inner = QWidget()
        self.runs_lay = QVBoxLayout(self.runs_inner)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setWidget(self.runs_inner)
        self.tabs.addTab(area, "Ture bojenja")
        # slides to stain again
        rep = QWidget()
        rl = QVBoxLayout(rep)
        self.repeat_table = QTableWidget(0, 4)
        self.repeat_table.setHorizontalHeaderLabels(["PH broj", "Kalup", "Antitelo", "Tura čija kontrola nije prošla"])
        self.repeat_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.repeat_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.repeat_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.repeat_table.verticalHeader().setVisible(False)
        rl.addWidget(self.repeat_table, 1)
        row = QHBoxLayout()
        self.stainer = QComboBox()
        self.tura = QComboBox()
        self.tura.setEditable(True)
        self.tura.addItems(["1", "2", "3", "4"])
        self.repeat_btn = QPushButton("Na bojenju ponovo")
        self.repeat_btn.setToolTip("Izabrane pločice idu u današnju turu ovog stainer aparata, povezane sa turom "
                                   "čija kontrola nije prošla")
        self.repeat_btn.clicked.connect(self.repeat)
        for w in (QLabel("Stainer:"), self.stainer, QLabel("Tura:"), self.tura, self.repeat_btn):
            row.addWidget(w)
        row.addStretch(1)
        rl.addLayout(row)
        self.tabs.addTab(rep, "Ponoviti")
        # lot
        lot = QWidget()
        ll = QVBoxLayout(lot)
        lrow = QHBoxLayout()
        self.lot = QLineEdit()
        self.lot.setPlaceholderText("broj lota")
        self.lot.returnPressed.connect(self.find_lot)
        find = QPushButton("Traži")
        find.clicked.connect(self.find_lot)
        lrow.addWidget(QLabel("Lot:"))
        lrow.addWidget(self.lot)
        lrow.addWidget(find)
        lrow.addStretch(1)
        ll.addLayout(lrow)
        self.lot_table = QTableWidget(0, 6)
        self.lot_table.setHorizontalHeaderLabels(["Tura", "PH broj", "ID pacijenta", "Kalup", "Antitelo", "Klon"])
        self.lot_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.lot_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.lot_table.verticalHeader().setVisible(False)
        ll.addWidget(self.lot_table, 1)
        self.lot_note = QLabel()
        ll.addWidget(self.lot_note)
        self.tabs.addTab(lot, "Pločice po lotu")
        self.tabs.addTab(self._he_tab(), "HE kontrola")
        bb = QDialogButtonBox()
        self.export_btn = bb.addButton("Izvoz u Excel…", QDialogButtonBox.ActionRole)
        self.export_btn.clicked.connect(self.export)
        bb.addButton("Zatvori", QDialogButtonBox.RejectRole)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.boxes: list[RunBox] = []
        self.he_rows: list[tuple] = []
        self._lab_changed()

    def _he_tab(self) -> QWidget:
        """3c: today's HE control of each stainer, and the ticks of the period."""
        he = QWidget()
        hl = QVBoxLayout(he)
        hl.addWidget(QLabel("<b>Danas</b>"))
        self.he_box = QWidget()
        self.he_grid = QGridLayout(self.he_box)
        self.he_grid.setContentsMargins(0, 0, 0, 0)
        hl.addWidget(self.he_box)
        row = QHBoxLayout()
        row.addStretch(1)
        self.he_ok_all = QPushButton("Sve HE kontrole u redu")
        self.he_ok_all.setToolTip("Svi stainer aparati čija HE kontrola danas još nije upisana: u redu")
        self.he_ok_all.clicked.connect(self.he_all_ok)
        self.he_save = QPushButton("Sačuvaj HE kontrolu")
        self.he_save.clicked.connect(self.he_store)
        row.addWidget(self.he_ok_all)
        row.addWidget(self.he_save)
        hl.addLayout(row)
        hl.addWidget(QLabel("<b>Ranije</b>"))
        self.he_table = QTableWidget(0, 5)
        self.he_table.setHorizontalHeaderLabels(["Datum", "Stainer", "HE kontrola", "Komentar", "Upisao/la"])
        self.he_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.he_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.he_table.verticalHeader().setVisible(False)
        hl.addWidget(self.he_table, 1)
        return he

    def _lab_changed(self, *_):
        self.lab = self.lab_box.currentData() or self.lab
        self.hint.setText(HINTS[self.lab])
        self.tabs.setTabVisible(2, self.lab == R.IMUNO)        # the lots are the antibodies'
        self.tabs.setTabVisible(3, self.lab == R.HISTO)        # HE is stained in Histolab
        if self.tabs.currentIndex() in (2, 3) and not self.tabs.isTabVisible(self.tabs.currentIndex()):
            self.tabs.setCurrentIndex(0)
        self.reload()

    # ---------------------------------------------------------------- helpers
    def guard(self, fn, *args, **kw) -> bool:
        try:
            fn(*args, **kw)
            return True
        except (R.RunError, L.LabError) as e:
            QMessageBox.warning(self, TITLE, str(e))
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
        return False

    def period(self) -> tuple[str, str]:
        a, b = _iso(self.date_from.date()), _iso(self.date_to.date())
        return (a, b) if a <= b else (b, a)

    # ---------------------------------------------------------------- reading
    def reload(self) -> None:
        try:
            runs = R.runs(self.db.conn, *self.period(), lab=self.lab)
            waiting = R.to_repeat(self.db.conn, self.lab)
            stainers = self.db.lab.devices("stainer")
            he = R.he_today(self.db.conn) if self.lab == R.HISTO else []
            he_past = R.he_history(self.db.conn, *self.period()) if self.lab == R.HISTO else []
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return
        while self.runs_lay.count():
            item = self.runs_lay.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.boxes = []
        with_controls = [r for r in runs if r["controls"]]
        for run in with_controls:
            box = RunBox(self, run)
            self.boxes.append(box)
            self.runs_lay.addWidget(box)
        rest = len(runs) - len(with_controls)
        note = QLabel((EMPTY[self.lab] if not with_controls else "")
                      + (f" Tura bez antitela sa kontrolom: {rest}." if rest else ""))
        note.setObjectName("hint")
        self.runs_lay.addWidget(note)
        self.runs_lay.addStretch(1)
        pending = sum(1 for r in with_controls if r["state"] == R.PENDING)
        self.tabs.setTabText(0, f"Ture bojenja ({pending} čeka)" if pending else "Ture bojenja")
        self.waiting = waiting
        self.repeat_table.setRowCount(len(waiting))
        for i, x in enumerate(waiting):
            run = {"day": x["day"], "tura": x["tura"], "stainer": x["stainer"]}
            for col, text in enumerate((x.get("case_number") or "", L.block_cell(x), x["name"], R.run_label(run))):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, x["id"])
                self.repeat_table.setItem(i, col, item)
        self.tabs.setTabText(1, f"Ponoviti ({len(waiting)})" if waiting else "Ponoviti")
        keep = self.stainer.currentData()
        self.stainer.clear()
        self.stainer.addItem("— nije upisan —", None)
        for d in stainers:
            self.stainer.addItem(d["name"], d["id"])
        self.stainer.setCurrentIndex(max(0, self.stainer.findData(keep)))
        self.repeat_btn.setEnabled(bool(waiting))
        self._fill_he(he, he_past)

    def _fill_he(self, today: list[dict], past: list[dict]) -> None:
        while self.he_grid.count():
            item = self.he_grid.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.he_rows = []
        for col, head in enumerate(("Stainer", "HE kontrola", "Komentar", "")):
            self.he_grid.addWidget(QLabel(f"<b>{head}</b>"), 0, col)
        for i, x in enumerate(today, 1):
            tick = tick_box(None if x["ok"] is None else bool(x["ok"]))
            comment = QLineEdit(x.get("comment") or "")
            comment.setMaxLength(R.MAX_TEXT)
            who = QLabel(f"{esc(x['by_name'] or '')}, {L.fmt_dt(x['at'])}" if x.get("at") else "")
            who.setObjectName("hint")
            for col, w in enumerate((QLabel(esc(x["stainer"])), tick, comment, who)):
                self.he_grid.addWidget(w, i, col)
            self.he_rows.append((x, tick, comment))
        waiting = sum(1 for x in today if x["ok"] is None)
        self.tabs.setTabText(3, f"HE kontrola ({waiting} čeka)" if waiting else "HE kontrola")
        self.he_ok_all.setEnabled(bool(waiting))
        self.he_table.setRowCount(len(past))
        for i, x in enumerate(past):
            for col, text in enumerate((R._day(x["day"]), x["stainer"], R._tick(bool(x["ok"])), x.get("comment") or "",
                                        f"{x.get('by_name') or ''}, {L.fmt_dt(x['at'])}")):
                item = QTableWidgetItem(text)
                if col == 2:
                    theme.set_item_tone(item, "ok" if x["ok"] else "alarm")
                self.he_table.setItem(i, col, item)

    def he_store(self) -> None:
        def write():
            for x, tick, comment in self.he_rows:
                ok, text = tick.currentData(), comment.text().strip()
                before = (None if x["ok"] is None else bool(x["ok"]), x.get("comment") or "")
                if ok is not None and (ok, text) != before:
                    R.he_mark(self.db.conn, x["stainer_id"], ok, self.user, comment=text)
        if self.guard(write):
            self.reload()

    def he_all_ok(self) -> None:
        def write():
            for x, _tick, comment in self.he_rows:
                if x["ok"] is None:
                    R.he_mark(self.db.conn, x["stainer_id"], True, self.user, comment=comment.text().strip())
        if self.guard(write):
            self.reload()

    def selected_repeats(self) -> list[int]:
        rows = sorted({i.row() for i in self.repeat_table.selectedIndexes()}) or range(self.repeat_table.rowCount())
        return [self.repeat_table.item(r, 0).data(Qt.UserRole) for r in rows]

    # ---------------------------------------------------------------- actions
    def repeat(self) -> None:
        ids = self.selected_repeats()
        if self.guard(R.repeat, self.db.conn, ids, self.user, stainer_id=self.stainer.currentData(),
                      tura=self.tura.currentText(), lab=self.lab):
            self.reload()

    def find_lot(self) -> None:
        try:
            rows = R.by_lot(self.db.conn, self.lot.text())
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return
        self.lot_table.setRowCount(len(rows))
        for i, x in enumerate(rows):
            run = {"day": x["day"], "tura": x["tura"], "stainer": x["stainer"]}
            for col, text in enumerate((R.run_label(run), x.get("case_number") or "", x.get("patient_id") or "",
                                        L.block_cell(x), x["name"], x.get("clone") or "")):
                self.lot_table.setItem(i, col, QTableWidgetItem(text))
        self.lot_note.setText(f"Lotom „{self.lot.text().strip()}” obojeno je {len(rows)} pločica."
                              if self.lot.text().strip() else "")

    def export(self) -> None:
        a, b = self.period()
        name = (f"kontrole bojenja{' histolab' if self.lab == R.HISTO else ''} "
                f"{a[8:10]}.{a[5:7]}.{a[:4]}-{b[8:10]}.{b[5:7]}.{b[:4]}.xlsx")
        path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel", name, "Excel (*.xlsx)")
        if not path:
            return
        try:
            R.export_xlsx(self.db.conn, path, a, b, self.lab)
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, TITLE, xlsx_out.failure(e))
            return
        QMessageBox.information(self, TITLE, f"Sačuvano: {path}")
