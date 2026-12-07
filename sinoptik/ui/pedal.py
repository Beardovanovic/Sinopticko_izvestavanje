"""„Nožna pedala” – a USB foot pedal that starts and stops dictation (P13, coordinator's design of 4 Dec 2026).

A USB foot pedal acts as a keyboard key. Per PC (QSettings, not the shared database): off by default; the user
presses the pedal once in „Nauči taster…” and BRPIS remembers that key. While a BRPIS window is active, the key is
taken by BRPIS and never typed into a text field; one press starts dictation (as a short click on „🎤 Diktiraj”),
the next one ends it. The dictation bar is the one of the text field that has the focus, else the first visible one
of the window (Makroskopski opis). Untried on a real pedal: built on how such pedals present themselves (a key).

Who reaches the setting: every user who may dictate (auth UI option "dictation"), from the user menu of the reporting
and grossing window.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QSettings, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout)

from . import appfilter

TITLE = "Nožna pedala"
MENU_TEXT = "Nožna pedala…"
ON_KEY = "pedala/ukljucena"
KEY_KEY = "pedala/taster"
MODS_KEY = "pedala/modifikatori"
ACTION_TEXT = "Počni / završi diktiranje (kao klik na „🎤 Diktiraj”)"
REFUSED = {Qt.Key_Escape, Qt.Key_Tab, Qt.Key_Backtab, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Backspace,
           Qt.Key_Delete, Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr, Qt.Key_CapsLock}
_MODS = Qt.ShiftModifier | Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier


def _num(v) -> int:
    """A Qt key/modifier enum or a plain number as an int (PySide6 enums do not take int())."""
    return int(getattr(v, "value", v))


def _settings(settings=None) -> QSettings:
    return settings if settings is not None else QSettings("IOV", "Sinoptik")


def _bool(v) -> bool:
    return v in (True, "true", "1", 1)


def config(settings=None) -> tuple[bool, int | None, int]:
    """(on, key, modifiers) of this PC."""
    s = _settings(settings)
    key = s.value(KEY_KEY)
    try:
        key = int(key) if key not in (None, "") else None
    except (TypeError, ValueError):
        key = None
    try:
        mods = int(s.value(MODS_KEY) or 0)
    except (TypeError, ValueError):
        mods = 0
    return _bool(s.value(ON_KEY, False)) and key is not None, key, mods


def save_config(on: bool, key: int | None, mods: int = 0, settings=None) -> None:
    s = _settings(settings)
    s.setValue(ON_KEY, bool(on and key is not None))
    s.setValue(KEY_KEY, "" if key is None else int(key))
    s.setValue(MODS_KEY, _num(mods))
    s.sync()


def key_text(key: int | None, mods: int = 0) -> str:
    if key is None:
        return "nije naučen"
    return QKeySequence(_num(mods) | _num(key)).toString(QKeySequence.NativeText) or f"kod {key}"


def printable(key: int, mods: int = 0) -> bool:
    """A letter, digit or space without Ctrl/Alt: BRPIS would no longer let that character be typed."""
    if _num(mods) & _num(Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
        return False
    return _num(Qt.Key_Space) <= _num(key) <= _num(Qt.Key_ydiaeresis)


# ---------------------------------------------------------------- what the pedal does
def dictation_bar(win):
    """The dictation bar of the focused text field of `win`, else its first visible usable one."""
    form = getattr(win, "form", None)
    bars = form.dictation_bars() if form is not None and hasattr(form, "dictation_bars") else []
    if not bars:
        return None
    w = QApplication.focusWidget()
    while w is not None:
        bar = getattr(w, "dictation", None)
        if bar is not None and bar in bars:
            return bar
        w = w.parentWidget()
    busy = [b for b in bars if getattr(b, "state", "idle") != "idle"]
    if busy:
        return busy[0]                       # the one already recording ends, wherever the focus went
    for b in bars:
        if b.button.isVisible() and b.button.isEnabled():
            return b
    return None


def act(win) -> bool:
    """The pedal was pressed while `win` is active: start or end dictation. False when nothing happened."""
    bar = dictation_bar(win)
    if bar is None:
        return False
    toggle = getattr(bar, "toggle", None)
    return bool(toggle()) if callable(toggle) else False


class PedalFilter(QObject):
    """Application-wide: takes the learned key while a BRPIS window is active (never typed into a field)."""

    def __init__(self, settings=None):
        super().__init__()
        self._settings = settings
        self.paused = False                  # while „Nauči taster…” listens
        self.reload()

    def reload(self) -> None:
        self.on, self.key, self.mods = config(self._settings)

    def matches(self, e) -> bool:
        return (self.on and not self.paused and e.key() == self.key
                and _num(e.modifiers() & _MODS) == int(self.mods))

    def eventFilter(self, obj, e):  # noqa: N802
        t = e.type()
        if t not in (QEvent.KeyPress, QEvent.KeyRelease, QEvent.ShortcutOverride):
            return False
        if not self.matches(e):
            return False
        win = QApplication.activeWindow()
        if win is None:
            return False                     # not ours: another program has the keyboard
        if t == QEvent.ShortcutOverride:
            e.accept()                       # no shortcut of the window fires on the pedal's key
            return True
        if t == QEvent.KeyPress and not e.isAutoRepeat():
            act(win)
        return True                          # swallowed: the key never reaches a text field


_FILTER: PedalFilter | None = None


def install(app=None) -> PedalFilter | None:
    """Puts the filter on the application once (idempotent)."""
    global _FILTER
    app = app or QApplication.instance()
    if app is None:
        return None
    if _FILTER is None:
        _FILTER = PedalFilter()
        appfilter.install(_FILTER, (QEvent.KeyPress, QEvent.KeyRelease, QEvent.ShortcutOverride), app)
    return _FILTER


def uninstall(app=None) -> None:
    global _FILTER
    app = app or QApplication.instance()
    if app is not None and _FILTER is not None:
        appfilter.uninstall(_FILTER)
    _FILTER = None


def add_menu(menu, win) -> None:
    """„Nožna pedala…” in the user menu of the window, for whoever may dictate on this PC; starts the filter."""
    from ..auth import ui_visible
    install()
    if ui_visible(getattr(win, "user", None), "dictation"):
        menu.addAction(MENU_TEXT, lambda: PedalDialog(win).exec())


# ---------------------------------------------------------------- the setting
class LearnDialog(QDialog):
    """Waits for one key press (the pedal)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        self.key: int | None = None
        self.mods = 0
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Pritisnite pedalu sada (Esc = odustani)."))
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        bb.rejected.connect(self.reject)
        for b in bb.buttons():
            b.setFocusPolicy(Qt.NoFocus)
        lay.addWidget(bb)

    def keyPressEvent(self, e):  # noqa: N802
        k = e.key()
        if k == Qt.Key_Escape:
            self.reject()
            return
        if k in REFUSED or k in (0, Qt.Key_unknown):
            return
        self.key, self.mods = _num(k), _num(e.modifiers() & _MODS)
        self.accept()


class PedalDialog(QDialog):
    def __init__(self, parent=None, settings=None):
        super().__init__(parent)
        self._settings = settings
        self.setWindowTitle(TITLE)
        on, self.key, self.mods = config(settings)
        lay = QVBoxLayout(self)
        intro = QLabel("USB nožna pedala se računaru predstavlja kao taster tastature. Kada je uključena, njen "
                       "taster BRPIS koristi samo dok je prozor BRPIS-a aktivan i nikada ga ne upisuje u tekst. "
                       "Podešavanje važi za ovaj računar.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        self.on = QCheckBox("Uključena")
        self.on.setChecked(_bool(_settings(settings).value(ON_KEY, False)))
        form.addRow("Pedala:", self.on)
        self.key_label = QLabel()
        self.learn = QPushButton("Nauči taster…")
        self.learn.clicked.connect(self.learn_key)
        form.addRow("Taster:", self.key_label)
        form.addRow("", self.learn)
        form.addRow("Radnja:", QLabel(ACTION_TEXT))
        lay.addLayout(form)
        self.note = QLabel()
        self.note.setWordWrap(True)
        from . import theme
        theme.set_tone(self.note, "warn")
        lay.addWidget(self.note)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._show()

    def _show(self) -> None:
        self.key_label.setText(key_text(self.key, self.mods))
        self.note.setText("Ovaj taster se dok je pedala uključena neće moći kucati u BRPIS-u."
                          if self.key is not None and printable(self.key, self.mods) else "")
        self.note.setVisible(bool(self.note.text()))

    def learn_key(self) -> None:
        f = _FILTER
        if f is not None:
            f.paused = True
        try:
            d = LearnDialog(self)
            if d.exec() and d.key is not None:
                self.key, self.mods = d.key, d.mods
                self.on.setChecked(True)
        finally:
            if f is not None:
                f.paused = False
        self._show()

    def accept(self):
        if self.on.isChecked() and self.key is None:
            QMessageBox.information(self, TITLE, "Prvo naučite taster pedale („Nauči taster…”).")
            return
        save_config(self.on.isChecked(), self.key, self.mods, self._settings)
        if _FILTER is not None:
            _FILTER.reload()
        super().accept()
