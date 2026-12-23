"""„Obavezno dodeljivanje fotografija” (v0.63.0, Bojan 29 Nov 2026: „lab tech on Makroskop or pathologist on
Grossing has to add photos to the case number”).

Off by default; the Administrator turns it on (Podešavanja). From that moment every grossing photo that the
index could not file (offered a case, in conflict, or with no trace at all) is a duty of the two workplaces that
work with the photos: the Makroskop PC (the technician) and the Grossing PC (the pathologist, resident or
technician signed in there). On those PCs only:

* a counter „Fotografije bez slučaja: N” in the toolbar opens the list (photo_suggestions, duty mode);
* before the user leaves the case they work on (another case, a new one), closes the window, or hands the board
  to the next technician, a dialog lists every open photo – the ones taken while one of the user's own cases
  was open at the grossing table first – and „Nastavi” is enabled only when none is left. „Odustani” keeps the
  case open. A forced restart for a new version is never stopped.

Who may give photos to cases is the existing permission „gross” (UI option photo_assign); no new rights. The
list comes from the department database (photo_store.photo_pending), refreshed by the live „photos” topic.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QToolButton

from .. import photo_store, workplace
from . import dbguard
from ..auth import ui_visible
from . import theme

DUTY_ROLES = (workplace.GROSSING, workplace.MAKROSKOP)
REFRESH_MS = 60_000
TITLE = "Fotografije bez slučaja"


def required(db) -> bool:
    try:
        return photo_store.required_since(db.conn) is not None
    except Exception:
        return False


def duty_here(db, user) -> bool:
    """Whether the signed-in user on this PC must give the open photos to cases."""
    return (user is not None and workplace.current_role() in DUTY_ROLES and ui_visible(user, "photo_assign")
            and required(db))


def open_count(db, user) -> int:
    try:
        return len(photo_store.duty(db.conn, getattr(user, "username", None), time.time()))
    except Exception:
        return 0


def restarting() -> bool:
    """A forced restart for a new version (or the program quitting) is never held up by the duty."""
    app = QApplication.instance()
    if app is None or app.closingDown():
        return True
    for w in app.topLevelWidgets():
        watcher = getattr(w, "_update_watcher", None)
        if watcher is not None and getattr(watcher, "restarting", False):
            return True
    return False


def photo_root(db, settings=None) -> str | None:
    """The photo folder as this PC reads it (for thumbnails): its own setting wins over the department one."""
    from .. import photos, sources
    from ..indexshare import local_path
    sources.ensure(getattr(db, "conn", None), settings)
    main = sources.main_folder(sources.current(sources.PHOTOS))     # v0.66: the main folder of the list
    if main is not None:
        return main.where
    own = settings.value(photos.SETTING_KEY, "") if settings is not None else ""
    return local_path(own or db.setting(photos.SETTING_KEY))


def before_leaving(parent, db, user, root: str | None, what: str) -> bool:
    """True when the user may go on (no duty here, nothing open, or all resolved now); False keeps them where
    they are. `what` says what they were about to do (Serbian, e.g. „zatvorite slučaj 123/26”)."""
    if not duty_here(db, user) or restarting():
        return True
    if not open_count(db, user):
        return True
    from .photo_suggestions import SuggestionsDialog
    why = (f"Pre nego što {what}, dodelite slučaju svaku fotografiju sa makroskopije koja još nema slučaj, ili "
           "označite da ne pripada nijednom slučaju (Administrator je uključio obavezno dodeljivanje).")
    dlg = SuggestionsDialog(root, db, user, parent, duty=True, why=why)
    ok = bool(dlg.exec())
    refresh_counters()
    return ok and not open_count(db, user)


_counters: list = []


def refresh_counters() -> None:
    for c in list(_counters):
        try:
            c._tick()
        except RuntimeError:                     # its window is gone
            _counters.remove(c)


class DutyCounter(QToolButton):
    """„Fotografije bez slučaja: N” – shown only where the duty applies and something is open."""

    def __init__(self, db, user_of, root_of, parent=None):
        super().__init__(parent)
        self.db, self.user_of, self.root_of = db, user_of, root_of
        self.count = 0
        self.action = None                        # the toolbar's QAction for it (visibility)
        self.setToolTip("Fotografije sa makroskopije koje još nemaju slučaj: dodelite ih slučaju ili označite da "
                        "ne pripadaju nijednom")
        self.clicked.connect(self.open_list)
        self.timer = QTimer(self, interval=REFRESH_MS)
        self.timer.timeout.connect(dbguard.unless_away(self._tick))     # H1S: not while the server is away
        self.timer.start()
        self._live_hooked = False
        _counters.append(self)
        self.destroyed.connect(lambda *_: self in _counters and _counters.remove(self))
        QTimer.singleShot(0, self, self._tick)          # with self as context: dropped if the window is gone first

    def _hook_live(self) -> None:
        """The program's live refresh (made by the window after its toolbar), never one of its own."""
        if self._live_hooked:
            return
        try:
            from . import live
            r = live._shared.get("refresh")
            if r is not None and r.db is self.db:
                r.changed.connect(self._live)
                self._live_hooked = True
        except Exception:
            pass

    def _tick(self) -> None:
        if self.window().isVisible():            # a closed or hidden window reads nothing
            self._hook_live()
            self.refresh()

    def _live(self, areas) -> None:
        if not areas or "photos" in set(areas):
            self._tick()

    def _show(self, on: bool) -> None:
        if self.action is not None:
            self.action.setVisible(on)
        else:
            self.setVisible(on)

    def refresh(self) -> None:
        user = self.user_of()
        self.count = open_count(self.db, user) if duty_here(self.db, user) else 0
        self.setText(f"{TITLE}: {self.count}")
        theme.set_tone(self, "alarm" if self.count else None)
        self._show(self.count > 0)

    def open_list(self) -> None:
        from .photo_suggestions import SuggestionsDialog
        SuggestionsDialog(self.root_of(), self.db, self.user_of(), self.window(), duty=True).exec()
        refresh_counters()
