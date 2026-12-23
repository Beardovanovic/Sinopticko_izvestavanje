"""„Stope pozitivnosti…” (Laboratorija ▾): positivity rates of IHC markers from signed cases (positivity.py).

Left: every marker the Administrator left on, with its results, positive (or lost) and the rate (the median for the
Ki-67 distributions) of the chosen period and tumour site; a rate outside the expected range is marked. Right: the
categories of the chosen marker and a simple trend of the last 12 periods. „Izvoz u Excel…” writes all of it.
The Administrator also gets „Podešavanja…”: markers on/off, the expected range and more antibody names.
No counts per person anywhere.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate, QRectF, Qt, QTimer
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QFileDialog,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox,
                               QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import positivity as P
from .. import storage
from .. import xlsx_out
from . import theme
from . import dbguard

TITLE = "Stope pozitivnosti"
HINT = ("Samo potpisani slučajevi, jedan rezultat po slučaju i markeru: odgovor protokola, a kada ga nema red "
        "„Imunofenotip”. Datum je dan potpisivanja (ili potpisanog dodatka). Bez brojeva po lekarima.")
TREND_N = 12


def _fmt(v) -> str:
    return "" if v is None else f"{v:g}".replace(".", ",")


def _item(text, align_right: bool = False) -> QTableWidgetItem:
    it = QTableWidgetItem("" if text is None else str(text))
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    if align_right:
        it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return it


class TrendBars(QWidget):
    """The headline of each period as a bar (the value written above it, the number of results under it); a bar
    outside the expected range in the alarm colour, the range as two dashed lines."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(170)
        self.points: list[tuple[str, float | None, int, str | None]] = []
        self.low = self.high = None
        self.top = 100.0

    def set_points(self, points, low=None, high=None) -> None:
        self.points, self.low, self.high = list(points), low, high
        vals = [v for _l, v, _n, _f in self.points if v is not None] + [x for x in (low, high) if x is not None]
        self.top = max(10.0, min(100.0, max(vals) * 1.15)) if vals else 100.0
        self.update()

    def paintEvent(self, _event):                      # noqa: N802 (Qt)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        left, right, top, bottom = 8, 8, 18, 34
        plot_h = max(10, h - top - bottom)
        n = max(1, len(self.points))
        slot = (w - left - right) / n
        text = theme.color("text")
        muted = theme.color("muted")
        p.setPen(QPen(theme.color("border"), 1))
        p.drawLine(left, top + plot_h, w - right, top + plot_h)

        def y_of(v: float) -> float:
            return top + plot_h - plot_h * min(v, self.top) / self.top

        for i, (label, v, cnt, flag) in enumerate(self.points):
            x = left + i * slot
            if v is not None:
                y = y_of(v)
                p.fillRect(QRectF(x + slot * 0.18, y, slot * 0.64, top + plot_h - y),
                           theme.color("alarm" if flag else "info"))
                p.setPen(text)
                p.drawText(QRectF(x, y - 16, slot, 14), Qt.AlignCenter, _fmt(v))
            p.setPen(muted)
            p.drawText(QRectF(x, top + plot_h + 2, slot, 14), Qt.AlignCenter, label)
            p.drawText(QRectF(x, top + plot_h + 16, slot, 14), Qt.AlignCenter, f"n={cnt}")
        pen = QPen(theme.color("warn"), 1, Qt.DashLine)
        p.setPen(pen)
        for lim in (self.low, self.high):
            if lim is not None:
                y = y_of(lim)
                p.drawLine(left, int(y), w - right, int(y))
        p.end()


class SettingsDialog(QDialog):
    """The Administrator: which markers are followed, the expected range of each, more antibody names."""

    @dbguard.opening()
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Stope pozitivnosti – podešavanja")
        self.resize(1000, 640)
        lay = QVBoxLayout(self)
        hint = QLabel("Uključite markere koje pratite (podrazumevano svi). Očekivani opseg stope (ili medijane za "
                      "Ki-67) nije obavezan: period van opsega se samo označi. Dodatni nazivi: kako se antitelo zove u "
                      "spisku laboratorije, ako ga program ne prepozna sam (odvojeni zarezom).")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Prati", "Marker", "Od %", "Do %", "Dodatni nazivi antitela"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        conf = P.settings(db.conn)
        self.rows = []
        for m in P.SHOWN:
            c = conf[m.key]
            r = self.table.rowCount()
            self.table.insertRow(r)
            box = QCheckBox()
            box.setChecked(c["enabled"])
            low, high = QLineEdit(_fmt(c["low"])), QLineEdit(_fmt(c["high"]))
            for e in (low, high):
                e.setPlaceholderText("—")
                e.setMaxLength(6)
            names = QLineEdit(c["aliases"])
            names.setEnabled(m.rows is not None)
            names.setPlaceholderText("" if m.rows is not None else "samo iz protokola")
            self.table.setCellWidget(r, 0, box)
            self.table.setItem(r, 1, _item(m.label))
            self.table.setCellWidget(r, 2, low)
            self.table.setCellWidget(r, 3, high)
            self.table.setCellWidget(r, 4, names)
            self.rows.append((m, box, low, high, names))
        btns = QHBoxLayout()
        btns.addStretch(1)
        ok = QPushButton("Sačuvaj")
        ok.setDefault(True)
        ok.clicked.connect(self._save)
        cancel = QPushButton("Odustani")
        cancel.clicked.connect(self.reject)
        btns.addWidget(ok)
        btns.addWidget(cancel)
        lay.addLayout(btns)

    def values(self) -> dict:
        return {m.key: {"enabled": box.isChecked(), "low": low.text().strip(), "high": high.text().strip(),
                        "aliases": names.text()} for m, box, low, high, names in self.rows}

    def _save(self):
        try:
            P.save_settings(self.db.conn, self.values(), self.user)
        except P.SettingsError as e:
            QMessageBox.warning(self, "Podešavanja", str(e))
            return
        except storage.Errors as e:
            QMessageBox.warning(self, "Podešavanja", f"Baza trenutno nije dostupna: {e}")
            return
        self.accept()


class PositivityDialog(QDialog):
    @dbguard.opening()
    def __init__(self, db, user=None, protocols: dict | None = None, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.protocols = protocols if protocols is not None else (getattr(db, "protocols", None) or {})
        self.setWindowTitle(TITLE)
        self.resize(1180, 720)
        self.conf: dict = {}
        self.res: dict = {}
        self.stats: dict = {}
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Period:"))
        self.kind = QComboBox()
        for k, label in P.PERIODS:
            self.kind.addItem(label, k)
        today = date.today()
        self.year = QSpinBox()
        self.year.setRange(2000, 2100)
        self.year.setValue(today.year)
        self.part = QComboBox()
        self.d_from, self.d_to = QDateEdit(), QDateEdit()
        for d, v in ((self.d_from, QDate(today.year, 1, 1)), (self.d_to, QDate(today.year, today.month, today.day))):
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd.MM.yyyy.")
            d.setDate(v)
        for w in (self.kind, self.year, self.part, self.d_from, self.d_to):
            top.addWidget(w)
        top.addSpacing(12)
        top.addWidget(QLabel("Sedište / protokol:"))
        self.site = QComboBox()
        self.site.setMinimumWidth(260)
        top.addWidget(self.site, 1)
        self.export_btn = QPushButton("Izvoz u Excel…")
        self.export_btn.clicked.connect(self.export)
        top.addWidget(self.export_btn)
        self.settings_btn = QPushButton("Podešavanja…")
        self.settings_btn.setToolTip("Markeri koji se prate, očekivani opseg, dodatni nazivi antitela (administrator)")
        self.settings_btn.clicked.connect(self.edit_settings)
        self.settings_btn.setVisible(user is None or getattr(user, "role", None) == "admin")
        top.addWidget(self.settings_btn)
        lay.addLayout(top)
        hint = QLabel(HINT)
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        split = QSplitter()
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Marker", "Rezultata", "Pozitivnih", "Stopa", "Očekivano", ""])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self.show_marker)
        split.addWidget(self.table)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(6, 0, 0, 0)
        self.m_title = QLabel()
        self.m_title.setObjectName("sectionTitle")
        self.m_title.setWordWrap(True)
        self.m_note = QLabel()
        self.m_note.setObjectName("hint")
        self.m_note.setWordWrap(True)
        self.cats = QTableWidget(0, 3)
        self.cats.setHorizontalHeaderLabels(["Kategorija", "Broj", "%"])
        self.cats.verticalHeader().setVisible(False)
        self.cats.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.cats.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.trend_title = QLabel()
        self.bars = TrendBars()
        rl.addWidget(self.m_title)
        rl.addWidget(self.m_note)
        rl.addWidget(self.cats, 1)
        rl.addWidget(self.trend_title)
        rl.addWidget(self.bars)
        split.addWidget(right)
        split.setSizes([560, 620])
        lay.addWidget(split, 1)
        self.status = QLabel()
        lay.addWidget(self.status)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.close)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        lay.addLayout(row)
        self._fill_parts()
        self.kind.currentIndexChanged.connect(self._kind_changed)
        for sig in (self.year.valueChanged, self.part.currentIndexChanged, self.site.currentIndexChanged,
                    self.d_from.dateChanged, self.d_to.dateChanged):
            sig.connect(self.redraw)
        self._kind_changed()
        self._pending = QTimer(self)
        self._pending.setSingleShot(True)
        self._pending.setInterval(800)
        self._pending.timeout.connect(self.reload)
        self.reload()
        self._attach_live()

    # ------------------------------------------------------------ period and site
    def _fill_parts(self) -> None:
        kind = self.kind.currentData()
        self.part.blockSignals(True)
        self.part.clear()
        today = date.today()
        if kind == "month":
            for i, name in enumerate(P.MONTHS, 1):
                self.part.addItem(name, i)
            self.part.setCurrentIndex(today.month - 1)
        elif kind == "quarter":
            for q in range(1, 5):
                self.part.addItem(f"{q}. kvartal", q)
            self.part.setCurrentIndex((today.month - 1) // 3)
        self.part.blockSignals(False)

    def _kind_changed(self, *_):
        kind = self.kind.currentData()
        self._fill_parts()
        self.year.setVisible(kind != "custom")
        self.part.setVisible(kind in ("month", "quarter"))
        self.d_from.setVisible(kind == "custom")
        self.d_to.setVisible(kind == "custom")
        self.redraw()

    def period(self) -> P.Period:
        kind = self.kind.currentData()
        if kind == "custom":
            return P.custom_period(self.d_from.date().toPython(), self.d_to.date().toPython())
        return P.period_of(kind, self.year.value(), self.part.currentData() or 1)

    def site_key(self):
        return self.site.currentData() or None

    def _fill_sites(self) -> None:
        keep = self.site_key()
        self.site.blockSignals(True)
        self.site.clear()
        self.site.addItem("Sva sedišta", "")
        for key, label in P.sites_with_results(self.res, self.protocols):
            self.site.addItem(label, key)
        i = self.site.findData(keep or "")
        self.site.setCurrentIndex(max(0, i))
        self.site.blockSignals(False)

    # ------------------------------------------------------------ reading and drawing
    def reload(self) -> None:
        try:
            self.conf = P.settings(self.db.conn)
            self.res = P.results(self.db.conn, self.conf)
        except storage.Errors as e:
            self.status.setText(f"Baza trenutno nije dostupna: {e}")
            return
        self._fill_sites()
        self.redraw()

    def redraw(self, *_):
        if not self.conf and not self.res:
            return
        period, site = self.period(), self.site_key()
        keep = self.current_key()
        markers = P.enabled_markers(self.conf)
        self.stats = {m.key: P.stat(m, self.res.get(m.key, {}), period, site, self.protocols, self.conf)
                      for m in markers}
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for m in markers:
            s = self.stats[m.key]
            r = self.table.rowCount()
            self.table.insertRow(r)
            name = _item(m.label)
            name.setData(Qt.UserRole, m.key)
            self.table.setItem(r, 0, name)
            self.table.setItem(r, 1, _item(s.n, True))
            self.table.setItem(r, 2, _item("" if m.numeric else s.positive, True))
            self.table.setItem(r, 3, _item(P.headline_text(s) if s.n else "", True))
            self.table.setItem(r, 4, _item(P.range_text(s)))
            flag = _item(P.FLAG_TEXT.get(s.flag, ""))
            if s.flag:
                theme.set_item_tone(flag, "alarm")
                theme.set_item_tone(self.table.item(r, 3), "alarm")
            self.table.setItem(r, 5, flag)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.blockSignals(False)
        row = next((r for r in range(self.table.rowCount())
                    if self.table.item(r, 0).data(Qt.UserRole) == keep), 0 if self.table.rowCount() else -1)
        if row >= 0:
            self.table.selectRow(row)
        self.show_marker()
        total = sum(1 for m in markers if self.stats[m.key].n)
        self.status.setText(f"{period.label}: {total} od {len(markers)} markera ima rezultate.")

    def current_key(self) -> str | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        it = self.table.item(rows[0].row(), 0)
        return it.data(Qt.UserRole) if it else None

    def show_marker(self) -> None:
        key = self.current_key()
        m = P.BY_KEY.get(key) if key else None
        self.cats.setRowCount(0)
        if m is None or key not in self.stats:
            self.m_title.setText("")
            self.m_note.setText("")
            self.bars.set_points([])
            self.trend_title.setText("")
            return
        s = self.stats[key]
        head = P.headline_text(s) if s.n else "nema rezultata"
        what = "medijana" if m.numeric else f"stopa {m.positive_label}"
        self.m_title.setText(f"<b>{m.label}</b> – {s.n} rezultata, {what}: {head}"
                             + (f" ({P.FLAG_TEXT[s.flag]}: {P.range_text(s)})" if s.flag else ""))
        self.m_note.setText(m.note)
        self.m_note.setVisible(bool(m.note))
        for code, label, k, pct in s.cats:
            r = self.cats.rowCount()
            self.cats.insertRow(r)
            self.cats.setItem(r, 0, _item(label))
            self.cats.setItem(r, 1, _item(k, True))
            self.cats.setItem(r, 2, _item(_fmt(pct), True))
            if code in m.positive and k:
                theme.set_item_tone(self.cats.item(r, 0), "info")
        kind = self.kind.currentData()
        tr = P.trend(m, self.res.get(key, {}), kind, self.period(), self.site_key(), self.protocols, self.conf,
                     TREND_N)
        self.bars.set_points([(P.short_label(kind, p), st.headline, st.n, st.flag) for p, st in tr], s.low, s.high)
        self.trend_title.setText(f"Trend ({'medijana' if m.numeric else 'stopa %'}, poslednjih {TREND_N} perioda):")

    # ------------------------------------------------------------ actions
    @dbguard.guard()
    def export(self) -> None:
        p = self.period()
        default = str(Path.home() / f"stope_pozitivnosti_{p.start:%Y%m%d}_{p.end:%Y%m%d}.xlsx")
        path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel", default, "Excel (*.xlsx)")
        if not path:
            return
        try:
            P.export_xlsx(path, self.db.conn, self.protocols, self.kind.currentData(), p, self.site_key(),
                          self.site.currentText() if self.site_key() else "")
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, "Izvoz u Excel", xlsx_out.failure(e))
            return
        QMessageBox.information(self, "Izvoz u Excel", f"Sačuvano: {path}")

    def edit_settings(self) -> None:
        if self.user is not None and getattr(self.user, "role", None) != "admin":
            return
        if SettingsDialog(self.db, self.user, self).exec():
            self.reload()

    # ------------------------------------------------------------ live refresh
    def _attach_live(self) -> None:
        from . import live as live_ui
        r = live_ui._shared.get("refresh")
        if r is not None and r.db is self.db:
            r.changed.connect(self._on_live)

    def _on_live(self, areas) -> None:
        from .. import live
        if self.isVisible() and areas & {live.CASES, live.IHC}:
            self._pending.start()

