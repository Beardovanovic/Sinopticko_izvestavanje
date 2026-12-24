"""„Izvoz za istraživanje…” (Izvoz ▾): anonymous structured data of signed cases to Excel (research.py).

The Administrator always; a pathologist only when the Administrator named him („Patolozi sa pravom izvoza…” in this
window). Nobody else sees the entry. Filters: a protocol group or one protocol, the signing period, optionally a
result for one IHC marker and one value of one choice item (one protocol only). Free text is left out unless ticked
(after a warning); the key file „šifra – PH broj” is the Administrator's only, off by default, a separate file.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
                               QVBoxLayout)

from .. import research as R
from .. import storage
from .. import xlsx_out
from . import dbguard

ACTION = R.TITLE + "…"
ACTION_TIP = ("Anonimni strukturisani podaci potpisanih slučajeva u Excel (po organu, periodu i markeru), bez "
              "broja protokola i ID pacijenta")
HINT = ("Samo potpisani slučajevi. Jedan list po protokolu, jedan red po slučaju: nasumična šifra studije, godina "
        "potpisivanja, odgovori protokola, pTNM i rezultati imunohistohemije. Bez imena, broja protokola i ID "
        "pacijenta; datumi samo kao godina. Slobodan tekst je isključen dok ga ne uključite.")
DB_AWAY = "Baza trenutno nije dostupna. Pokušajte ponovo za nekoliko sekundi."
ANY = "— bez uslova —"


def _guarded(parent, fn, *args, _export: bool = False, **kw):
    try:
        return True, fn(*args, **kw)
    except R.ResearchError as e:
        QMessageBox.warning(parent, R.TITLE, str(e))
    except storage.Errors:
        QMessageBox.information(parent, R.TITLE, DB_AWAY)
    except OSError as e:
        QMessageBox.warning(parent, R.TITLE, xlsx_out.failure(e))
    except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
        if not _export:
            raise
        QMessageBox.warning(parent, R.TITLE, xlsx_out.failure(e))
    return False, None


class GrantDialog(QDialog):
    """The Administrator: which pathologists may export."""

    @dbguard.opening()
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle(f"{R.TITLE} – pravo izvoza")
        self.resize(520, 440)
        lay = QVBoxLayout(self)
        hint = QLabel("Administrator uvek može da izvozi. Patolozi označeni ovde dobijaju „Izvoz za istraživanje…” u "
                      "meniju Izvoz; ključ (šifra – PH broj) i dalje čuva samo administrator.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.people = QListWidget()
        chosen = {u.casefold() for u in R.granted(db.conn)}
        for u in db.users.all():
            if not u.active or u.role != "pathologist":
                continue
            it = QListWidgetItem(f"{u.display} ({u.username})")
            it.setData(Qt.UserRole, u.username)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if u.username.casefold() in chosen else Qt.Unchecked)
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
        ok, _ = _guarded(self, R.set_granted, self.db.conn, self.user, self.chosen())
        if ok:
            super().accept()


class ResearchDialog(QDialog):
    @dbguard.opening()
    def __init__(self, db, protocols: dict, user, parent=None, start_dir: str | None = None):
        super().__init__(parent)
        self.db, self.protocols, self.user = db, protocols, user
        self.start_dir = start_dir or str(Path.home())
        self.last: R.Export | None = None
        self.setWindowTitle(R.TITLE)
        self.resize(720, 520)
        lay = QVBoxLayout(self)
        hint = QLabel(HINT)
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        form = QFormLayout()
        self.what = QComboBox()
        form.addRow("Protokol / grupa:", self.what)
        dates = QHBoxLayout()
        today = date.today()
        self.d_from = QDateEdit(QDate(today.year, 1, 1))
        self.d_to = QDateEdit(QDate(today.year, today.month, today.day))
        for d in (self.d_from, self.d_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd.MM.yyyy.")
        dates.addWidget(QLabel("od"))
        dates.addWidget(self.d_from)
        dates.addWidget(QLabel("do"))
        dates.addWidget(self.d_to)
        dates.addStretch(1)
        form.addRow("Potpisano:", dates)
        self.marker = QComboBox()
        self.marker.addItem(ANY, None)
        for key, label in R.marker_choices():
            self.marker.addItem(label, key)
        form.addRow("Ima rezultat za marker:", self.marker)
        items = QHBoxLayout()
        self.item = QComboBox()
        self.option = QComboBox()
        items.addWidget(self.item, 1)
        items.addWidget(QLabel("="))
        items.addWidget(self.option, 1)
        form.addRow("Vrednost stavke:", items)
        lay.addLayout(form)
        self.free_text = QCheckBox("Uključi slobodan tekst")
        self.free_text.setToolTip("Tekst izveštaja, komentari, makroskopski opis, napomene – može otkriti pacijenta")
        self.free_text.toggled.connect(self._free_text_toggled)
        lay.addWidget(self.free_text)
        self.save_key = QCheckBox("Sačuvaj ključ (šifra – PH broj)")
        self.save_key.setToolTip("Posebna datoteka, da se studija uz odobrenje etičkog odbora može vratiti do slučajeva")
        self.save_key.setVisible(R.may_save_key(user))
        lay.addWidget(self.save_key)
        self.count_label = QLabel("")
        lay.addWidget(self.count_label)
        lay.addStretch(1)
        buttons = QHBoxLayout()
        self.grant_btn = QPushButton("Patolozi sa pravom izvoza…")
        self.grant_btn.setVisible(R.is_admin(user))
        self.grant_btn.clicked.connect(lambda: GrantDialog(self.db, self.user, self).exec())
        buttons.addWidget(self.grant_btn)
        buttons.addStretch(1)
        self.export_btn = QPushButton("Izvezi u Excel…")
        self.export_btn.setDefault(True)
        self.export_btn.clicked.connect(self.export)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.reject)
        buttons.addWidget(self.export_btn)
        buttons.addWidget(close)
        lay.addLayout(buttons)
        self._fill_what()
        self.what.currentIndexChanged.connect(self._what_changed)
        self.item.currentIndexChanged.connect(self._item_changed)
        for w in (self.marker, self.option):
            w.currentIndexChanged.connect(self.recount)
        # SL3: a date is typed digit by digit, and every digit is a new date – count once, after the last key
        self._dates_typed = dbguard.Debounce(self, self.recount)
        for d in (self.d_from, self.d_to):
            d.dateChanged.connect(self._dates_typed)
        self._what_changed()

    # ------------------------------------------------------------ filters
    def _fill_what(self) -> None:
        try:
            signed = R.signed_protocols(self.db.conn)
        except storage.Errors:
            signed = {}
        by_cat: dict[str, list[str]] = {}
        for pid in signed:
            p = self.protocols.get(pid)
            if p is not None:
                by_cat.setdefault(getattr(p, "category", None) or "Ostalo", []).append(pid)
        for cat in R.groups(self.protocols):
            pids = by_cat.get(cat)
            if not pids:
                continue
            self.what.addItem(f"{cat} (cela grupa)", f"group:{cat}")
            for pid in sorted(pids, key=lambda x: self.protocols[x].title.casefold()):
                self.what.addItem(f"    {self.protocols[pid].title}  ({signed[pid]})", f"protocol:{pid}")

    def _choice(self) -> tuple[str, str] | None:
        d = self.what.currentData()
        if not d:
            return None
        kind, _, value = str(d).partition(":")
        return kind, value

    def _protocol(self):
        d = self._choice()
        return self.protocols.get(d[1]) if d and d[0] == "protocol" else None

    def _what_changed(self) -> None:
        p = self._protocol()
        self.item.blockSignals(True)
        self.item.clear()
        self.item.addItem(ANY, None)
        if p is not None:
            for it in R.choice_items(p):
                self.item.addItem(it.label[:90], it.id)
        self.item.setEnabled(p is not None)
        self.item.setToolTip("" if p is not None else "Samo kada je izabran jedan protokol")
        self.item.blockSignals(False)
        self._item_changed()

    def _item_changed(self) -> None:
        p = self._protocol()
        self.option.blockSignals(True)
        self.option.clear()
        iid = self.item.currentData()
        if p is not None and iid:
            for o in p.item(iid).options:
                self.option.addItem(o.label[:90], o.id)
        self.option.setEnabled(self.option.count() > 0)
        self.option.blockSignals(False)
        self.recount()

    def _free_text_toggled(self, on: bool) -> None:
        if on and QMessageBox.question(self, R.TITLE, R.FREE_TEXT_WARNING,
                                       QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            self.free_text.blockSignals(True)
            self.free_text.setChecked(False)
            self.free_text.blockSignals(False)

    def filters(self) -> R.Filters | None:
        d = self._choice()
        if not d:
            return None
        start, end = self.d_from.date().toPython(), self.d_to.date().toPython()
        f = R.Filters(start=start, end=end, marker=self.marker.currentData(), free_text=self.free_text.isChecked(),
                      save_key=self.save_key.isChecked() and R.may_save_key(self.user))
        if d[0] == "protocol":
            f.protocol = d[1]
            if self.item.currentData() and self.option.currentData():
                f.item, f.option = self.item.currentData(), self.option.currentData()
        else:
            f.group = d[1]
        return f

    def recount(self) -> None:
        if self._dates_typed.pending:              # this count covers the dates typed so far
            self._dates_typed.timer.stop()
        f = self.filters()
        if f is None:
            self.count_label.setText("Nema potpisanih slučajeva.")
            self.export_btn.setEnabled(False)
            return
        try:
            n = R.count(self.db.conn, self.protocols, f)
        except storage.Errors:
            self.count_label.setText(DB_AWAY)
            return
        self.count_label.setText(f"Slučajeva za izvoz: {n}")
        self.export_btn.setEnabled(n > 0)

    # ------------------------------------------------------------ export
    def export(self) -> None:
        self._dates_typed.flush()                  # a date typed just now: its count first
        f = self.filters()
        if f is None:
            return
        default = str(Path(self.start_dir) / f"istrazivanje_{f.start:%Y%m%d}_{f.end:%Y%m%d}.xlsx")
        path, _ = QFileDialog.getSaveFileName(self, R.TITLE, default, "Excel (*.xlsx)")
        if not path:
            return
        key_path = None
        if f.save_key:
            key_default = str(Path(path).with_name(Path(path).stem + "_kljuc.xlsx"))
            key_path, _ = QFileDialog.getSaveFileName(self, "Ključ (šifra – PH broj) – posebna datoteka", key_default,
                                                      "Excel (*.xlsx)")
            if not key_path:
                return
        ok, exp = _guarded(self, R.run, self.db.conn, self.protocols, self.user, f, path, key_path, _export=True)
        if not ok:
            return
        self.last = exp
        self.start_dir = str(Path(path).parent)
        QMessageBox.information(self, R.TITLE, f"Sačuvano: {path}\nRedova: {exp.rows} (listova: {len(exp.sheets)})"
                                + (f"\nKljuč: {key_path}" if key_path else ""))


# ---------------------------------------------------------------- the main window
def install_main(win) -> None:
    """Izvoz ▾ → „Izvoz za istraživanje…”; shown by refresh_menu (the level and the Administrator's grant)."""
    menu = getattr(win, "export_menu", None)
    if menu is None:
        return
    menu.addSeparator()
    a = QAction(ACTION, win)
    a.setToolTip(ACTION_TIP)
    a.triggered.connect(lambda: show(win))
    menu.addAction(a)
    a.setVisible(False)
    win.a_research = a


def refresh_menu(win) -> None:
    a = getattr(win, "a_research", None)
    if a is None:
        return
    try:
        allowed = R.may_export(win.db.conn, win.user)
    except storage.Errors:
        allowed = False
    a.setVisible(win.shows("research_export") and allowed)


def show(win) -> None:
    try:
        allowed = R.may_export(win.db.conn, win.user)
    except storage.Errors:
        QMessageBox.information(win, R.TITLE, DB_AWAY)
        return
    if not allowed:
        QMessageBox.information(win, R.TITLE, "Izvoz za istraživanje radi administrator i patolozi kojima je on "
                                              "dao to pravo.")
        return
    start = None
    settings = getattr(win, "settings", None)
    if settings is not None:
        start = settings.value("export_dir") or None
    dlg = ResearchDialog(win.db, win.protocols, win.user, win, start_dir=start)
    if not dbguard.opened(dlg):                      # OP1: the database was away (told); nothing to read from it
        return
    dlg.exec()
    if settings is not None and dlg.last is not None:
        settings.setValue("export_dir", dlg.start_dir)
    refresh_menu(win)
