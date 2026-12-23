"""Cancer registry export dialog – NAACCR Volume V (HL7 2.5.1 ORU^R01) batch file (v0.25)."""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from PySide6.QtCore import QDate, QSettings
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QGroupBox, QLabel, QLineEdit, QMessageBox, QVBoxLayout)

from .. import naaccr, storage
from . import theme
from . import dbguard


class RegistryDialog(QDialog):
    @dbguard.opening()
    def __init__(self, db, protocols, user, parent=None):
        super().__init__(parent)
        self.db, self.protocols, self.user = db, protocols, user
        self.setWindowTitle("Izvoz za registar za rak (NAACCR Vol. V)")
        self.resize(560, 0)
        s = naaccr.Settings.load(db)
        lay = QVBoxLayout(self)

        g = QGroupBox("Ustanova i prijem")
        f = QFormLayout(g)
        self.e_fac = QLineEdit(s.facility_name)
        self.e_fac_id = QLineEdit(s.facility_id)
        self.e_fac_id.setPlaceholderText("šifra ustanove koju dodeljuje registar")
        self.e_recv = QLineEdit(s.receiving_facility)
        self.e_app = QLineEdit(s.receiving_app)
        self.c_proc = QComboBox()
        self.c_proc.addItem("Test (T)", "T")
        self.c_proc.addItem("Produkcija (P)", "P")
        self.c_proc.setCurrentIndex(1 if s.processing == "P" else 0)
        self.c_lang = QComboBox()
        self.c_lang.addItem("Srpski (tekst izveštaja)", "sr")
        self.c_lang.addItem("Engleski (originalni CAP nazivi)", "en")
        self.c_lang.setCurrentIndex(1 if s.language == "en" else 0)
        f.addRow("Ustanova:", self.e_fac)
        f.addRow("Šifra ustanove:", self.e_fac_id)
        f.addRow("Registar (prijem):", self.e_recv)
        f.addRow("Aplikacija registra:", self.e_app)
        f.addRow("Režim:", self.c_proc)
        f.addRow("Jezik pitanja i odgovora:", self.c_lang)
        lay.addWidget(g)

        g2 = QGroupBox("Slučajevi")
        f2 = QFormLayout(g2)
        today = date.today()
        self.d_from = QDateEdit(QDate(*(today.replace(day=1) - timedelta(days=1)).replace(day=1).timetuple()[:3]))
        self.d_to = QDateEdit(QDate(*today.timetuple()[:3]))
        for d in (self.d_from, self.d_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd.MM.yyyy.")
            d.dateChanged.connect(self._count)
        self.c_new = QCheckBox("Samo još neposlati i izmenjeni/dopunjeni posle slanja")
        self.c_new.setChecked(True)
        self.c_new.toggled.connect(self._count)
        self.l_count = QLabel()
        f2.addRow("Finalizovani od:", self.d_from)
        f2.addRow("do:", self.d_to)
        f2.addRow(self.c_new)
        f2.addRow(self.l_count)
        lay.addWidget(g2)

        note = QLabel("Šalju se samo potpisani izveštaji, bez imena pacijenta – samo matični broj iz bolničkog "
                      "sistema (PID-3) i broj slučaja. Povezivanje sa identitetom radi registar. Izmenjeni "
                      "izveštaj se šalje kao ispravka (status C).")
        note.setWordWrap(True)
        theme.set_tone(note, "muted")
        lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.b_export = bb.addButton("Izvezi…", QDialogButtonBox.AcceptRole)
        bb.accepted.connect(self.export)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._count()

    def _ids(self):
        return naaccr.finalized_cases(self.db, self.d_from.date().toString("yyyy-MM-dd"),
                                      self.d_to.date().toString("yyyy-MM-dd"), self.c_new.isChecked())

    @dbguard.guard()
    def _count(self):
        n = len(self._ids())
        self.l_count.setText(f"<b>{n}</b> slučajeva za slanje")
        self.b_export.setEnabled(n > 0)

    def settings(self) -> naaccr.Settings:
        return naaccr.Settings(self.e_fac.text().strip(), self.e_fac_id.text().strip(), self.e_app.text().strip(),
                               self.e_recv.text().strip(), self.c_proc.currentData(), self.c_lang.currentData())

    @dbguard.guard(text=dbguard.AWAY_SAVE)
    def export(self):
        s = self.settings()
        s.save(self.db)
        ids = self._ids()
        batch, sent, skipped = naaccr.build_batch(self.db, ids, self.protocols, s)
        qs = QSettings()
        name = f"registar_{self.d_from.date().toString('yyyyMMdd')}-{self.d_to.date().toString('yyyyMMdd')}.hl7"
        start = str(Path(qs.value("export_dir", str(Path.home()))) / name)
        path, _ = QFileDialog.getSaveFileName(self, "Izvoz za registar", start, "*.hl7")
        if not path:
            return
        try:                             # RG1: the file and the marks „sent” together, or neither
            naaccr.write_export(self.db, path, batch, sent, self.user)
        except storage.Errors:
            QMessageBox.information(self, "Registar za rak", "Baza trenutno nije dostupna. Datoteka nije sačuvana, "
                                    "slučajevi nisu označeni kao poslati. Pokušajte ponovo za nekoliko trenutaka.")
            return
        except OSError as e:
            QMessageBox.warning(self, "Registar za rak", f"Datoteka nije sačuvana: {e}\n\nSlučajevi nisu označeni "
                                                         "kao poslati.")
            return
        qs.setValue("export_dir", str(Path(path).parent))
        msg = f"Izvezeno {len(sent)} slučajeva u {path}."
        if skipped:
            msg += "\n\nPreskočeno:\n" + "\n".join(skipped)
        QMessageBox.information(self, "Registar za rak", msg)
        self.accept()
