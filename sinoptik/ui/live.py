"""Live refresh in the windows (v0.52.0).

One LiveRefresh per program (shared by the reporting window and the technician's board): every
live.interval_seconds() it reads the change counters once and tells the windows which areas changed; about once a
minute it writes this PC's row (workplace.seen). The reporting window redraws only what changed and never touches
what the user is typing: when a colleague saved the open case meanwhile, a notice says who and when, and the user
chooses to load that version or keep working (a later save then refuses to overwrite it, as before).
"""
from __future__ import annotations

import time
from datetime import datetime

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QWidget

from .. import __version__, live, storage, workplace
from .. import db as _db


class LiveRefresh(QObject):
    """changed(set of areas) after every check that found a change."""
    changed = Signal(object)

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.user = None
        self.watch = live.Watch(db)
        self.started = workplace._utc()
        self._seen_at = 0.0
        self.last_ms = 0.0                 # how long the last check took (Provera i dijagnostika, tests)
        self.failures = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.apply_interval()
        self.timer.start()
        try:
            self.watch.check()             # the windows have just read everything
        except storage.Errors:
            pass
        self._write_seen()
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._gone)

    def apply_interval(self) -> int:
        seconds = live.interval_seconds(self.db)
        self.timer.setInterval(seconds * 1000)
        return seconds

    def set_user(self, user) -> None:
        if user is not None:
            self.user = user
            self._write_seen(force=True)

    def _write_seen(self, force: bool = False) -> None:
        if not force and time.monotonic() - self._seen_at < workplace.SEEN_EVERY_SECONDS:
            return
        try:
            workplace.seen(self.db.conn, __version__, _db.SCHEMA_VERSION, self.user, started=self.started)
            self._seen_at = time.monotonic()
        except storage.Errors:
            pass                           # the share is away or busy: the next minute writes it

    def _gone(self) -> None:
        try:
            workplace.gone(self.db.conn)
        except storage.Errors:
            pass

    def tick(self) -> set[str]:
        t0 = time.perf_counter()
        try:
            areas = self.watch.check()
            self.failures = 0
        except storage.Errors:
            self.failures += 1
            try:
                self.db.reconnect()
            except storage.Errors:
                pass
            return set()
        finally:
            self.last_ms = (time.perf_counter() - t0) * 1000
        self._write_seen()
        if live.WORKPLACE in areas:
            workplace.load(self.db.conn)
        if areas:
            self.changed.emit(areas)
        return areas


_shared: dict = {}


def shared(db) -> LiveRefresh:
    """The program's one LiveRefresh for this database."""
    r = _shared.get("refresh")
    if r is None or r.db is not db:
        app = QApplication.instance()
        r = _shared["refresh"] = LiveRefresh(db, app)
    return r


class Notice(QWidget):
    """„Kolega X je sačuvao ovaj slučaj u 10:42.  [Učitaj njegovu verziju] [Nastavi rad]”."""

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.label = QLabel()
        self.label.setObjectName("banner")
        self.label.setProperty("warn", True)
        self.label.setWordWrap(True)
        self.load_btn = QPushButton("Učitaj sačuvanu verziju")
        self.load_btn.setToolTip("Otvara slučaj onakav kakav je sada u bazi; vaše nesačuvane izmene se odbacuju")
        self.keep_btn = QPushButton("Nastavi rad")
        self.keep_btn.setToolTip("Vaše izmene ostaju na ekranu. Pri čuvanju program neće upisati preko tuđih "
                                 "izmena – moći ćete da kopirate svoj tekst i otvorite aktuelnu verziju.")
        self.keep_btn.clicked.connect(self.hide)
        lay.addWidget(self.label, 1)
        lay.addWidget(self.load_btn)
        lay.addWidget(self.keep_btn)
        self.hide()

    def show_change(self, who: str, at: str) -> None:
        self.label.setText(f"⚠ {who} je u međuvremenu sačuvao ovaj slučaj ({at}). Vaše izmene još nisu sačuvane.")
        self.show()


# ---------------------------------------------------------------- the reporting window
def _who(win, username: str | None) -> str:
    if not username:
        return "Drugi korisnik"
    try:
        u = win.db.users.get(username)
    except storage.Errors:
        u = None
    return u.display if u else username


def _hm(iso: str | None) -> str:
    if not iso:
        return "?"
    try:
        return datetime.fromisoformat(iso).strftime("%d.%m. %H:%M")
    except ValueError:
        return iso[11:16]


def attach(win) -> LiveRefresh:
    """Connects the reporting window to the program's live refresh."""
    r = shared(win.db)
    r.set_user(win.user)
    win.live_notice.load_btn.clicked.connect(lambda: reload_case(win))
    r.changed.connect(lambda areas: on_changed(win, areas))
    return r


def on_changed(win, areas: set[str]) -> None:
    if getattr(win, "_locked", False) or not win.isVisible():
        return
    try:
        if areas & {live.CASES, live.LOCKS}:
            _open_case(win, areas)
            win.refresh_case_list()
            if live.CASES in areas and win.f_pid.text().strip():
                win.refresh_patient_cases()
        if areas & {live.LAB, live.IHC} and getattr(win, "lab_panel", None) is not None:
            win.lab_panel.reload()                 # reads again only when the register changed
            win.refresh_ihc()
        if live.PHOTOS in areas:
            win.photo_panel.reload()
        if live.SLIDES in areas:
            win.slide_panel.reload()
        if live.WORKPLACE in areas:
            win.statusBar().showMessage(
                f"Administrator je promenio radno mesto ovog računara ({workplace.current_label()}). "
                "Važi od sledeće prijave.", 15_000)
    except storage.Errors as e:
        win.statusBar().showMessage(f"Baza trenutno nije dostupna: {e}", 15_000)


def _open_case(win, areas: set[str]) -> None:
    """The open case: a colleague saved it, signed it, added an addendum, took or released its lock."""
    if win.case_id is None:
        return
    st = live.case_stamp(win.db.conn, win.case_id)
    if st is None:
        win.statusBar().showMessage("Otvoreni slučaj je u međuvremenu obrisan na drugom računaru.", 30_000)
        return
    if live.LOCKS in areas:
        win._heartbeat(refresh_list=False)     # taken over / colleague finished: as the minute heartbeat does
        if win.case_id is None:
            return
    mine = (st["rev"], st["n_addenda"])
    known = (win.case_row.get("rev"), win.case_row.get("addenda_count"))
    if mine == known or mine == getattr(win, "_live_noticed", None):
        return
    if not win.dirty:                          # nothing typed: show the saved version at once
        win.open_case(win.case_id)
        win.statusBar().showMessage(f"Slučaj je osvežen: sačuvao ga je {_who(win, st['updated_by'])} "
                                    f"({_hm(st['updated_at'])}).", 15_000)
        return
    win._live_noticed = mine                   # typing: ask once per new version, never overwrite
    win.live_notice.show_change(_who(win, st["updated_by"]), _hm(st["updated_at"]))


def reload_case(win) -> None:
    win.live_notice.hide()
    if win.case_id is not None:
        win.dirty = False
        win.open_case(win.case_id)


def case_opened(win) -> None:
    """open_case / new case: no notice of an older version stays on screen."""
    win._live_noticed = None
    notice = getattr(win, "live_notice", None)
    if notice is not None:
        notice.hide()
