"""Dugme mikrofona iznad polja "Opis" u Makroskopskom opisu (v0.28).

Držite dugme pritisnuto dok govorite (pusti = kraj), ili kratko kliknite za početak i ponovo za kraj.
Dok se govori, tekst se pojavljuje u polju (sivo, brzi model); kada se mikrofon pusti, tačniji model prepiše
ceo snimak i zameni taj tekst. Patolog posle ispravlja tekst kao i svaki drugi.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QToolButton, QWidget

from .. import dictation
from . import theme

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
    """Red sa dugmetom mikrofona i stanjem; upisuje u dati QPlainTextEdit.

    v0.51: „▶ Reprodukuj” desno od „Diktiraj” pušta poslednji diktat ovog polja (Bojan, 27 Nov 2026); kad diktata
    u memoriji nema (slučaj ponovo otvoren), pita AUDIO_PROVIDER (prozor: poslednji sačuvan snimak slučaja).
    „Treniraj…” otvara prozor „Treniraj naš model (prekucaj tačan diktat)”. Signal captured nosi konačni prolaz
    (zvuk, Whisperov tekst, delovi) prozoru, koji ga čuva za učenje (dictation_learn.save_clip)."""
    captured = Signal(object)
    trainRequested = Signal()
    AUDIO_PROVIDER = None            # callable() -> float32 audio | None, set by the main window
    TRAIN_VISIBLE = False            # the main window shows „Treniraj…” when learning is on for the user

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
        # v0.55: its look (normal, disabled, recording) is QToolButton#micButton in theme.py
        lay.addWidget(self.button)
        self.play_btn = QToolButton(text="▶ Reprodukuj")
        self.play_btn.setObjectName("playButton")
        self.play_btn.setCursor(Qt.PointingHandCursor)
        self.play_btn.setToolTip("Pusti poslednji diktat ovog polja")
        self.play_btn.clicked.connect(self.toggle_play)
        lay.addWidget(self.play_btn)
        self.train_btn = QToolButton(text="🎓 Treniraj…")
        self.train_btn.setObjectName("trainButton")
        self.train_btn.setCursor(Qt.PointingHandCursor)
        self.train_btn.setToolTip("Treniraj naš model (prekucaj tačan diktat)")
        self.train_btn.clicked.connect(self.trainRequested.emit)
        self.train_btn.setVisible(self.TRAIN_VISIBLE)
        lay.addWidget(self.train_btn)
        self.last_audio = None
        self._play_timer = QTimer(self, interval=250, timeout=self._poll_play)
        self.label = QLabel()
        self.label.setObjectName("hint")
        self.label.setWordWrap(True)
        lay.addWidget(self.label, 1)

        st = status or dictation_status()
        self._status_ok, self._status_message = st.ok, ("" if st.ok else st.message)
        if st.ok:
            self.button.setToolTip("Držite pritisnuto dok govorite, ili kliknite za početak i ponovo za kraj. "
                                   "Govor se prepisuje na ovom računaru (bez interneta).")
            if self.models is None:
                self.models = dictation.shared_models()
            # PR B: the models load in the background on the first focus of the field or the first press, not
            # when the form is built (about 2.5 GB in memory on every PC that opens a case with a gross section)
            self.edit.installEventFilter(self)
            self.label.setText("")
        else:
            self.button.setEnabled(False)
            self.button.setToolTip(st.message)
            self.label.setText(st.message)
        self._wait = QTimer(self, interval=500, timeout=self._poll_loading)
        self._sync_play()

    def busy(self) -> bool:
        """Recording, transcribing or playing back."""
        return self.state != "idle" or self._play_timer.isActive() or self._wait.isActive()

    def reset(self) -> None:
        """As a newly built bar (its form is reused for another case, optimisation review finding 5): the last
        dictation and the message are forgotten. Only when not busy()."""
        self.last_audio = None
        self._anchor = self._span = 0
        self._prefix = ""
        self._toggle_mode = False
        self.button.setText("🎤 Diktiraj")
        self.button.setEnabled(self._status_ok)
        self.play_btn.setText("▶ Reprodukuj")
        for part in (self.button, self.play_btn, self.label):
            part.setVisible(True)
        self.train_btn.setVisible(self.TRAIN_VISIBLE)
        self.label.setText(self._status_message)
        self._sync_play()

    def eventFilter(self, obj, event):
        if obj is self.edit and event.type() == QEvent.FocusIn and self.button.isEnabled():
            self.load_models()
        return False

    def load_models(self) -> None:
        """Starts loading the dictation models in the background (nothing when they are loaded or loading)."""
        if self.models is not None and hasattr(self.models, "start"):
            self.models.start()

    # ------------------------------------------------------------ playback (v0.51)
    def _audio(self):
        if self.last_audio is not None and len(self.last_audio):
            return self.last_audio
        if callable(DictationBar.AUDIO_PROVIDER):
            try:
                return DictationBar.AUDIO_PROVIDER()
            except Exception:                    # noqa: BLE001 (server folder unreachable, old clip deleted)
                return None
        return None

    def _sync_play(self):
        can = self.state == "idle" and (self.last_audio is not None or callable(DictationBar.AUDIO_PROVIDER))
        self.play_btn.setEnabled(can or self._play_timer.isActive())

    def toggle_play(self):
        if self._play_timer.isActive():
            dictation.stop_playback()
            self._play_done()
            return
        audio = self._audio()
        if audio is None or not len(audio):
            self.label.setText("Nema snimljenog diktata za ovo polje.")
            return
        try:
            secs = dictation.play(audio)
        except Exception as e:                   # noqa: BLE001 (no output device)
            self.label.setText(f"Reprodukcija nije moguća: {e}")
            return
        self.play_btn.setText("⏹ Zaustavi")
        self.label.setText(f"Reprodukujem diktat ({secs:.0f} s)…")
        self._play_timer.start()

    def _poll_play(self):
        if not dictation.playing():
            self._play_done()

    def _play_done(self):
        self._play_timer.stop()
        self.play_btn.setText("▶ Reprodukuj")
        self._sync_play()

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
        if self._play_timer.isActive():
            dictation.stop_playback()
            self._play_done()
        self.load_models()                       # first press: load now; the recording does not wait for it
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
        self.play_btn.setEnabled(False)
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

    def toggle(self) -> bool:
        """P13 foot pedal: one press starts (as a short click), the next one ends. False when nothing happened."""
        if not (self.button.isEnabled() and self.button.isVisible()):
            return False
        if self.state == "idle":
            self._on_pressed()
            if self.state == "recording":
                self._toggle_mode = True
                self.button.setText("⏹ Završi diktiranje")
            return self.state == "recording"
        if self.state == "recording":
            self.stop()
            return True
        return False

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
            fmt.setForeground(theme.color("live_text"))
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
        s = self.session
        audio = getattr(s, "final_audio", None)
        if audio is not None and len(audio):
            self.last_audio = audio
            self.captured.emit({"audio": audio, "raw": getattr(s, "raw_text", "") or text, "shown": text,
                                "segments": list(getattr(s, "segments", []) or []),
                                "model": self.models.model_label() if hasattr(self.models, "model_label") else ""})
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
        self._sync_play()
