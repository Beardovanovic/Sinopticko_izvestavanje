"""„Prijavi grešku…” in the windows (the rules and the tables are in sinoptik/bugreport.py).

- install(win, db, user) (main.py, once, for the window the program opens): a „Pomoć ▾” button at the right end of
  the window's toolbar, and the same button on every other BRPIS main window shown later (lab board, imaging,
  nuclear medicine …). Its menu: „Prijavi grešku…” (Ctrl+Shift+G), „Moje prijave grešaka…” and, for the
  Administrator, „Prijave grešaka…”; the Administrator's button shows the count of new reports: „Pomoć (3)”.
  Other features add their own entries with HelpButton.add_action() (the department message board will).
- Ctrl+Shift+G works in every BRPIS window and dialog (an event filter of the application). The picture is taken
  of the active BRPIS window before the report dialog opens, so it shows what the user saw.
- BugReportDialog: what happened (required), what the user was doing, the picture with „Priloži sliku ekrana”
  (ticked; the user may untick it) and what the program adds by itself.
- MyReportsDialog: the user's own reports, their status and the Administrator's note.
- BugAdminDialog „Prijave grešaka”: filter by status, the report with its picture, status and note, and the export
  for the developer (by default without pictures, after a warning that they can show patient data; the text files
  leave without PH numbers, patient IDs and file names that carry them – BR2, bugreport.scrub).
No colours here: the windows use the theme of the program.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QEvent, QIODevice, QObject, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QHBoxLayout, QHeaderView, QLabel, QMainWindow, QMenu, QMessageBox,
                               QPlainTextEdit, QPushButton, QRadioButton, QScrollArea, QSplitter, QStatusBar,
                               QTableWidget, QTableWidgetItem, QToolBar, QToolButton, QVBoxLayout, QWidget)

from .. import bugreport as B
from .. import live, storage
from . import appfilter
from . import lockguard
from . import theme

SHOT_MAX_SIDE = 1600          # px: the picture is scaled down to this before it is stored
SHOT_QUALITY = 80             # JPEG quality
PREVIEW_W, PREVIEW_H = 420, 260
PRIVACY_HINT = ("Ne upisujte ime i prezime pacijenta ni broj istorije bolesti. Prijava ostaje u bazi odeljenja; "
                "ništa se ne šalje elektronskom poštom ni na internet.")

_state: dict = {}             # the program's one filter, and the database and user of the window it was installed for


# ---------------------------------------------------------------- the picture
def grab(widget=None) -> QPixmap | None:
    """A picture of a BRPIS window as it is now (the active one when none is given); None when there is none."""
    w = widget if widget is not None else QApplication.activeWindow()
    if w is None:
        return None
    try:
        pm = w.window().grab()
    except RuntimeError:          # the window is just being destroyed
        return None
    return None if pm.isNull() else pm


def jpeg_bytes(pm: QPixmap | None, max_side: int = SHOT_MAX_SIDE, quality: int = SHOT_QUALITY) -> bytes | None:
    """The picture as JPEG, scaled so that its longer side is at most max_side."""
    if pm is None or pm.isNull():
        return None
    if max(pm.width(), pm.height()) > max_side:
        pm = pm.scaled(max_side, max_side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    ok = pm.save(buf, "JPG", quality)
    buf.close()
    return bytes(data.data()) if ok and data.size() else None


def _pixmap(data: bytes | None) -> QPixmap | None:
    if not data:
        return None
    pm = QPixmap()
    return pm if pm.loadFromData(data) else None


def window_name(w) -> str:
    """„LabWindow” – the kind of the open window, for the developer. BR2 (code review of v0.152.1): never its title,
    which in the reporting window is the PH number of the open case."""
    if w is None:
        return ""
    try:
        return B.window_kind(type(w.window()).__name__)
    except RuntimeError:
        return ""


# ---------------------------------------------------------------- the report dialog
class BugReportDialog(QDialog):
    """One report. It writes the report itself on „Pošalji prijavu” and stays open when the description is
    missing, so nothing typed is lost."""

    def __init__(self, conn, user=None, window: str = "", picture: QPixmap | None = None, parent=None):
        super().__init__(parent)
        self.conn, self.user, self.window_text = conn, user, window
        self.picture = picture
        self.saved_id: int | None = None
        self.setWindowTitle("Prijavi grešku")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<b>Šta se dogodilo?</b> (obavezno)"))
        self.what = QPlainTextEdit()
        self.what.setPlaceholderText("Npr. posle klika na „Finalizuj” pojavila se poruka o grešci i izveštaj nije "
                                     "potpisan.")
        self.what.setTabChangesFocus(True)
        lay.addWidget(self.what, 2)
        lay.addWidget(QLabel("Šta ste radili pre toga? (nije obavezno)"))
        self.doing = QPlainTextEdit()
        self.doing.setPlaceholderText("Npr. otvorio/la sam slučaj iz liste, dodao/la imunohistohemiju, sačuvao/la …")
        self.doing.setTabChangesFocus(True)
        lay.addWidget(self.doing, 1)
        self.shot_box = QCheckBox("Priloži sliku ekrana")
        self.shot_box.setToolTip("Slika prozora BRPIS u trenutku kada ste otvorili prijavu. Može da prikazuje "
                                 "podatke o pacijentu; ostaje u bazi odeljenja.")
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        if picture is not None and not picture.isNull():
            self.shot_box.setChecked(True)
            self.preview.setPixmap(picture.scaled(PREVIEW_W, PREVIEW_H, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.shot_box.toggled.connect(self.preview.setEnabled)
        else:
            self.shot_box.setChecked(False)
            self.shot_box.setEnabled(False)
            self.preview.setText("Slika ekrana nije dostupna.")
        lay.addWidget(self.shot_box)
        lay.addWidget(self.preview)
        ctx = B.context(user, window)
        auto = (f"Uz prijavu se čuva i: verzija {ctx['version']}, "
                f"{ctx['user_name'] or 'korisnik'}{' (' + ctx['level'] + ')' if ctx['level'] else ''}, "
                f"radno mesto: {ctx['workplace'] or 'bez uloge'}, računar {ctx['host']}, datum i vreme, "
                f"prozor „{window or '—'}” i poslednji redovi dnevnika programa.")
        info = QLabel(auto)
        info.setWordWrap(True)
        theme.set_tone(info, "muted")
        lay.addWidget(info)
        hint = QLabel(PRIVACY_HINT)
        hint.setWordWrap(True)
        theme.set_tone(hint, "info")
        lay.addWidget(hint)
        buttons = QDialogButtonBox()
        self.send_btn = buttons.addButton("Pošalji prijavu", QDialogButtonBox.AcceptRole)
        buttons.addButton("Otkaži", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.send)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.resize(620, 680)
        self.what.setFocus()

    def shot_bytes(self) -> bytes | None:
        return jpeg_bytes(self.picture) if self.shot_box.isChecked() else None

    def send(self) -> None:
        try:
            self.saved_id = B.add(self.conn, what=self.what.toPlainText(), doing=self.doing.toPlainText(),
                                  user=self.user, window=self.window_text, shot=self.shot_bytes())
        except ValueError as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
            self.what.setFocus()
            return
        except storage.Errors as e:
            QMessageBox.critical(self, self.windowTitle(), f"Prijava nije sačuvana: {e}")
            return
        QMessageBox.information(self, self.windowTitle(),
                                f"Prijava br. {self.saved_id} je sačuvana. Administrator je vidi u „Prijave grešaka”; "
                                f"stanje pratite u Pomoć → „{B.MINE_TEXT}”")
        self.accept()


def report(parent=None, conn=None, user=None, widget=None) -> int | None:
    """Takes the picture of the active window, opens the report dialog; the id of the saved report or None."""
    if _state.get("open") or lockguard.blocked(parent):   # HB1: never under the name of whoever left a locked PC
        return None
    st = _state
    conn = conn if conn is not None else (st["db"].conn if st.get("db") is not None else None)
    if conn is None:
        return None
    if user is None and st.get("user_fn") is not None:
        user = st["user_fn"]()
    target = widget if widget is not None else (QApplication.activeWindow() or parent)
    picture = grab(target)
    dlg = BugReportDialog(conn, user, window_name(target), picture, parent or target)
    _state["open"] = True
    try:
        dlg.exec()
    finally:
        _state["open"] = False
    return dlg.saved_id


# ---------------------------------------------------------------- the user's own reports
def _item(text) -> QTableWidgetItem:
    it = QTableWidgetItem(str(text or ""))
    it.setToolTip(str(text or ""))
    return it


_TONES = {B.NEW: "info", B.IN_WORK: "warn", B.SOLVED: "ok", B.REJECTED: "muted"}


class MyReportsDialog(QDialog):
    HEADER = ("Br.", "Datum i vreme", "Status", "Šta se dogodilo", "Napomena administratora")

    def __init__(self, conn, user, parent=None):
        super().__init__(parent)
        self.conn, self.user = conn, user
        self.setWindowTitle("Moje prijave grešaka")
        lay = QVBoxLayout(self)
        self.table = QTableWidget(0, len(self.HEADER))
        self.table.setHorizontalHeaderLabels(self.HEADER)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().hide()
        self.empty = QLabel("Još niste prijavili nijednu grešku.")
        lay.addWidget(self.empty)
        lay.addWidget(self.table, 1)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.button(QDialogButtonBox.Close).setText("Zatvori")
        close.rejected.connect(self.reject)
        lay.addWidget(close)
        self.resize(900, 420)
        self.load()

    def load(self) -> None:
        recs = B.mine(self.conn, self.user)
        self.table.setRowCount(len(recs))
        for i, r in enumerate(recs):
            st = _item(B.STATUSES.get(r["status"], r["status"]))
            theme.set_item_tone(st, _TONES.get(r["status"]))
            for j, it in enumerate((_item(r["id"]), _item(B.when_text(r["created_at"])), st,
                                    _item((r["what"] or "").replace("\n", " ")), _item(r.get("admin_note")))):
                self.table.setItem(i, j, it)
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(3, min(self.table.columnWidth(3), 380))
        self.empty.setVisible(not recs)


# ---------------------------------------------------------------- the Administrator
class ExportDialog(QDialog):
    """Before the export: the warning about patient data, what the text files contain and that PH numbers, patient
    IDs and file names carrying them are removed (BR2), „Izvezi bez slika ekrana” (ticked), zip or folder."""

    def __init__(self, count: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Izvoz prijava za programera")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Izabrano prijava: {count}"))
        warn = QLabel("⚠ " + B.SHOTS_WARNING)
        warn.setWordWrap(True)
        theme.set_tone(warn, "alarm")
        lay.addWidget(warn)
        texts = QLabel(B.EXPORT_TEXT_NOTE)             # BR2: what the text files hold, and what was removed
        texts.setWordWrap(True)
        theme.set_tone(texts, "info")
        lay.addWidget(texts)
        self.texts_note = texts
        self.no_shots = QCheckBox("Izvezi bez slika ekrana")
        self.no_shots.setChecked(True)
        lay.addWidget(self.no_shots)
        self.as_zip = QRadioButton("Jedna .zip datoteka")
        self.as_folder = QRadioButton("Folder")
        self.as_zip.setChecked(True)
        lay.addWidget(self.as_zip)
        lay.addWidget(self.as_folder)
        buttons = QDialogButtonBox()
        buttons.addButton("Izvezi…", QDialogButtonBox.AcceptRole)
        buttons.addButton("Otkaži", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    @property
    def with_shots(self) -> bool:
        return not self.no_shots.isChecked()


class BugAdminDialog(QDialog):
    """„Prijave grešaka”: every report, filter by status, the chosen report with its picture, status and note."""
    HEADER = ("Br.", "Datum i vreme", "Status", "Korisnik", "Računar", "Verzija", "Prozor", "Šta se dogodilo")
    FILTERS = (("", "Sve"),) + tuple(B.STATUSES.items())

    def __init__(self, db, user=None, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.recs: list[dict] = []
        self.setWindowTitle("Prijave grešaka")
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Status:"))
        self.filter = QComboBox()
        for key, label in self.FILTERS:
            self.filter.addItem(label, key)
        self.filter.setCurrentIndex(0)
        self.filter.currentIndexChanged.connect(self.load)
        row.addWidget(self.filter)
        self.count = QLabel()
        row.addWidget(self.count)
        row.addStretch(1)
        self.export_btn = QPushButton("Izvezi izabrane…")
        self.export_btn.setToolTip("Tekst izabranih prijava (i po želji slike ekrana) u .zip ili folder, za programera")
        self.export_btn.clicked.connect(self.export)
        row.addWidget(self.export_btn)
        lay.addLayout(row)
        split = QSplitter(Qt.Vertical)
        self.table = QTableWidget(0, len(self.HEADER))
        self.table.setHorizontalHeaderLabels(self.HEADER)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().hide()
        self.table.itemSelectionChanged.connect(self.show_current)
        split.addWidget(self.table)
        detail = QWidget()
        dl = QHBoxLayout(detail)
        dl.setContentsMargins(0, 0, 0, 0)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        dl.addWidget(self.text, 3)
        right = QVBoxLayout()
        self.picture = QLabel("Izaberite prijavu.")
        self.picture.setAlignment(Qt.AlignCenter)
        self.picture.setMinimumSize(PREVIEW_W, PREVIEW_H)
        self.big_btn = QPushButton("Slika ekrana u punoj veličini…")
        self.big_btn.clicked.connect(self.show_big)
        right.addWidget(self.picture, 1)
        right.addWidget(self.big_btn)
        srow = QHBoxLayout()
        srow.addWidget(QLabel("Status:"))
        self.status = QComboBox()
        for key, label in B.STATUSES.items():
            self.status.addItem(label, key)
        srow.addWidget(self.status, 1)
        right.addLayout(srow)
        right.addWidget(QLabel("Napomena administratora (vidi je i ko je prijavio):"))
        self.note = QPlainTextEdit()
        self.note.setMaximumHeight(90)
        right.addWidget(self.note)
        self.save_btn = QPushButton("Sačuvaj status i napomenu")
        self.save_btn.clicked.connect(self.save_status)
        right.addWidget(self.save_btn)
        dl.addLayout(right, 2)
        split.addWidget(detail)
        split.setSizes([300, 360])
        lay.addWidget(split, 1)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.button(QDialogButtonBox.Close).setText("Zatvori")
        close.rejected.connect(self.reject)
        lay.addWidget(close)
        self.resize(1150, 760)
        try:                                    # a colleague's new report appears while the window is open
            from . import live as live_ui
            live_ui.shared(db).changed.connect(self._changed)
        except storage.Errors:
            pass
        self.load()

    def _changed(self, areas) -> None:
        if live.BUGS in areas and self.isVisible():
            self.load()

    def selected_ids(self) -> list[int]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self.recs[r]["id"] for r in rows if r < len(self.recs)]

    def current(self) -> dict | None:
        ids = self.selected_ids()
        if len(ids) != 1:
            return None
        return next((r for r in self.recs if r["id"] == ids[0]), None)

    def load(self) -> None:
        keep = set(self.selected_ids())
        typed = self._typed()                    # BR1: what the Administrator is typing survives a reload
        self.recs = B.reports(self.db.conn, self.filter.currentData() or None)
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setRowCount(len(self.recs))
        for i, r in enumerate(self.recs):
            st = _item(B.STATUSES.get(r["status"], r["status"]))
            theme.set_item_tone(st, _TONES.get(r["status"]))
            who = r.get("user_name") or r.get("username") or ""
            if r.get("level"):
                who += f" ({r['level']})"
            for j, it in enumerate((_item(r["id"]), _item(B.when_text(r["created_at"])), st, _item(who),
                                    _item(r.get("host")), _item(r.get("version")), _item(r.get("window")),
                                    _item((r["what"] or "").replace("\n", " ")))):
                self.table.setItem(i, j, it)
            if r["id"] in keep:
                self.table.selectRow(i)
        self.table.blockSignals(False)
        self.table.resizeColumnsToContents()
        n_new = sum(1 for r in self.recs if r["status"] == B.NEW)
        self.count.setText(f"Prijava: {len(self.recs)}" + (f", novih: {n_new}" if n_new else ""))
        self.show_current()
        rec = self.current()
        if typed is not None and rec is not None and rec["id"] == typed[0]:
            self.status.setCurrentIndex(max(0, self.status.findData(typed[1])))
            self.note.setPlainText(typed[2])
            cur = self.note.textCursor()
            cur.setPosition(min(typed[3], len(typed[2])))
            self.note.setTextCursor(cur)

    def _typed(self):
        """(id, status, note, cursor) of the chosen report when its status or note was changed and not saved."""
        rec = self.current()
        if rec is None:
            return None
        note, st = self.note.toPlainText(), self.status.currentData()
        if note == (rec.get("admin_note") or "") and st == rec["status"]:
            return None
        return rec["id"], st, note, self.note.textCursor().position()

    def show_current(self) -> None:
        rec = self.current()
        on = rec is not None
        for w in (self.status, self.note, self.save_btn):
            w.setEnabled(on)
        self.export_btn.setEnabled(bool(self.selected_ids()))
        self._shot = None
        if not on:
            n = len(self.selected_ids())
            self.text.setPlainText(f"Izabrano prijava: {n}." if n else "")
            self.picture.setPixmap(QPixmap())
            self.picture.setText("Izaberite jednu prijavu." if n else "Izaberite prijavu.")
            self.big_btn.setEnabled(False)
            return
        self.text.setPlainText(B.describe(rec))
        self.status.setCurrentIndex(max(0, self.status.findData(rec["status"])))
        self.note.setPlainText(rec.get("admin_note") or "")
        pm = _pixmap(B.shot(self.db.conn, rec["id"])) if rec.get("has_shot") else None
        self._shot = pm
        self.big_btn.setEnabled(pm is not None)
        if pm is None:
            self.picture.setPixmap(QPixmap())
            self.picture.setText("Bez slike ekrana.")
        else:
            self.picture.setPixmap(pm.scaled(PREVIEW_W, PREVIEW_H, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def show_big(self) -> None:
        if getattr(self, "_shot", None) is None:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Slika ekrana")
        lay = QVBoxLayout(dlg)
        area = QScrollArea()
        lbl = QLabel()
        lbl.setPixmap(self._shot)
        area.setWidget(lbl)
        lay.addWidget(area)
        dlg.resize(min(self._shot.width() + 40, 1400), min(self._shot.height() + 40, 900))
        dlg.exec()

    def save_status(self) -> None:
        rec = self.current()
        if rec is None:
            return
        try:
            B.set_status(self.db.conn, rec["id"], self.status.currentData(), self.note.toPlainText(), self.user)
        except (ValueError, storage.Errors) as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
            return
        self.load()
        _refresh_badges()

    def export(self, *, target: Path | None = None, with_shots: bool | None = None) -> Path | None:
        ids = self.selected_ids()
        if not ids:
            QMessageBox.information(self, self.windowTitle(), "Izaberite prijave za izvoz.")
            return None
        if target is None or with_shots is None:
            dlg = ExportDialog(len(ids), self)
            if not dlg.exec():
                return None
            with_shots = dlg.with_shots
            name = f"BRPIS-prijave-gresaka-{date.today():%Y-%m-%d}"
            if dlg.as_zip.isChecked():
                path, _ = QFileDialog.getSaveFileName(self, "Izvoz prijava", str(Path.home() / f"{name}.zip"),
                                                      "Zip (*.zip)")
                if not path:
                    return None
                target = Path(path) if path.lower().endswith(".zip") else Path(path + ".zip")
            else:
                folder = QFileDialog.getExistingDirectory(self, "Folder za izvoz prijava", str(Path.home()))
                if not folder:
                    return None
                target = Path(folder) / name
        try:
            out = B.export(self.db.conn, ids, target, with_shots=with_shots, user=self.user)
        except (ValueError, OSError, storage.Errors) as e:
            QMessageBox.warning(self, self.windowTitle(), f"Izvoz nije uspeo: {e}")
            return None
        QMessageBox.information(self, self.windowTitle(),
                                f"Izvezeno prijava: {len(ids)}" + (" (sa slikama ekrana)" if with_shots else
                                                                   " (bez slika ekrana)") + f"\n{out}")
        return out


# ---------------------------------------------------------------- „Pomoć ▾” and the shortcut
class HelpButton(QToolButton):
    """„Pomoć ▾” at the right end of a window's toolbar. add_action() lets other features add their entries."""

    def __init__(self, win, db, user_fn, parent=None):
        super().__init__(parent)
        self.win, self.db, self.user_fn = win, db, user_fn
        self.setObjectName("helpButton")
        self.setPopupMode(QToolButton.InstantPopup)
        self.menu_ = QMenu(self)
        self.setMenu(self.menu_)
        self.a_report = self.menu_.addAction(f"{B.MENU_TEXT}\t{B.SHORTCUT}", self.show_report)
        self.a_report.setToolTip("Opišite grešku; uz prijavu se čuva slika ovog prozora")
        self.a_mine = self.menu_.addAction(B.MINE_TEXT, self.show_mine)
        self.a_admin = self.menu_.addAction(B.ADMIN_TEXT, self.show_admin)
        self.menu_.aboutToShow.connect(self.refresh)
        self.n_new = 0
        self.setToolTip("Prijava greške u programu (Ctrl+Shift+G)")
        # the Administrator's toolbar is often wider than the screen (»): the count also sits in the status bar
        self.status_badge = None
        bar = win.findChild(QStatusBar)
        if bar is not None:
            self.status_badge = QPushButton(bar)
            self.status_badge.setFlat(True)
            self.status_badge.setToolTip("Nove prijave grešaka – otvara „Prijave grešaka”")
            self.status_badge.clicked.connect(self.show_admin)
            bar.addPermanentWidget(self.status_badge)
            self.status_badge.hide()
        self.refresh()

    def locked(self) -> bool:
        """HB1 (code review of v0.152.1): „Pomoć ▾” and every entry in it obey the lock – of its own window (the
        reporting window's `_locked`, the laboratory board's `locked`) and of any window of the program."""
        return lockguard.blocked(self.win)

    def add_action(self, text: str, slot, before_reports: bool = False):
        """An entry of another feature (e.g. the department message board); returns the QAction. It does nothing
        while the window is locked (HB1)."""
        slot = lockguard.guarded(slot, self.win)
        if before_reports:
            a = QMenu.addAction(self.menu_, text, slot)
            self.menu_.insertAction(self.a_report, a)
            return a
        return self.menu_.addAction(text, slot)

    def admin(self) -> bool:
        return not self.locked() and B.is_admin(self.user_fn())

    def refresh(self) -> None:
        admin = self.admin()
        self.a_admin.setVisible(admin)
        self.a_mine.setVisible(self.user_fn() is not None)
        locked = self.locked()
        for a in self.menu_.actions():               # HB1: the menu waits for a sign-in, as the board does
            a.setEnabled(not locked)
        n = 0
        if admin:
            try:
                n = B.new_count(self.db.conn)
            except storage.Errors:
                n = self.n_new
        self.n_new = n
        self.setText(f"{B.HELP_BUTTON} ({n}) ▾" if n else f"{B.HELP_BUTTON} ▾")
        self.a_admin.setText(f"{B.ADMIN_TEXT[:-1]} ({n})…" if n else B.ADMIN_TEXT)
        theme.set_tone(self, "alarm" if n else None)
        if self.status_badge is not None:
            self.status_badge.setText(f"Nove prijave grešaka: {n}")
            theme.set_tone(self.status_badge, "alarm" if n else None)
            self.status_badge.setVisible(bool(n))

    def show_report(self) -> None:
        if self.locked():
            return
        report(self.win, self.db.conn, self.user_fn())

    def show_mine(self) -> None:
        if self.locked() or self.user_fn() is None:
            return
        MyReportsDialog(self.db.conn, self.user_fn(), self.win).exec()

    def show_admin(self) -> None:
        if not self.admin():
            return
        BugAdminDialog(self.db, self.user_fn(), self.win).exec()
        self.refresh()


def _toolbar(win) -> QToolBar | None:
    tb = getattr(win, "toolbar", None)
    if isinstance(tb, QToolBar):
        return tb
    bars = win.findChildren(QToolBar)
    return bars[0] if bars else None


def attach(win, db, user_fn) -> HelpButton | None:
    """Puts „Pomoć ▾” on the window's toolbar (once); the button, or None for a window without a toolbar."""
    old = getattr(win, "help_button", None)
    if isinstance(old, HelpButton):
        return old
    tb = _toolbar(win)
    if tb is None:
        return None
    btn = HelpButton(win, db, user_fn, tb)
    tb.addSeparator()
    btn.action = tb.addWidget(btn)
    win.help_button = btn
    return btn


def _alive(w) -> bool:
    try:
        w.objectName()
        return True
    except RuntimeError:
        return False


def _buttons() -> list[HelpButton]:
    app = QApplication.instance()
    if app is None:
        return []
    out = []
    for w in app.topLevelWidgets():
        b = getattr(w, "help_button", None)
        if isinstance(b, HelpButton) and _alive(b):
            out.append(b)
    return out


def _refresh_badges() -> None:
    for b in _buttons():
        b.refresh()


def _shortcut(event) -> bool:
    mods = event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier | Qt.AltModifier | Qt.MetaModifier)
    return event.key() == Qt.Key_G and mods == (Qt.ControlModifier | Qt.ShiftModifier)


class _Filter(QObject):
    """Ctrl+Shift+G in every window and dialog, and „Pomoć ▾” on every BRPIS main window when it is shown."""

    def eventFilter(self, obj, event):   # noqa: N802 - Qt's name
        et = event.type()
        if et == QEvent.KeyPress and _shortcut(event) and not event.isAutoRepeat():
            if _state.get("db") is not None and not _state.get("open"):
                win = QApplication.activeWindow()
                locked = lockguard.blocked(win)      # the lock: `_locked` and the board's `locked` (HB1)
                if win is not None and not locked:
                    report(win)
                    return True
        elif et == QEvent.Show and isinstance(obj, QMainWindow) and obj.isWindow() and _state.get("db") is not None:
            if not isinstance(getattr(obj, "help_button", None), HelpButton):
                db = getattr(obj, "db", None)
                db = _state["db"] if db is None or not hasattr(db, "conn") else db
                attach(obj, db, (lambda w=obj: getattr(w, "user", None) or _state["user_fn"]()))
        return False


def _on_live(areas) -> None:
    if live.BUGS in areas:
        _refresh_badges()


def install(win, db, user=None) -> HelpButton | None:
    """Once, for the window the program opens (main.py): its „Pomoć ▾”, Ctrl+Shift+G for the whole program, the
    button on later BRPIS main windows, and the Administrator's count kept up to date by the live refresh."""
    app = QApplication.instance()
    _state["db"] = db
    _state["user_fn"] = lambda: getattr(win, "user", None) or user
    if _state.get("filter") is None and app is not None:
        f = _state["filter"] = _Filter(app)
        appfilter.install(f, (QEvent.KeyPress, QEvent.Show), app)   # one filter for the program (finding 5)
        try:
            from . import live as live_ui
            r = live_ui.shared(db)
            r.changed.connect(_on_live)
            _state["live"] = r
        except storage.Errors:
            pass
    return attach(win, db, lambda: getattr(win, "user", None) or user)


def uninstall() -> None:
    """Takes the filter away again (tests)."""
    app = QApplication.instance()
    f = _state.pop("filter", None)
    if f is not None and app is not None:
        appfilter.uninstall(f)
    r = _state.pop("live", None)
    if r is not None:
        try:
            r.changed.disconnect(_on_live)
        except (RuntimeError, TypeError):
            pass
    for key in ("db", "user_fn", "open"):
        _state.pop(key, None)
