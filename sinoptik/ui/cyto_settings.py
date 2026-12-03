"""Podešavanja → Citologija… (Administrator): the two shared cytology settings, both off by default.

Bojan, 2 Dec 2026: the cytology reports print no risk of malignancy and no MKB-10 code. The values stay in the
program (sinoptik/cyto.py and protocols/cy_*.json) and an Administrator can turn them back on here for every PC,
without a new version. Another PC sees the change at its next start.
"""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QLabel, QVBoxLayout

from .. import cyto


class CytologySettingsDialog(QDialog):
    def __init__(self, db, protocols: dict | None = None, parent=None):
        super().__init__(parent)
        self.db, self.protocols = db, protocols
        self.setWindowTitle("Citologija – podešavanja")
        lay = QVBoxLayout(self)
        info = QLabel("Važi za sve računare; drugi računari vide promenu pri sledećem pokretanju programa.")
        info.setWordWrap(True)
        lay.addWidget(info)
        self.boxes = {}
        for key, text in ((cyto.ROM_KEY, "Prikaži rizik maligniteta i preporuku u citološkim nalazima"),
                          (cyto.ICD10_KEY, "Predloži i štampaj MKB-10 / SNOMED CT šifre u citološkim nalazima")):
            box = QCheckBox(text)
            box.setChecked((db.setting(key, "0") or "0") == "1")
            box.toggled.connect(lambda on, k=key: cyto.set_enabled(self.db, k, on, self.protocols))
            lay.addWidget(box)
            self.boxes[key] = box
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        lay.addWidget(buttons)
