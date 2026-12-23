"""Podešavanja → Citologija – rizik maligniteta i MKB-10… (Administrator): the two shared cytology settings, both
off by default.

Bojan, 2 Dec 2026: the cytology reports print no risk of malignancy and no MKB-10 code. The values stay in the
program (sinoptik/cyto.py and protocols/cy_*.json) and an Administrator can turn them back on here for every PC,
without a new version. Another PC sees the change at its next start.

Code review CY1 (fix group 2): the dialog is reached from the Administrator's settings menu, a change is written
only with „Sačuvaj” (Cancel leaves both as they were), with the user and one line of the audit trail. Coordinator's
decision 2: the switches affect only reports signed afterwards – a signed report is always shown, copied and
exported as it was signed (decision 1, C38).
"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QLabel, QMessageBox, QVBoxLayout

from .. import audit_store, cyto, storage

MENU_TEXT = "Citologija – rizik maligniteta i MKB-10…"
AUDIT_ACTION = "podešavanje citologije"
TEXTS = {cyto.ROM_KEY: "Prikaži rizik maligniteta i preporuku u citološkim nalazima",
         cyto.ICD10_KEY: "Predloži i štampaj MKB-10 šifre u citološkim nalazima"}
INFO = ("Oba podešavanja su podrazumevano isključena. Važe za sve računare (drugi računari vide promenu pri "
        "sledećem pokretanju programa) i samo za izveštaje potpisane od tada: već potpisani izveštaji ostaju "
        "onakvi kakvi su potpisani.")


class CytologySettingsDialog(QDialog):
    def __init__(self, db, protocols: dict | None = None, parent=None, user=None):
        super().__init__(parent)
        self.db, self.protocols, self.user = db, protocols, user
        self.setWindowTitle("Citologija – podešavanja")
        lay = QVBoxLayout(self)
        info = QLabel(INFO)
        info.setWordWrap(True)
        lay.addWidget(info)
        self.boxes: dict[str, QCheckBox] = {}
        self.before: dict[str, bool] = {}
        for key, text in TEXTS.items():
            box = QCheckBox(text)
            self.before[key] = (db.setting(key, "0") or "0") == "1"
            box.setChecked(self.before[key])
            lay.addWidget(box)
            self.boxes[key] = box
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def changes(self) -> dict[str, bool]:
        return {k: b.isChecked() for k, b in self.boxes.items() if b.isChecked() != self.before[k]}

    def save(self) -> None:
        try:
            save_settings(self.db, self.changes(), self.user, self.protocols)
        except (storage.StorageError, *storage.Errors) as e:
            QMessageBox.warning(self, "Citologija", f"Podešavanje nije sačuvano ({e}).")
            return
        self.accept()


def save_settings(db, changes: dict[str, bool], user=None, protocols: dict | None = None) -> None:
    """Writes the changed switches with one audit line each (who, when, on or off), then applies them here."""
    if not changes:
        return
    uname = getattr(user, "username", None)
    now = datetime.now().isoformat(timespec="seconds")
    with db.conn:
        for key, on in changes.items():
            if key not in cyto.ENABLED:
                raise KeyError(key)
            db.conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, "1" if on else "0"))
            line = f"{TEXTS[key]}: {'uključeno' if on else 'isključeno'}"
            db.conn.execute("INSERT INTO audit (case_id, at, action, snapshot, user, reason) VALUES (?,?,?,?,?,?)",
                            (0, now, AUDIT_ACTION, audit_store.pack(line), uname, line))
    cyto.load_settings(db, protocols)


def show(win) -> None:
    """The entry of the Administrator's settings menu."""
    if not win._settings_allowed():
        return
    d = CytologySettingsDialog(win.db, win.protocols, win, user=win.user)
    if d.exec() and d.changes():
        win.update_preview()
        win.statusBar().showMessage("Podešavanje citologije je sačuvano; važi za izveštaje potpisane od sada.", 8000)
