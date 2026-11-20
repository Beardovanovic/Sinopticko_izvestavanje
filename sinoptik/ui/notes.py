"""Panel with CAP explanatory notes (Serbian summaries)."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import Signal

from ..capnotes import load_notes
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QTextBrowser, QToolButton,
                               QVBoxLayout, QWidget)

ORIGINAL = ("Originalni tekst objašnjenja (engleski) iz vaše CAP datoteke: {file}. "
            "Prevod/sažetak na srpskom za ovaj protokol još nije urađen.")
MISSING = ("Za ovaj protokol objašnjenja se prikazuju iz originalnih CAP Word (.docx) datoteka. "
           "Izaberite folder sa CAP datotekama: meni „Podešavanja” → „Folder sa CAP protokolima…”. "
           "Potrebna datoteka: <b>{file}</b> (ili druga verzija istog protokola).")
DISCLAIMER = ("*Sažetak (parafraza) objašnjenja iz CAP protokola na srpskom jeziku. "
              "Za potpun i obavezujući tekst videti originalni protokol.*")


class NotePanel(QWidget):
    closed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("notePanel")
        self.notes: dict = {}
        self.source = ""
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 0)
        head = QHBoxLayout()
        title = QLabel("<b>Objašnjenja (Explanatory notes)</b>")
        self.combo = QComboBox()
        self.combo.currentIndexChanged.connect(self._show_current)
        close = QToolButton(text="✕")
        close.setToolTip("Zatvori objašnjenja")
        close.setAutoRaise(True)
        close.clicked.connect(self._close)
        head.addWidget(title)
        head.addWidget(self.combo, 1)
        head.addWidget(close)
        lay.addLayout(head)
        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(True)
        lay.addWidget(self.browser, 1)

    def set_protocol(self, protocol, cap_folder: str = ""):
        self.cap_file = protocol.cap_file
        self.mode = "sr"
        self.notes = protocol.notes
        self.source = protocol.source
        self.found = None
        if not self.notes:
            self.notes, self.found = load_notes(cap_folder, protocol.cap_file)
            self.mode = "original" if self.notes else "missing"
        self.combo.blockSignals(True)
        self.combo.clear()
        for key, n in self.notes.items():
            self.combo.addItem(f"{key}. {n['title']}", key)
        self.combo.blockSignals(False)
        self.browser.clear()

    def show_note(self, key: str):
        idx = self.combo.findData(key)
        if idx < 0:
            if self.mode == "missing":
                self.browser.setHtml(MISSING.format(file=escape(self.cap_file or "?")))
            else:
                self.browser.setHtml(f"Napomena {escape(key)} nije pronađena u datoteci.")
            return
        if idx == self.combo.currentIndex():
            self._show_current()
        else:
            self.combo.setCurrentIndex(idx)

    def _show_current(self):
        key = self.combo.currentData()
        if key is None:
            return
        n = self.notes[key]
        if self.mode == "original":
            body = "".join(f"<p>{escape(par)}</p>" for par in n["text"].split("\n\n"))
            self.browser.setHtml(f"<h3>Napomena {key}. {escape(n['title'])}</h3>{body}<hr>"
                                 f"<p><i>{escape(ORIGINAL.format(file=self.found.name))}</i></p>")
            self.browser.verticalScrollBar().setValue(0)
            return
        self.browser.setMarkdown(f"### Napomena {key}. {n['title']}\n\n{n['text']}\n\n---\n\n"
                                 f"{DISCLAIMER} Izvor: {self.source}.")
        self.browser.verticalScrollBar().setValue(0)

    def _close(self):
        self.hide()
        self.closed.emit()
