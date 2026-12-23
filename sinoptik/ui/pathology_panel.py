"""„Patologija”: the signed pathology report of the case linked to one order of a centre, read only (B2).

Bojan, 2 Dec 2026: "Nuklearna medicina sees our whole report when we Finalizuj report", and the same for the Centar za
imidžing dijagnostiku. The panel shows what order_links.signed_report gives: the signed report with every signed
addendum, the last signed version while the case is amended or completed, and only the stage while nothing is signed
– never draft text, never other cases of the patient. „Kopiraj”, „Štampaj…” and the earlier signed versions.
The imaging window shows it under the order list (permission imaging_pathology_view); Nuklearna medicina shows it
in its tab „Citologija” (NM-4, permission nm_cytology_view).
"""
from __future__ import annotations

import html

from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QToolButton,
    QVBoxLayout,
)

from .. import order_links as L
from .. import storage

EMPTY = {"none": "Uputnica još nije povezana sa slučajem patologije. Veza se pravi pri prijemu u laboratoriji.",
         "waiting": "Laboratorija je uputnicu povezala sa brojem slučaja; slučaj još nije unet.",
         "work": "Izveštaj patologije još nije potpisan. Prikazuje se posle potpisivanja („Finalizuj”)."}


def _date(iso: str | None) -> str:
    iso = iso or ""
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}. {iso[11:16]}".strip() if len(iso) >= 10 else ""


class PathologyPanel(QGroupBox):
    """set_order(order) shows the pathology report of that order; refresh() rereads it (the window's list timer)."""

    def __init__(self, db, source: str = L.IMG, names: dict | None = None, parent=None, title: str = ""):
        super().__init__(title or "Patologija – potpisan izveštaj (samo čitanje)", parent)
        self.db, self.source = db, source
        self.names = names or {}
        self.order: dict | None = None
        self.info: dict = {}
        self.earlier: dict | None = None      # PP2: an earlier version the user chose stays until another choice
        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)
        self.line = QLabel()
        self.line.setObjectName("labTag")
        self.line.setWordWrap(True)
        v.addWidget(self.line)
        self.note = QLabel()
        self.note.setObjectName("hint")
        self.note.setWordWrap(True)
        v.addWidget(self.note)
        self.text = QPlainTextEdit(readOnly=True)
        f = QFont("Consolas")
        f.setStyleHint(QFont.Monospace)
        f.setPointSize(9)
        self.text.setFont(f)
        v.addWidget(self.text, 1)
        row = QHBoxLayout()
        self.copy_btn = QPushButton("Kopiraj")
        self.copy_btn.setToolTip("Tekst potpisanog izveštaja patologije u clipboard")
        self.copy_btn.clicked.connect(self.copy)
        self.print_btn = QPushButton("Štampaj…")
        self.print_btn.clicked.connect(self.print_report)
        self.earlier_btn = QToolButton(text="Ranije verzije ▾")
        self.earlier_btn.setToolTip("Potpisane verzije zamenjene izmenjenim izveštajem")
        self.earlier_btn.setPopupMode(QToolButton.InstantPopup)
        self.earlier_menu = QMenu(self.earlier_btn)
        self.earlier_btn.setMenu(self.earlier_menu)
        for b in (self.copy_btn, self.print_btn, self.earlier_btn):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        self.set_order(None)

    def set_order(self, order: dict | None) -> None:
        if (order or {}).get("id") != (self.order or {}).get("id"):
            self.earlier = None                      # another order: its current report
            self.info = {}
        self.order = order
        self.refresh()

    def refresh(self) -> None:
        """Rereads the report; the text stays where it was scrolled when nothing changed."""
        o = self.order
        if o is None or o.get("id") is None:
            info = {}
        else:
            try:
                info = L.signed_report(self.db.conn, self.source, o["id"])
            except storage.Errors:
                self.note.setText("Baza trenutno nije dostupna – izveštaj patologije će biti prikazan kasnije.")
                return
        if info == self.info and o is not None:
            return
        self.info = info
        if self.earlier is not None and o is not None and any(
                e.get("version") == self.earlier.get("version") for e in info.get("earlier") or []):
            self._fill_menu(info)                    # PP2: the chosen earlier version stays on the screen
            return
        self.earlier = None
        state = info.get("state")
        if o is None:
            self.line.setText("Izaberite uputnicu.")
        else:
            self.line.setText(f"Uputnica {o.get('number')} · {info.get('line', '')}")
        shown = state in ("final", "changing")
        who = self.names.get(info.get("signed_by"), info.get("signed_by") or "")
        notes = [info.get("note") or ""] if shown else [EMPTY.get(state, "")] if o is not None else []
        if shown:
            notes.insert(0, f"Potpisao/la {who}, {_date(info.get('signed_at'))}" + (
                f" · verzija {info['version']}" if (info.get("version") or 1) > 1 else ""))
        self.note.setText("\n".join(n for n in notes if n))
        self.text.setPlainText((info.get("text") or "") if shown else "")
        self.text.setVisible(shown)
        self.copy_btn.setEnabled(shown)
        self.print_btn.setEnabled(shown)
        self._fill_menu(info)

    def _fill_menu(self, info: dict) -> None:
        self.earlier_menu.clear()
        if self.earlier is not None:
            self.earlier_menu.addAction("Trenutna verzija", self.show_current)
            self.earlier_menu.addSeparator()
        for e in info.get("earlier") or []:
            self.earlier_menu.addAction(f"Verzija {e['version']} – potpisano {_date(e['signed_at'])}, zamenjena "
                                        f"{_date(e['replaced_at'])}", lambda e=e: self.show_earlier(e))
        self.earlier_btn.setVisible(bool(info.get("earlier")))

    def show_current(self) -> None:
        """Back from an earlier version to the current signed report."""
        self.earlier = None
        self.info = {}
        self.refresh()

    def show_earlier(self, e: dict) -> None:
        who = self.names.get(e.get("signed_by"), e.get("signed_by") or "")
        self.note.setText(f"RANIJA VERZIJA {e['version']} (zamenjena {_date(e.get('replaced_at'))}; razlog izmene: "
                          f"{e.get('reason') or '—'}) · potpisao/la {who}, {_date(e.get('signed_at'))}")
        self.text.setPlainText(e.get("text") or "")
        self.text.setVisible(True)
        self.earlier = e                             # PP2: kept through the window's 20 s refresh
        self._fill_menu(self.info)

    def copy(self) -> None:
        if not self.text.isHidden():
            QGuiApplication.clipboard().setText(self.text.toPlainText())

    def html(self) -> str:
        o = self.order or {}
        head = html.escape(f"Izveštaj patologije · {self.info.get('case_number') and 'PH ' + self.info['case_number']}"
                           f" · uputnica {o.get('number', '')}")
        return (f"<p><b>{head}</b><br>{html.escape(self.note.text()).replace(chr(10), '<br>')}</p>"
                f"<pre>{html.escape(self.text.toPlainText())}</pre>")

    def print_report(self) -> None:
        from PySide6.QtGui import QPageSize
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter

        from .lab_orders import _document
        if self.text.isHidden():
            return
        printer = QPrinter(QPrinter.HighResolution)
        printer.setPageSize(QPageSize(QPageSize.A4))
        dlg = QPrintDialog(printer, self)
        dlg.setWindowTitle("Štampaj izveštaj patologije")
        if dlg.exec() == QDialog.Accepted:
            _document(self.html()).print_(printer)
