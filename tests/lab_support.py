"""Shared helpers of the laboratory tests (v0.34). There are no tests in this file.

A database with an account of every level is slow to make (every password is hashed), so a test file makes it
once (template) and each test works on its own copy of that file (fresh):

    @pytest.fixture(scope="module")
    def base(protocols, tmp_path_factory):
        return S.template(tmp_path_factory.mktemp("lab") / "base.db", protocols)

    @pytest.fixture
    def lab(base, protocols, tmp_path):
        return S.fresh(base, tmp_path, protocols)          # (db, users by username)
"""
import os
import shutil
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik.db import CaseDB, organ_name  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "lozinka-1234"
# username, full name, level, laboratory. Doctors have the title „dr”, so user.display is „dr Petar Petrović”;
# a technician's display is the plain name.
ACCOUNTS = (
    ("admin", "Ana Admin", "admin", None),
    ("pat", "Petar Petrović", "pathologist", None),
    ("pat2", "Jelena Jovanović", "pathologist", None),
    ("rez", "Rade Rezident", "resident", None),
    ("imu", "Mara Marković", "technician", "imuno"),
    ("his", "Hana Histić", "technician", "histo"),
    ("oba", "Olga Obe", "technician", "both"),
)
ANTIBODIES = ("ER", "PR", "HER2", "Ki-67", "CD3", "CD10", "CD20", "CD56", "CK7", "CK20", "TTF-1", "p40", "p63",
              "S100", "SOX10", "DOG1")
IHC = ("imuno", "Imunohistohemija")
LEVELS = ("histo", "Dodatno sečenje – n nivoa (dubine na po 50 µm)")
RESERVE = ("histo", "Doneti rezervu nnnn/yy na uvid")
BLOCK_VIEW = "Kalup(i) na uvid"                 # offered by both laboratories: ("imuno", BLOCK_VIEW), ("histo", …)


def template(path, protocols) -> Path:
    """Makes the database file `path` with the accounts of ACCOUNTS and closes it."""
    db = CaseDB(path, protocols)
    for name, full, role, lab in ACCOUNTS:
        db.users.create(name, full, role, PASSWORD, title="" if role == "technician" else "dr", must_change=False,
                        lab=lab)
    db.conn.close()
    return Path(path)


def fresh(template_path, folder, protocols, name: str = "lab.db"):
    """A copy of the template in `folder`, opened: (db, {username: User})."""
    path = Path(folder) / name
    shutil.copy(template_path, path)
    db = CaseDB(path, protocols)
    return db, {n: db.users.get(n) for n, *_ in ACCOUNTS}


def services(db) -> dict:
    """{(laboratory, name): id} of the analyses on offer."""
    return {(s["lab"], s["name"]): s["id"] for s in db.lab.services()}


def antibodies(db) -> dict:
    """{name: id} of the antibodies on the list."""
    return {a["name"]: a["id"] for a in db.lab.antibodies()}


def add_antibodies(db, user, names=ANTIBODIES) -> dict:
    """Puts the names on the list of antibodies (as an Imunolab technician or the administrator): {name: id}."""
    db.lab.add_antibody_names(list(names), user)
    return antibodies(db)


def new_case(db, user, number: str = "1234/26", patient: str = "0012345", assigned: str | None = "pat",
             protocol=None, status: str = "draft") -> dict:
    """Saves a case and returns what an order takes from it – the dictionary MainWindow.lab_case() gives:
    case_id, case_number, patient_id, organ, pathologist, pathologist_user."""
    protocol = protocol or db.protocols["breast_invasive_res"]
    who = db.users.get(assigned) if assigned else None
    case_id = db.save(None, {"case_number": number, "patient_id": patient, "assigned_to": assigned,
                             "pathologist": who.display if who else ""}, protocol, {}, "tekst", status, user=user)
    return {"case_id": case_id, "case_number": number, "patient_id": patient, "organ": organ_name(protocol),
            "pathologist": who.display if who else "", "pathologist_user": assigned}


def order(db, user, service=IHC, case: dict | None = None, **fields) -> int:
    """Sends an order for the analysis `service` = (laboratory, name) – a proposal when the user is a resident.
    case: new_case(); without it the order belongs to no case in the database (case 77/26, pathologist `pat`).
    fields: block, antibodies (ids), levels, reserve, and anything else Lab.create() takes."""
    case = case or {"case_id": None, "case_number": "77/26", "patient_id": "0099", "organ": "Dojka",
                    "pathologist": "dr Petar Petrović", "pathologist_user": "pat"}
    fields.setdefault("proposed", not user.can("lab_order"))
    return db.lab.create(service_id=services(db)[service], user=user, **case, **fields)


def close_window(w) -> None:
    """Closes a MainWindow without the question about unsaved changes and takes its activity filter off the
    application, so that the windows of earlier tests do not slow down the later ones."""
    from PySide6.QtWidgets import QApplication
    from sinoptik.ui.main_window import _ActivityFilter
    w.dirty = False
    w.close()
    for f in w.findChildren(_ActivityFilter):
        QApplication.instance().removeEventFilter(f)


def pdf_printer(path):
    """A QPrinter that writes a PDF file – what print_html() and print_order() take instead of a real printer."""
    from PySide6.QtPrintSupport import QPrinter
    p = QPrinter()
    p.setOutputFormat(QPrinter.PdfFormat)
    p.setOutputFileName(str(path))
    return p


def fake_window(db, user, folder, case: dict | None = None):
    """A light stand-in for the reporting window (MainWindow) for LabOrderPanel, LabOverviewDialog and LabDesk:
    they use win.db, win.user, win.settings, win.f_case, win.statusBar() and win.lab_case(). `case` is what
    lab_case() returns (new_case()); set win.case = None for „nothing can be ordered now”."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QLineEdit, QMainWindow

    class FakeWindow(QMainWindow):
        def lab_case(self):
            return self.case

    w = FakeWindow()
    w.db, w.user, w.case = db, user, case
    w.settings = QSettings(str(Path(folder) / "sinoptik_fake.ini"), QSettings.IniFormat)
    w.f_case = QLineEdit((case or {}).get("case_number", ""))
    return w
