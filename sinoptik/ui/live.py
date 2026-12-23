"""Live refresh in the windows (v0.52.0).

One LiveRefresh per program (shared by the reporting window and the technician's board): every
live.interval_seconds() – v0.59.1: every live.fast_seconds() on the Makroskopija and Makroskop PCs, falling back to
the general interval for a while when the share is slow – it reads the change counters once and tells the windows
which areas changed; about once a minute it writes this PC's row (workplace.seen) and its check times. The reporting window redraws only what changed and never touches
what the user is typing: when a colleague saved the open case meanwhile, a notice says who and when, and the user
chooses to load that version or keep working (a later save then refuses to overwrite it, as before).
"""
from __future__ import annotations

import time
import weakref
from collections import deque
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QComboBox, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPlainTextEdit, QPushButton, QTextEdit, QWidget)

from .. import __version__, live, storage, workplace
from .. import db as _db


class LiveRefresh(QObject):
    """changed(set of areas) after every check that found a change; paced() at the general interval (work that
    must not run every 2 s on the fast pair, e.g. the update check)."""
    changed = Signal(object)
    paced = Signal()
    instances: "weakref.WeakSet[LiveRefresh]" = weakref.WeakSet()    # every one made (tests stop them all)

    def __init__(self, db, parent=None):
        super().__init__(parent)
        LiveRefresh.instances.add(self)
        self.db = db
        self.user = None
        self.watch = live.Watch(db)
        self.started = workplace._utc()
        self._seen_at = 0.0
        self._paced_at = time.monotonic()
        self.last_ms = 0.0                 # how long the last check took (Provera i dijagnostika, tests)
        self.failures = 0
        self.samples: deque = deque()      # (monotonic, ms) of the last STATS_SECONDS
        self.backoff_until = 0.0           # v0.59.1: the share was slow – the general interval until then
        self.backoffs = 0
        self.general_s = live.DEFAULT_SECONDS
        self.fast_s = live.FAST_DEFAULT
        self._poke_pending = False
        self.stopped = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.apply_interval()
        self.timer.start()
        try:
            self.watch.check()             # the windows have just read everything
            self._take_settings()
            self.apply_interval(read=False)
        except storage.Errors:
            pass
        self._write_seen()
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._gone)
            if hasattr(app, "applicationStateChanged"):
                app.applicationStateChanged.connect(self._app_state)

    # ------------------------------------------------------------ the interval
    @property
    def fast(self) -> bool:
        """This PC checks at the fast interval: Makroskopija or Makroskop, and the share is not slow now."""
        return live.is_fast_role() and time.monotonic() >= self.backoff_until

    def seconds(self) -> int:
        return self.fast_s if self.fast else self.general_s

    def _take_settings(self) -> None:
        st = self.watch.settings
        self.general_s, self.fast_s = live.general_from(st), live.fast_from(st)

    def apply_interval(self, read: bool = True) -> int:
        """The interval this PC uses now. read=True reads the Administrator's settings again (after his dialog);
        the ticks themselves bring them with the counters."""
        if read:
            self.general_s, self.fast_s = live.interval_seconds(self.db), live.fast_seconds(self.db)
        seconds = self.seconds()
        if self.timer.interval() != seconds * 1000:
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
            if self.samples:
                live.write_stats(self.db, self.stats())
        except storage.Errors:
            pass                           # the share is away or busy: the next minute writes it

    def _gone(self) -> None:
        try:
            workplace.gone(self.db.conn)
        except storage.Errors:
            pass

    # ------------------------------------------------------------ measuring (v0.59.1)
    def _sample(self, ms: float) -> None:
        now = time.monotonic()
        self.samples.append((now, ms))
        while self.samples and now - self.samples[0][0] > STATS_SECONDS:
            self.samples.popleft()

    def stats(self) -> dict:
        """Average and worst check of the last minutes on this PC, the interval in use and how often it was slow."""
        ms = [m for _, m in self.samples]
        return {"n": len(ms), "avg_ms": round(sum(ms) / len(ms), 2) if ms else 0.0,
                "worst_ms": round(max(ms), 2) if ms else 0.0, "interval_s": self.seconds(),
                "fast": live.is_fast_role(), "backoffs": self.backoffs, "minutes": STATS_SECONDS // 60,
                "at": workplace._utc()}

    def _slow(self, why: str) -> None:
        """The share did not keep up: the general interval for BACKOFF_SECONDS, quietly; noted for the check."""
        if not live.is_fast_role():
            return
        if time.monotonic() >= self.backoff_until:
            self.backoffs += 1
            log(f"sporo deljeno skladište ({why}): {self.general_s} s umesto {self.fast_s} s "
                f"narednih {BACKOFF_SECONDS} s")
        self.backoff_until = time.monotonic() + BACKOFF_SECONDS

    # ------------------------------------------------------------ the check
    def tick(self) -> set[str]:
        self._poke_pending = False
        t0 = time.perf_counter()
        try:
            areas = self.watch.check()
            self.failures = 0
        except storage.Errors as e:
            self.failures += 1
            self.last_ms = (time.perf_counter() - t0) * 1000
            self._sample(self.last_ms)
            self._slow(f"provera nije uspela: {e}")
            if not _busy(e):                       # a colleague's write is no reason to reopen the file
                try:
                    self.db.reconnect()
                except (storage.StorageError, *storage.Errors):
                    pass
            self.apply_interval(read=False)
            return set()
        self.last_ms = (time.perf_counter() - t0) * 1000
        self._sample(self.last_ms)
        self._take_settings()
        if live.is_fast_role() and self.last_ms > max(SLOW_FRACTION * self.fast_s * 1000, SLOW_MIN_MS):
            self._slow(f"provera je trajala {self.last_ms:.0f} ms")
        self.apply_interval(read=False)
        self._write_seen()
        if live.WORKPLACE in areas:
            workplace.load(self.db.conn)
            self.apply_interval(read=False)        # a new role may join or leave the fast pair
        if areas:
            self.changed.emit(areas)
        now = time.monotonic()
        if now - self._paced_at >= self.general_s - 0.5:
            self._paced_at = now
            self.paced.emit()
        return areas

    def poke(self, delay_ms: int = 50) -> None:
        """Check soon, outside the rhythm: after this PC's own save, when the program comes to the front."""
        if not self._poke_pending:
            self._poke_pending = True
            QTimer.singleShot(delay_ms, self._poked)

    def _poked(self) -> None:
        if self._poke_pending and not self.stopped:
            self.tick()

    def stop(self) -> None:
        """No more checks from this object (the program closes, a test ends)."""
        self.stopped = True
        self._poke_pending = False
        self.timer.stop()                      # (_poked and _app_state look at stopped)

    def _app_state(self, state) -> None:
        if state == Qt.ApplicationActive and not self.stopped:
            self.poke()


def _busy(e) -> bool:
    text = str(e).lower()
    return "locked" in text or "busy" in text


# v0.59.1: measuring and backing off
STATS_SECONDS = 10 * 60          # the Administrator sees the last ten minutes
BACKOFF_SECONDS = 5 * 60         # a slow share: the general interval for five minutes, then the fast one again
SLOW_FRACTION = 0.5              # a check that takes half the fast interval is too slow for it ...
SLOW_MIN_MS = 500                # ... but never less than half a second


def log_path() -> Path:
    import os
    base = os.environ.get("SINOPTIK_LOG_DIR") or os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / ".sinoptik"
    return (root if os.environ.get("SINOPTIK_LOG_DIR") else root / "Sinoptik") / "osvezavanje.log"


def log(text: str) -> None:
    """One line in %LOCALAPPDATA%\\Sinoptik\\osvezavanje.log (kept under 256 KB) for the multi-PC check."""
    try:
        p = log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.stat().st_size > 256_000:
            p.replace(p.with_suffix(".old.log"))
        with p.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now().isoformat(timespec='seconds')} {storage.hostname()} {text}\n")
    except OSError:
        pass


_shared: dict = {}


def shared(db) -> LiveRefresh:
    """The program's one LiveRefresh for this database."""
    r = _shared.get("refresh")
    if r is None or r.db is not db:
        if r is not None:                  # L5: the one it replaces (another database) checks no more
            r.stop()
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


REPLAY_MS = 1000          # a change that waited for a dialog is looked at again this often


def _must_wait(win) -> str | None:
    """Why the changes of other PCs wait now (None: they are shown at once). C63 (decision 4): never under the
    sign-out questions or the password dialog, nor under any other modal dialog that goes on with what it read;
    L3: while the window is locked or hidden they wait too, and are shown after the unlock."""
    if getattr(win, "_locked", False):
        return "locked"
    if not win.isVisible():
        return "hidden"
    if getattr(win, "_signing", False) or QApplication.activeModalWidget() is not None:
        return "dialog"
    return None


def replay(win) -> None:
    """The changes that waited (L3, C63): shown now, or later again if the window still has to wait."""
    if getattr(win, "_live_pending", None):
        on_changed(win, set())


def _wait(win, areas: set[str], why: str) -> None:
    win._live_pending = set(getattr(win, "_live_pending", None) or ()) | set(areas)
    if why != "dialog":                    # the unlock (or finalize) calls replay itself; a hidden window waits
        return
    t = getattr(win, "_live_replay", None)
    if t is None:
        t = win._live_replay = QTimer(win, singleShot=True, interval=REPLAY_MS)
        t.timeout.connect(lambda: replay(win))
    if not t.isActive():
        t.start()


def on_changed(win, areas: set[str]) -> None:
    why = _must_wait(win)
    if why is not None:
        if areas or getattr(win, "_live_pending", None):
            _wait(win, areas, why)
        return
    areas = set(areas) | set(getattr(win, "_live_pending", None) or ())
    win._live_pending = set()
    if not areas:
        return
    try:
        if areas & {live.CASES, live.LOCKS}:
            _open_case(win, areas)
            win.refresh_case_list()
            if live.CASES in areas and win.f_pid.text().strip():
                win.refresh_patient_cases()
            if live.CASES in areas:                    # „Saopšteno”: a record or the flag from another PC
                from . import communications as comm_ui
                if comm_ui.refresh(win) and win.case_id is not None:
                    win.update_preview()
                from . import et_agreement as et_ui    # 1b: the agreement judged on another PC
                et_ui.refresh(win)
                from . import cyto_histo as ch_ui      # the correlation judged on another PC
                ch_ui.refresh(win)
                from . import worklists as wl_ui       # „Na čekanju” set or released on another PC
                wl_ui.refresh_case(win)
        if areas & {live.CASES, live.LAB} and win.case_id is not None:
            from . import fixation as fix_ui           # C65: times written at the grossing PC meanwhile
            fix_ui.reload(win)
        if areas & {live.LAB, live.IHC} and getattr(win, "lab_panel", None) is not None:
            win.lab_panel.reload()                 # reads again only when the register changed
            win.refresh_ihc()
        if areas & {live.LAB, live.IHC, live.SCANNER} and not areas & {live.CASES, live.LOCKS}:
            from . import worklists as wl_ui       # „Radne liste”: the counts of the lists that follow orders
            wl_ui.on_lab_changed(win)
        if live.LAB in areas:                          # L2: „Verifikacija lotova (n)…” for the pathologist
            from . import lot_checks as lot_ui
            lot_ui.refresh_menu(win)
        if live.PHOTOS in areas:                       # only new or changed photos are fetched (review finding 3)
            win.photo_panel.refresh()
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
        deleted_elsewhere(win)
        return
    _stage(win)
    if live.LOCKS in areas:
        win._heartbeat()                       # taken over / colleague finished: as the minute heartbeat does
        if win.case_id is None:
            return
    mine = (st["rev"], st["n_addenda"])
    known = (win.case_row.get("rev"), win.case_row.get("addenda_count"))
    if mine == known or mine == getattr(win, "_live_noticed", None):
        return
    if not win.dirty and not _dictating(win):  # nothing typed: show the saved version at once ...
        place = _remember_place(win)
        win.open_case(win.case_id)
        _restore_place(win, place)             # ... with the cursor where it was (v0.59.1)
        win.statusBar().showMessage(f"Slučaj je osvežen: sačuvao ga je {_who(win, st['updated_by'])} "
                                    f"({_hm(st['updated_at'])}).", 15_000)
        return
    if not _dictating(win) and _take_gross(win):   # C5: only the shared Makroskopski opis changed, not edited here
        return
    win._live_noticed = mine                   # typing: ask once per new version, never overwrite
    win.live_notice.show_change(_who(win, st["updated_by"]), _hm(st["updated_at"]))


def _take_gross(win) -> bool:
    take = getattr(win, "take_shared_gross_now", None)
    if take is None:
        return False
    place = _remember_place(win)
    try:
        done = take()
    except storage.Errors:
        return False
    if done:
        _restore_place(win, place)
    return done


# ---------------------------------------------------------------- keeping the user's place (v0.59.1)
_EDITABLE = (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox)
_META_FIELDS = ("f_case", "f_pid", "f_path")


def _dictating(win) -> bool:
    """A dictation into the open case is running: a reload would pull the field from under it."""
    form = getattr(win, "form", None)
    try:
        return any(getattr(b, "state", "idle") != "idle" for b in (form.dictation_bars() if form else []))
    except RuntimeError:                       # a bar of a form that is being replaced
        return False


def _cursor_of(w):
    if isinstance(w, QLineEdit):
        return w.cursorPosition()
    if isinstance(w, (QTextEdit, QPlainTextEdit)):
        return w.textCursor().position()
    return None


def _set_cursor(w, pos) -> None:
    if pos is None:
        return
    if isinstance(w, QLineEdit):
        w.setCursorPosition(min(pos, len(w.text())))
    elif isinstance(w, (QTextEdit, QPlainTextEdit)):
        tc = w.textCursor()
        tc.setPosition(min(pos, len(w.toPlainText())))
        w.setTextCursor(tc)


def _editables(parent) -> list:
    return [c for c in parent.findChildren(QWidget) if isinstance(c, _EDITABLE)]


def _remember_place(win) -> dict | None:
    """Where the user is in the open case: the field with the focus (by its item and position among the item's
    fields, because the form is built anew), the cursor in it and how far the form is scrolled."""
    form = getattr(win, "form", None)
    place = {"scroll": form.verticalScrollBar().value() if form is not None else None}
    fw = QApplication.focusWidget()
    if fw is None or not win.isActiveWindow() or not win.isAncestorOf(fw):
        return place                           # the user is not typing in this window: nothing to keep
    for name in _META_FIELDS:
        if getattr(win, name, None) is fw:
            place.update(meta=name, cursor=_cursor_of(fw))
            return place
    if form is not None and form.isAncestorOf(fw):
        boxes = [(w.key, w) for w in getattr(form, "part_widgets", [])]     # a range: the further numbers' boxes
        for key, w in [*getattr(form, "widgets", {}).items(), *boxes]:
            if w is fw or w.isAncestorOf(fw):
                fields = _editables(w)
                place.update(item=key, index=fields.index(fw) if fw in fields else 0, cursor=_cursor_of(fw))
                break
    return place


def _restore_place(win, place: dict | None) -> None:
    if not place:
        return
    target = None
    if place.get("meta"):
        target = getattr(win, place["meta"], None)
    elif place.get("item") is not None and getattr(win, "form", None) is not None:
        w = win.form.widget_for(place["item"])
        fields = _editables(w) if w is not None else []
        if fields:
            target = fields[min(place["index"], len(fields) - 1)]
    if target is not None and target.isEnabled():
        target.setFocus(Qt.OtherFocusReason)
        _set_cursor(target, place.get("cursor"))
    scroll = place.get("scroll")
    if scroll is not None and getattr(win, "form", None) is not None:
        bar = win.form.verticalScrollBar()
        bar.setValue(scroll)
        QTimer.singleShot(0, bar, lambda: bar.setValue(scroll))     # once the new form has its height


def deleted_elsewhere(win) -> None:
    """L5: the open case was deleted on another PC – the window keeps it on the screen, read only, with a clear
    message, so nothing more can be typed into a case that no longer exists (its text can still be copied)."""
    if getattr(win, "_deleted_elsewhere", False):
        return
    win._deleted_elsewhere = True
    win.dirty = False
    win._apply_status()
    win.statusBar().showMessage(DELETED, 60_000)


DELETED = ("Otvoreni slučaj je u međuvremenu obrisan na drugom računaru. Prikaz je samo za čitanje; tekst izveštaja "
           "možete kopirati („Kopiraj izveštaj”).")


def _stage(win) -> None:
    """L4: the ex tempore stage moved on another PC (it is no change of the content and raises no revision): the
    window takes it without reloading the case."""
    try:
        r = win.db.conn.execute("SELECT et_stage FROM cases WHERE id=?", (win.case_id,)).fetchone()
    except storage.Errors:
        return
    if r is not None and r[0] != win.case_row.get("et_stage"):
        win.case_row["et_stage"] = r[0]
        win.update_preview()


RELOAD_QUESTION = ("Učitati verziju koja je sada sačuvana?\n\nVaše nesačuvane izmene biće odbačene. Vaš tekst "
                   "izveštaja biće kopiran u clipboard, da ga možete ponovo upotrebiti.")


def reload_case(win) -> None:
    """„Učitaj sačuvanu verziju” (L5): asks once before unsaved text is discarded, and keeps that text on the
    clipboard."""
    if win.case_id is None:
        win.live_notice.hide()
        return
    if win.dirty:
        if QMessageBox.question(win, "Učitaj sačuvanu verziju", RELOAD_QUESTION) != QMessageBox.Yes:
            return
        try:
            QGuiApplication.clipboard().setText(win.report_text(draft_mark=True))
        except Exception:  # noqa: BLE001 - nothing to copy (the case cannot be read now): the load still goes
            pass
    win.live_notice.hide()
    win.dirty = False
    win.open_case(win.case_id)


def case_opened(win) -> None:
    """open_case / new case: no notice of an older version stays on screen."""
    win._live_noticed = None
    if getattr(win, "_deleted_elsewhere", False):
        win._deleted_elsewhere = False
    notice = getattr(win, "live_notice", None)
    if notice is not None:
        notice.hide()
