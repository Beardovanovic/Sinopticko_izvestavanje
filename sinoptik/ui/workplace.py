"""Podešavanja → Radna mesta računara… (v0.52.0, administrator only).

One row per PC the database knows (every running Sinoptik writes its own row) and PCs the Administrator added by
name: the workplace role, whether it runs now, its version, who is signed in, when it was last seen. Below: the
interval of the live refresh for every PC.
"""
from __future__ import annotations

from datetime import datetime, timezone

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QMessageBox,
                               QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import live, storage, workplace

COLUMNS = ("Računar", "Radno mesto", "Radi sada", "Verzija", "Šema", "Prijavljen", "Poslednji put", "Stanje")
SINGLE = (workplace.GROSSING, workplace.STORAGE, workplace.STRONG)   # one PC of each is expected


def local_time(utc_iso: str | None) -> str:
    if not utc_iso:
        return ""
    try:
        t = datetime.fromisoformat(utc_iso).replace(tzinfo=timezone.utc).astimezone()
    except ValueError:
        return utc_iso
    return t.strftime("%H:%M:%S" if t.date() == datetime.now().date() else "%d.%m.%Y. %H:%M")


class WorkplacesDialog(QDialog):
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Radna mesta računara")
        self.resize(1080, 520)
        self.host = storage.hostname()
        lay = QVBoxLayout(self)
        intro = QLabel(
            "Svaki računar ima jedno radno mesto: ono određuje šta se na njemu prikazuje i koji posao radi za "
            "ostale. Korisnik vidi opciju samo ako je dozvoljavaju i njegov nivo naloga i radno mesto računara. "
            "Računar bez uloge radi kao do sada. Administrator vidi sve na svakom računaru. Uloga se čuva u "
            "zajedničkoj bazi po imenu računara, pa ostaje i posle ponovne instalacije; na računaru važi od "
            "sledeće prijave.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.this = QLabel()
        lay.addWidget(self.this)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        self.hint = QLabel()
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        row = QHBoxLayout()
        add = QPushButton("Dodaj računar…")
        add.setToolTip("Unesite ime računara (Windows: Podešavanja → Sistem → O računaru) da mu dodelite radno "
                       "mesto pre prvog pokretanja Sinoptika na njemu")
        add.clicked.connect(self.add_pc)
        self.remove_btn = QPushButton("Ukloni iz spiska")
        self.remove_btn.setToolTip("Računar koji se više ne koristi; ako ponovo pokrene Sinoptik, vratiće se bez uloge")
        self.remove_btn.clicked.connect(self.remove_pc)
        refresh = QPushButton("Osveži")
        refresh.clicked.connect(self.reload)
        row.addWidget(add)
        row.addWidget(self.remove_btn)
        row.addWidget(refresh)
        row.addStretch(1)
        row.addWidget(QLabel("Osvežavanje prikaza na svim računarima na svakih"))
        self.interval = QSpinBox()
        self.interval.setRange(live.MIN_SECONDS, live.MAX_SECONDS)
        self.interval.setSuffix(" s")
        self.interval.setValue(live.interval_seconds(db))
        self.interval.setToolTip("Koliko često svaki otvoren Sinoptik proverava da li je neko nešto promenio "
                                 f"(podrazumevano {live.DEFAULT_SECONDS} s). Jedna provera je jedno kratko čitanje.")
        row.addWidget(self.interval)
        lay.addLayout(row)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        save = QPushButton("Sačuvaj")
        save.setDefault(True)
        save.clicked.connect(self.save)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.reject)
        bottom.addWidget(save)
        bottom.addWidget(close)
        lay.addLayout(bottom)
        self._combos: dict[str, QComboBox] = {}
        self._loaded: dict[str, str | None] = {}
        self._added: list[str] = []
        self.reload()

    # ------------------------------------------------------------------
    def rows(self) -> list[dict]:
        rows = workplace.pcs(self.db.conn)
        known = {r["host"].lower() for r in rows}
        for host in [self.host, *self._added]:          # this PC and the added ones, even before they ran
            if host.lower() not in known:
                rows.append({"host": host, "role": None, "online": host == self.host})
                known.add(host.lower())
        return sorted(rows, key=lambda r: r["host"].lower())

    def reload(self):
        pending = {h: self.role_picked(h) for h in self._combos}
        try:
            rows = self.rows()
        except storage.Errors as e:
            QMessageBox.warning(self, "Radna mesta računara", f"Baza trenutno nije dostupna: {e}")
            return
        self.table.setRowCount(len(rows))
        self._combos.clear()
        for i, r in enumerate(rows):
            host = r["host"]
            self._loaded.setdefault(host, r.get("role"))
            name = QTableWidgetItem(host + ("  (ovaj računar)" if host.lower() == self.host.lower() else ""))
            name.setData(Qt.UserRole, host)
            self.table.setItem(i, 0, name)
            cb = QComboBox()
            cb.addItem(workplace.NO_ROLE_LABEL, None)
            for key, label in workplace.ROLES.items():
                cb.addItem(label, key)
                cb.setItemData(cb.count() - 1, workplace.ROLE_HINTS[key], Qt.ToolTipRole)
            role = pending.get(host, r.get("role"))
            cb.setCurrentIndex(max(0, cb.findData(role)) if role else 0)
            cb.currentIndexChanged.connect(self._check)
            self.table.setCellWidget(i, 1, cb)
            self._combos[host] = cb
            values = ("da" if r.get("online") else "ne", r.get("version") or "", str(r.get("schema_version") or ""),
                      r.get("username") or "", local_time(r.get("last_seen")), r.get("state") or "")
            for j, v in enumerate(values, start=2):
                self.table.setItem(i, j, QTableWidgetItem(v))
        self.this.setText(f"Ovaj računar: <b>{self.host}</b> – {workplace.current_label()}")
        self._check()

    def role_picked(self, host: str) -> str | None:
        cb = self._combos.get(host)
        return cb.currentData() if cb is not None else self._loaded.get(host)

    def _check(self, *_):
        """Hint when two PCs share a role that only one PC should have."""
        seen: dict[str, list[str]] = {}
        for host in self._combos:
            role = self.role_picked(host)
            if role in SINGLE:
                seen.setdefault(role, []).append(host)
        twice = [f"„{workplace.ROLES[r]}”: {', '.join(h)}" for r, h in seen.items() if len(h) > 1]
        self.hint.setText(("Obično samo jedan računar ima ovo radno mesto – " + "; ".join(twice) + ". Indeksiranje "
                           "i obuku radi onaj koji je poslednji bio uključen.") if twice else "")

    def add_pc(self):
        host, ok = QInputDialog.getText(self, "Dodaj računar", "Ime računara (npr. PAT-MAKRO1):")
        host = (host or "").strip()
        if ok and host:
            if host.lower() not in {h.lower() for h in self._combos}:
                self._added.append(host)
            self.reload()

    def remove_pc(self):
        row = self.table.currentRow()
        if row < 0:
            return
        host = self.table.item(row, 0).data(Qt.UserRole)
        if QMessageBox.question(self, "Ukloni iz spiska", f"Ukloniti računar {host} i njegovo radno mesto iz "
                                                          "spiska?") != QMessageBox.Yes:
            return
        try:
            workplace.forget(self.db.conn, host)
        except storage.Errors as e:
            QMessageBox.warning(self, "Radna mesta računara", f"Baza trenutno nije dostupna: {e}")
            return
        self._added = [h for h in self._added if h.lower() != host.lower()]
        self._loaded.pop(host, None)
        self._combos.pop(host, None)
        self.reload()

    def save(self):
        try:
            for host in list(self._combos):
                role = self.role_picked(host)
                if role != self._loaded.get(host) or host in self._added:
                    workplace.set_role(self.db.conn, host, role, self.user)
                    self._loaded[host] = role
            self._added.clear()
            live.set_interval(self.db, self.interval.value(), self.user)
        except storage.Errors as e:
            QMessageBox.warning(self, "Radna mesta računara", f"Baza trenutno nije dostupna, ništa nije sačuvano: {e}")
            return
        self.accept()
