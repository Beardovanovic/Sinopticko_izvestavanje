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


def as_v034_orders(db) -> None:
    """Takes out of the open database what v0.38 added for send-outs, as a database of v0.34 (schema 7) has it:
    the six columns of lab_orders, the table of the two lists and the analysis „Spoljna laboratorija”. The orders
    themselves stay (a send-out order would lose its data, so tests call this before they make one)."""
    v034 = ("id, case_id, patient_id, case_number, pathologist, pathologist_user, organ, block, service_id, service,"
            " kind, levels, reserve, lab, status, proposed_by, proposed_name, proposed_at, ordered_by, ordered_name,"
            " ordered_at, printed_at, taken_by, taken_name, taken_at, eta_kind, eta_round, eta_date, eta_time, done_by,"
            " done_name, done_at, closed_by, closed_name, closed_at, reason, rev")
    db.conn.executescript(f"""
        DROP INDEX IF EXISTS idx_lab_orders_status;
        DROP INDEX IF EXISTS idx_lab_orders_case;
        DROP INDEX IF EXISTS idx_lab_orders_number;
        ALTER TABLE lab_orders RENAME TO old_orders;
        CREATE TABLE lab_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER, patient_id TEXT, case_number TEXT NOT NULL,
            pathologist TEXT, pathologist_user TEXT, organ TEXT, block TEXT, service_id INTEGER,
            service TEXT NOT NULL, kind TEXT NOT NULL, levels INTEGER, reserve TEXT, lab TEXT NOT NULL,
            status TEXT NOT NULL, proposed_by TEXT, proposed_name TEXT, proposed_at TEXT, ordered_by TEXT,
            ordered_name TEXT, ordered_at TEXT, printed_at TEXT, taken_by TEXT, taken_name TEXT, taken_at TEXT,
            eta_kind TEXT, eta_round TEXT, eta_date TEXT, eta_time TEXT, done_by TEXT, done_name TEXT, done_at TEXT,
            closed_by TEXT, closed_name TEXT, closed_at TEXT, reason TEXT, rev INTEGER NOT NULL DEFAULT 1
        );
        INSERT INTO lab_orders ({v034}) SELECT {v034} FROM old_orders;
        DROP TABLE old_orders;
        CREATE INDEX idx_lab_orders_status ON lab_orders(status, lab);
        CREATE INDEX idx_lab_orders_case ON lab_orders(case_id);
        CREATE INDEX idx_lab_orders_number ON lab_orders(case_number);
        DROP TABLE IF EXISTS lab_sendout_lists;
        DELETE FROM lab_services WHERE kind = 'sendout';
    """)
    db.conn.commit()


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
    lab_case() returns (new_case()); set win.case = None for „nothing can be ordered now”.

    For the results of the laboratory in the report (v0.38) it has what the strip asks of the real window: the
    answers and the status of the open case, report_editable(), set_case_section(), report_text() and
    add_addendum(), case_addenda(); win.read_only = True stands for a case a colleague holds, win.addenda collects the
    texts add_addendum() was called with and win.addendum_answers its answers."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QLineEdit, QMainWindow

    class FakeWindow(QMainWindow):
        def lab_case(self):
            return self.case

        def can(self, action: str) -> bool:
            return self.user is None or self.user.can(action)

        def report_editable(self) -> bool:
            return self.status != "final" and not self.read_only and self.can("edit")

        def set_case_section(self, key: str, value, dirty: bool = True) -> None:
            if value:
                self.answers[key] = value
            else:
                self.answers.pop(key, None)
            self.dirty = self.dirty or dirty

        def report_text(self) -> str:
            from sinoptik import case_sections
            return "\n".join(["IZVEŠTAJ", *case_sections.lines(self.answers), *self.addenda])

        def add_addendum(self, *, text: str = "", answers: dict | None = None) -> bool:
            self.addenda.append(text)
            self.addendum_answers.append(answers)
            return True

        def case_addenda(self) -> list[dict]:
            return [{"text": t, "answers": a} for t, a in zip(self.addenda, self.addendum_answers)]

    w = FakeWindow()
    w.db, w.user, w.case = db, user, case
    w.answers, w.status, w.read_only, w.dirty, w.addenda, w.addendum_answers = {}, "draft", False, False, [], []
    w.settings = QSettings(str(Path(folder) / "sinoptik_fake.ini"), QSettings.IniFormat)
    w.f_case = QLineEdit((case or {}).get("case_number", ""))
    return w
