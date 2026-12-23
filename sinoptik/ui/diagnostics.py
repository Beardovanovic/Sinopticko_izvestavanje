"""Podešavanja → Provera i dijagnostika: shared-folder check + diagnostics report (v0.26)."""
from __future__ import annotations

from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QProgressDialog,
                               QVBoxLayout)

from .. import netcheck
from . import theme


def run_check(db, backups, parent=None, settings=None) -> netcheck.Report:
    pd = QProgressDialog("Provera foldera baze…", None, 0, 50, parent)
    pd.setWindowTitle("Provera i dijagnostika")
    pd.setMinimumDuration(0)

    def progress(n, total):
        pd.setValue(min(n, 50))
        QApplication.processEvents()

    try:
        report = netcheck.run(db.path.parent, rounds=50, progress=progress, db=db, backups=backups)
        pd.setLabelText("Provera štampača laboratorija…")
        QApplication.processEvents()
        try:                                         # one line per laboratory printer (v0.40.1)
            from .lab_orders import printer_diagnostics
            report.info += printer_diagnostics(db, settings)
        except Exception as e:  # noqa: BLE001 - the check of the printers never spoils the report
            report.info.append(("Štampači laboratorija", f"greška: {e}"))
        return report
    finally:
        pd.close()


class DiagnosticsDialog(QDialog):
    def __init__(self, report: netcheck.Report, parent=None):
        super().__init__(parent)
        self.report = report
        self.setWindowTitle("Provera i dijagnostika")
        self.resize(760, 560)
        lay = QVBoxLayout(self)
        state = report.state                         # TH2: a state this window does not know reads as a warning
        head = QLabel({netcheck.OK: "Sve provere su prošle.",
                       netcheck.FAIL: "Folder baze nije bezbedan za zajednički rad – pogledajte greške."}.get(
                           state, "Rad je moguć, ali pogledajte upozorenja."))
        theme.set_tone(head, {netcheck.OK: "ok", netcheck.FAIL: "alarm"}.get(state, "warn"))
        head.setStyleSheet("font-weight:bold")
        lay.addWidget(head)
        txt = QPlainTextEdit(report.text())
        txt.setReadOnly(True)
        txt.setFont(QFont("Consolas", 9))
        lay.addWidget(txt)
        note = QLabel("Izveštaj ne sadrži podatke o pacijentima – može se priložiti uz prijavu problema.")
        theme.set_tone(note, "muted")
        lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.addButton("Kopiraj", QDialogButtonBox.ActionRole).clicked.connect(
            lambda: QGuiApplication.clipboard().setText(report.text()))
        self.b_save = bb.addButton("Sačuvaj", QDialogButtonBox.ActionRole)
        self.b_save.clicked.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _save(self):
        p = netcheck.save(self.report)
        self.b_save.setText("Sačuvano")
        self.b_save.setToolTip(str(p))
        self.b_save.setEnabled(False)
