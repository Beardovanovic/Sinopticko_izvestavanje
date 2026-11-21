"""Sinoptik – synoptic reporting for tumour pathology (CAP-based, Serbian)."""
import sys
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QStandardPaths
from PySide6.QtWidgets import QApplication, QMessageBox

from sinoptik.backup import BackupError, BackupManager
from sinoptik.db import CaseDB
from sinoptik.engine import load_all
from sinoptik.ui.main_window import MainWindow

STYLE = """
QWidget { font-size: 10pt; }
QGroupBox { font-weight: bold; color: #1f3a5f; border: 1px solid #c8d3e0; border-radius: 6px;
            margin-top: 14px; padding-top: 8px; background: #fbfcfe; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
QFrame#item { border-left: 3px solid transparent; border-radius: 3px; }
QFrame#item[missing="true"] { border-left: 3px solid #e67e22; background: #fff8f0; }
QLabel#itemTitle { font-weight: 600; color: #222; }
QLabel#subHeader { font-weight: 600; color: #1f3a5f; border-bottom: 1px solid #c8d3e0; }
QLabel#itemTitle[excluded="true"] { color: #9aa3ad; text-decoration: line-through; }
QCheckBox#inReport { color: #6b7785; font-size: 9pt; }
QLabel#hint { color: #6b7785; font-size: 9pt; font-style: italic; }
QLabel#suggestion { color: #1e6b3a; }
QToolButton#noteButton { color: #2a5d9f; font-size: 9pt; }
QToolButton#noteButton:hover { text-decoration: underline; }
QWidget#notePanel QTextBrowser { background: #f7f9fc; border: 1px solid #c8d3e0; border-radius: 4px; padding: 6px; }
QLabel#suggestion[conflict="true"] { color: #b9530b; }
QLabel#checkWarning { color: #b9530b; }
QLabel#stagingNote { color: #1e7b34; font-size: 9pt; }
QLabel#whoNote { color: #1f5fbf; font-size: 9pt; }
QLabel#banner { background: #e8f4ea; color: #1e6b3a; padding: 6px; border-radius: 4px; }
QListWidget::item { padding: 4px; }
"""


def resource_dir() -> Path:
    # PyInstaller unpacks bundled data to sys._MEIPASS
    return Path(getattr(sys, "_MEIPASS", Path(__file__).parent))


def data_dir() -> Path:
    return Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation))


def scheduled_backup() -> int:
    """Sinoptik.exe --backup  (Windows scheduled task, e.g. daily at 02:00 on the PC that holds the database):
    makes a verified backup and the weekly readable export, without opening a window."""
    app = QCoreApplication(sys.argv)
    app.setApplicationName("Sinoptik")
    app.setOrganizationName("IOV")
    d = data_dir()
    db = CaseDB(d / "sinoptik.db", load_all(resource_dir() / "protocols"), d)
    bm = BackupManager(db)
    try:
        rec = bm.run("scheduled")
        bm.export_reports()
        print(f"OK {rec['file']} ({rec['cases']} slučajeva)")
        return 0
    except BackupError as e:
        print(f"GREŠKA: {e}", file=sys.stderr)
        return 2


def main():
    if "--backup" in sys.argv:
        return scheduled_backup()
    app = QApplication(sys.argv)
    app.setApplicationName("Sinoptik")
    app.setOrganizationName("IOV")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)

    ddir = data_dir()
    try:
        protocols = load_all(resource_dir() / "protocols")
        user_protocols = ddir / "protocols"          # optional local additions/overrides
        if user_protocols.is_dir():
            protocols.update(load_all(user_protocols))
    except Exception as e:  # noqa: BLE001
        QMessageBox.critical(None, "Greška u protokolu", str(e))
        return 1

    try:
        db = CaseDB(ddir / "sinoptik.db", protocols, ddir)
    except Exception as e:  # noqa: BLE001
        QMessageBox.critical(None, "Greška u bazi slučajeva", str(e))
        return 1
    from sinoptik.ui.auth_dialogs import sign_in
    user = sign_in(db.users, db)
    if user is None:
        return 0
    win = MainWindow(protocols, db, user, BackupManager(db))
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
