"""Dugme mikrofona iznad polja "Opis" u Makroskopskom opisu (v0.28).

Držite dugme pritisnuto dok govorite (pusti = kraj), ili kratko kliknite za početak i ponovo za kraj.
Dok se govori, tekst se pojavljuje u polju (sivo, brzi model); kada se mikrofon pusti, tačniji model prepiše
ceo snimak i zameni taj tekst. Patolog posle ispravlja tekst kao i svaki drugi.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QTextCharFormat, QTextCursor, QColor
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QToolButton, QWidget

from .. import dictation

TOGGLE_CLICK = 0.4        # s; kraći pritisak = klik (uključi / isključi), duži = drži dok govoriš
_STATUS = None


def dictation_status() -> dictation.Status:
    global _STATUS
    if _STATUS is None:
        _STATUS = dictation.status()
    return _STATUS


class _Bridge(QObject):
    """Rezultati iz pozadinskih niti -> glavna nit (queued signali)."""
    live = Signal(str)
    final = Signal(str)
    error = Signal(str)


class DictationBar(QWidget):
    """Red sa dugmetom mikrofona i stanjem; upisuje u dati QPlainTextEdit."""

    def __init__(self, edit: QPlainTextEdit, parent=None, models=None, session_factory=None, status=None):
        super().__init__(parent)
        self.edit = edit
        self.models = models
        self._session_factory = session_factory or dictation.Session
        self.session = None
        self.state = "idle"                       # idle | recording | finishing
        self._pressed_at = 0.0
        self._toggle_mode = False
        self._anchor = 0                          # početak diktiranog teksta u polju
        self._span = 0                            # dužina trenutnog teksta uživo
        self._prefix = ""
        self.bridge = _Bridge()
        self.bridge.live.connect(self._on_live)
        self.bridge.final.connect(self._on_final)
        self.bridge.error.connect(self._on_error)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 2)
        lay.setSpacing(6)
        self.button = QToolButton(text="🎤 Diktiraj")
        self.button.setObjectName("micButton")
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.button.pressed.connect(self._on_pressed)
        self.button.released.connect(self._on_released)
        self.button.setStyleSheet(
            "QToolButton#micButton { padding: 4px 10px; border: 1px solid #2e86c1; border-radius: 4px;"
            " background: #eaf2fb; font-weight: bold; }"
            "QToolButton#micButton:disabled { border-color: #bbb; background: #f2f2f2; color: #999; }"
            "QToolButton#micButton[recording=\"true\"] { border-color: #c0392b; background: #fdecea; color: #c0392b; }")
        lay.addWidget(self.button)
        self.label = QLabel()
        self.label.setObjectName("hint")
        self.label.setWordWrap(True)
        lay.addWidget(self.label, 1)

        st = status or dictation_status()
        if st.ok:
            self.button.setToolTip("Držite pritisnuto dok govorite, ili kliknite za početak i ponovo za kraj. "
                                   "Govor se prepisuje na ovom računaru (bez interneta).")
            if self.models is None:
                self.models = dictation.shared_models()
            self.models.start()                    # učitavanje u pozadini, pre prvog pritiska
            self.label.setText("")
        else:
            self.button.setEnabled(False)
            self.button.setToolTip(st.message)
            self.label.setText(st.message)
        self._wait = QTimer(self, interval=500, timeout=self._poll_loading)

    # ------------------------------------------------------------ button
    def _on_pressed(self):
        if self.state == "recording":            # drugi klik u režimu klik-klik
            return
        if self.state == "finishing":
            return
        self._pressed_at = time.monotonic()
        self._toggle_mode = False
        self.start()

    def _on_released(self):
        if self.state != "recording":
            return
        held = time.monotonic() - self._pressed_at
        if not self._toggle_mode and held < TOGGLE_CLICK:
            self._toggle_mode = True             # kratak klik: snima dok se ponovo ne klikne
            self.button.setText("⏹ Završi diktiranje")
            return
        self.stop()

    # ------------------------------------------------------------ session
    def start(self):
        self.edit.setFocus()
        cur = self.edit.textCursor()
        if cur.hasSelection():                   # izabrani tekst se zamenjuje diktiranim
            cur.removeSelectedText()
        self._anchor = cur.position()
        self._prefix = self.edit.toPlainText()[:self._anchor]
        self._span = 0
        self.edit.setReadOnly(True)
        self.state = "recording"
        self.button.setText("🔴 Snimam… (pustite za kraj)")
        self.button.setProperty("recording", True)
        self.button.style().polish(self.button)
        b = self.bridge
        try:
            self.session = self._session_factory(self.models, b.live.emit, b.final.emit, b.error.emit)
            self.session.start()
        except Exception as e:                   # noqa: BLE001 (npr. mikrofon zauzet)
            self._on_error(f"Mikrofon nije dostupan: {e}")
            return
        if not self.models.ready.is_set():
            self.label.setText("Učitavam model za diktiranje (prvi put traje duže)… možete već govoriti.")
            self._wait.start()
        elif self.models.error:
            self._on_error(self.models.error)
        else:
            self.label.setText("Govorite… tekst se pojavljuje u polju.")

    def stop(self):
        if self.state != "recording":
            return
        self.state = "finishing"
        self.button.setText("⏳ Konačni prepis…")
        self.button.setEnabled(False)
        self.button.setProperty("recording", False)
        self.button.style().polish(self.button)
        self.label.setText("Tačniji model prepisuje ceo snimak…")
        self.session.stop()

    def _poll_loading(self):
        if self.models.ready.is_set():
            self._wait.stop()
            if self.models.error:
                self._on_error(self.models.error)
            elif self.state == "recording":
                self.label.setText("Govorite… tekst se pojavljuje u polju.")

    # ------------------------------------------------------------ text
    def _replace(self, text: str, live: bool):
        doc_len = len(self.edit.toPlainText())
        end = min(self._anchor + self._span, doc_len)
        cur = QTextCursor(self.edit.document())
        cur.setPosition(min(self._anchor, doc_len))
        cur.setPosition(end, QTextCursor.KeepAnchor)
        fmt = QTextCharFormat()
        if live:
            fmt.setForeground(QColor("#888888"))
            fmt.setFontItalic(True)
        ins = dictation.join_text(self._prefix, text)
        cur.insertText(ins, fmt)
        self._span = len(ins)
        if not live:                            # konačni tekst bez sivog formata, kursor iza njega
            cur.setPosition(self._anchor)
            cur.setPosition(self._anchor + self._span, QTextCursor.KeepAnchor)
            cur.setCharFormat(QTextCharFormat())
            c = self.edit.textCursor()
            c.setPosition(self._anchor + self._span)
            self.edit.setTextCursor(c)

    def _on_live(self, text: str):
        if self.state == "recording":
            self._replace(text, live=True)

    def _on_final(self, text: str):
        self._replace(text, live=False)
        self._done("Gotovo – proverite i po potrebi ispravite tekst." if text else "Nije prepoznat govor.")

    def _on_error(self, msg: str):
        if self._span:                           # tekst uživo ostaje, ali u običnom formatu
            cur = QTextCursor(self.edit.document())
            cur.setPosition(self._anchor)
            cur.setPosition(min(self._anchor + self._span, len(self.edit.toPlainText())), QTextCursor.KeepAnchor)
            cur.setCharFormat(QTextCharFormat())
        if self.state == "recording" and self.session is not None:
            self.session.cancel()
        self._done(msg)

    def _done(self, msg: str):
        self._wait.stop()
        self.state = "idle"
        self.session = None
        self.edit.setReadOnly(False)
        self.button.setEnabled(True)
        self.button.setText("🎤 Diktiraj")
        self.button.setProperty("recording", False)
        self.button.style().polish(self.button)
        self.label.setText(msg)
