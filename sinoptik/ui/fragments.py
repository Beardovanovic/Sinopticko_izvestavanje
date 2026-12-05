"""Podešavanja → Broj fragmenata na preparatima… (I2, administrator): the fragment count switched on or off, the
smallest piece that counts, whether more pieces than described is a warning too, the older slides, a new count."""
from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLabel,
                               QMessageBox, QPushButton, QVBoxLayout)

from .. import auth, fragments

TITLE = "Broj fragmenata na preparatima"


def _day(iso: str | None) -> str:
    try:
        return date.fromisoformat(iso).strftime("%d.%m.%Y.") if iso else ""
    except ValueError:
        return iso or ""


class FragmentsDialog(QDialog):
    def __init__(self, conn, user=None, parent=None):
        super().__init__(parent)
        self.conn, self.user = conn, user
        self.setWindowTitle(TITLE)
        try:
            fragments.ensure(conn)
        except Exception:
            pass
        st = fragments.settings(conn)
        lay = QVBoxLayout(self)
        intro = QLabel("Računar koji indeksira preparate prebroji komade tkiva na skenu male uvećanja svakog novog "
                       "preparata. Ispod preparata se prikazuje „Fragmenti: opis 3, preparat 2”, u boji upozorenja "
                       "kad je na preparatu manje fragmenata nego u makroskopskom opisu (tkivo je možda izgubljeno). "
                       "Umnožak broja iz opisa (više preseka) je u redu. Ništa se ne blokira.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        self.enabled = QCheckBox("Uključeno")
        self.enabled.setChecked(st.enabled)
        form.addRow("Brojanje fragmenata", self.enabled)
        self.min_area = QDoubleSpinBox()
        self.min_area.setDecimals(3)
        self.min_area.setRange(*fragments.MIN_AREA_RANGE)
        self.min_area.setSingleStep(0.01)
        self.min_area.setSuffix(" mm²")
        self.min_area.setValue(st.min_area)
        self.min_area.setToolTip("Manji komadi (prašina, mrvice tkiva) se ne broje. Promena važi odmah, bez "
                                 "ponovnog čitanja preparata.")
        form.addRow("Najmanji fragment koji se broji", self.min_area)
        self.warn_more = QCheckBox("Upozori i kad je na preparatu više fragmenata nego u opisu (a nije umnožak)")
        self.warn_more.setChecked(st.warn_more)
        form.addRow("", self.warn_more)
        since = _day(st.since)
        self.all_slides = QCheckBox(f"Prebroj i preparate skenirane pre {since}" if since else
                                    "Prebroj i ranije skenirane preparate")
        self.all_slides.setChecked(st.all_slides)
        self.all_slides.setToolTip("Bez ovoga se broje samo preparati skenirani od dana kad je brojanje počelo.")
        form.addRow("Stari preparati", self.all_slides)
        lay.addLayout(form)
        self.status = QLabel()
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.again = QPushButton("Prebroj ponovo sve preparate…")
        self.again.clicked.connect(self.count_again)
        lay.addWidget(self.again)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self._show_status()

    def _show_status(self) -> None:
        c = fragments.counts(self.conn)
        st = fragments.settings(self.conn)
        text = f"Prebrojano preparata: {c['counted']}"
        if c["failed"]:
            text += f", nije moglo da se prebroji: {c['failed']}"
        if st.since:
            text += f". Brojanje je počelo {_day(st.since)}"
        self.status.setText(text + ".")

    def count_again(self, confirm: bool = True) -> int:
        if confirm and QMessageBox.question(
                self, TITLE, "Svi preparati će biti prebrojani ponovo, jedan po jedan, na računaru koji ih "
                             "indeksira. Nastaviti?") != QMessageBox.Yes:
            return 0
        n = fragments.count_again(self.conn, self.user)
        self._show_status()
        return n

    def accept(self) -> None:
        try:
            fragments.save_settings(self.conn, self.user, enabled=self.enabled.isChecked(),
                                    min_area=self.min_area.value(), warn_more=self.warn_more.isChecked(),
                                    all_slides=self.all_slides.isChecked())
        except auth.AuthError as e:
            QMessageBox.warning(self, TITLE, str(e))
            return
        super().accept()


def show_settings(win) -> None:
    """Podešavanja → Broj fragmenata na preparatima… (administrator)."""
    user = getattr(win, "user", None)
    if user is not None and not user.can("settings"):
        QMessageBox.information(win, TITLE, "Ovo podešava administrator.")
        return
    FragmentsDialog(win.db.conn, user, win).exec()
    panel = getattr(win, "slide_panel", None)
    if panel is not None:
        panel.reload()
