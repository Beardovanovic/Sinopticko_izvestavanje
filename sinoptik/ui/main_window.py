"""Main application window."""
from __future__ import annotations

import copy
import re
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSettings, Qt, QThreadPool, QTimer
from PySide6.QtGui import QAction, QActionGroup, QFont, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QApplication, QCheckBox, QCompleter, QInputDialog, QMenu, QToolButton,
    QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
    QTabWidget, QToolBar, QVBoxLayout, QWidget,
)

from datetime import datetime

from .. import __version__, export, storage
from ..auth import (AUTO_LOCK_MINUTES, ui_visible, REOPEN_DAYS, UNASSIGNED, UNASSIGNED_LABEL, AuthError, User, may_reopen,
                    opens_case, prepared_line, reopen_deadline, sees_case,
                    signature_line)
from ..backup import BackupError, BackupManager
from ..db import CaseDB, ConflictError, NumberTaken, compose_report, organ_name
from ..calculators import EXT_KEY
from ..engine import CATEGORY_ORDER, EXCLUDED_KEY, Protocol
from .form import ProtocolForm
from .labels import open_label_dialog
from . import casecode as casecode_ui
from . import appfilter
from . import dbguard
from . import theme
from .notes import NotePanel
from .photos import PhotoPanel
from .. import photos as photo_files
from .slides import IndexJob, SlidePanel, UnassignedDialog, ask_reassign, _IndexSignals
from .. import slides as slide_files
from .. import frozen as frozen_pairs
from .. import lab as lab_register
from .. import case_sections, casenum
from . import lockguard
from .auth_dialogs import (LOCK_CLOSE_REFUSED, BackupDialog, ChangePasswordDialog, LoginDialog, UsersDialog,
                           confirm_password)
from .lab_orders import LabOrderPanel
from .wrap_toolbar import WrapToolBar
from .lab_results import IhcSection, ihc_ready
from .. import ihc as IHC
from . import wording as wording_ui
from . import phrases as phrases_ui
from . import dictation_learning as dictation_ui
from . import organ_check as organ_ui
from . import fragments as fragments_ui
from . import live as live_ui
from . import photo_duty
from .. import workplace
from . import update_ui
from .. import communications as comm
from . import communications as comm_ui
from . import worklists as wl_ui
from . import cyto_histo as ch_ui
from . import et_agreement as et_ui
from . import reminders as rem_ui
from . import spell as spell_ui
from . import raniji_nalazi as prior_ui
from . import template_versions as tv_ui
from . import amendments as amend_ui
from . import konzilijum as konz_ui
from . import second_look as sl_ui
from . import teaching as teach_ui
from . import logbook as logbook_ui
from . import server_setup as server_ui
from . import nonconformance as nc_ui
from . import fixation as fix_ui
from . import cyto_settings as cyto_settings_ui

STATUS_LABEL = {"draft": "nacrt", "final": "finalizovan"}
DRAFT_MARK = "NACRT – izveštaj nije potpisan"     # code review C60: as on the drafts of the imaging windows
SEARCH_PAUSE_MS = 300          # the case list is read again this long after the last key typed in its search


DICTATION_BUSY = ("Diktat je u toku (snimanje, prepis ili reprodukcija). Sačekajte da se završi ili ga zaustavite, "
                  "pa onda sačuvajte ili potpišite izveštaj.")


def dictation_busy(win, quiet: bool = False) -> bool:
    """C62: „Sačuvaj” and „Finalizuj” wait while a dictation of the form records or transcribes (otherwise the fast
    draft text would be saved or signed and the accurate one land in the case afterwards)."""
    form = getattr(win, "form", None)
    try:
        busy = bool(form is not None and form.busy())
        if busy and quiet:                     # the quiet save (lock screen, update): the dictation stops, the text so
            for bar in form.dictation_bars():  # far stays and is saved, rather than the draft being kept unsaved
                if bar.busy():
                    bar.abort()
            busy = form.busy()
    except RuntimeError:                       # a form that is being replaced
        busy = False
    if busy and not quiet:
        QMessageBox.information(win, "Diktat", DICTATION_BUSY)
    return busy


def _log_error(what: str) -> None:
    """An unexpected error of a check or a record around the signature, with its traceback, in the program's log."""
    import traceback
    from .. import opening
    opening.log(f"GREŠKA ({what}): " + traceback.format_exc()[-1500:])


def _advisory(win, what: str, check) -> bool:
    """SC1 (decision 6): a check documented as advisory never blocks the signature, not even by its own error."""
    try:
        return check(win)
    except Exception:  # noqa: BLE001 - logged; an advisory check never stops the sign-out
        _log_error(f"provera pre potpisa: {what}")
        return True


def _required(win, what: str, check) -> bool:
    """SC1: a required choice stays strict – its own error stops the signature with a message."""
    try:
        return check(win)
    except Exception:  # noqa: BLE001 - logged and shown; the user tries again
        _log_error(f"obavezna provera pre potpisa: {what}")
        QMessageBox.warning(win, "Finalizacija", f"Provera „{what}” nije uspela, izveštaj nije potpisan. Pokušajte "
                            "ponovo; ako se ponovi, javite administratoru (detalji su u dnevniku programa).")
        return False


def _local_hm(utc_iso: str | None) -> str:
    if not utc_iso:
        return "?"
    from datetime import timezone
    try:
        return datetime.fromisoformat(utc_iso).replace(tzinfo=timezone.utc).astimezone().strftime("%H:%M")
    except ValueError:
        return utc_iso[11:16]


class _BannerProxy:
    """The banner label plus its takeover button live in one row; show/hide affects the whole row."""

    def __init__(self, label, box):
        self._label, self._box = label, box

    def setText(self, text):
        self._label.setText(text)

    def set_warning(self, on: bool):
        if bool(self._label.property("warn")) != on:
            self._label.setProperty("warn", on)
            self._label.style().unpolish(self._label)
            self._label.style().polish(self._label)

    def text(self):
        return self._label.text()

    def show(self):
        self._box.show()

    def hide(self):
        self._box.hide()

    def isVisible(self):
        return self._box.isVisible()

    def isHidden(self):
        return self._box.isHidden()


class _ActivityFilter(QObject):
    """Records the time of the last keyboard / mouse activity anywhere in the program (for auto-lock)."""
    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.Wheel):
            self.window.last_activity = datetime.now()
        return False


def tidy_separators(actions) -> None:
    """No separator at the start or the end, and never two in a row, once some options are hidden (v0.45)."""
    seen_item, pending = False, None
    for a in actions:
        if a.isSeparator():
            a.setVisible(False)
            if seen_item:
                pending = a
        elif a.isVisible():
            if pending is not None:
                pending.setVisible(True)
                pending = None
            seen_item = True


class MainWindow(QMainWindow):
    def __init__(self, protocols: dict[str, Protocol], db: CaseDB, user: User | None = None,
                 backups: BackupManager | None = None, config=None):
        super().__init__()
        self.config = config              # storage.Config (None in tests)
        self.lock_holder: dict | None = None   # another user's lock on the open case → read-only
        self.has_lock = False
        self.protocols = protocols
        self.db = db
        self.user = user
        self.backups = backups or BackupManager(db)
        self.case_row: dict = {}
        self.last_activity = datetime.now()
        self._locked = False
        self.settings = QSettings("IOV", "Sinoptik")
        self.case_id: int | None = None
        self.status = "draft"
        self.answers: dict = {}
        self.dirty = False
        self.form: ProtocolForm | None = None
        self._spare_forms: list[ProtocolForm] = []    # finding 5: forms put away for a later case of their protocol
        # v0.43: the laboratory technician – opened from the board, only the Makroskopski opis of the case
        self.grossing = user is not None and user.can("gross_only")

        self.setWindowTitle("BRPIS – Patološki informacioni sistem")
        self.resize(1500, 900)
        self._load_sources()                          # v0.66: the photo and slide folders of the department
        self._build_toolbar()
        self._build_ui()
        from . import archive as archive_ui            # the case list's right-click „Kalupi i pločice u arhivi…”
        archive_ui.install_case_menu(self)
        self.refresh_case_list()
        self.apply_role()
        self.new_case(ask=False)
        self._build_status_widgets()
        if self.user is not None:
            self._activity_filter = _ActivityFilter(self)
            appfilter.install(self._activity_filter, appfilter.ACTIVITY)   # one filter for the program
            self._lock_timer = QTimer(self, interval=30_000)
            self._lock_timer.timeout.connect(self._check_idle)
            self._lock_timer.start()
            QTimer.singleShot(1500, self, self.auto_backup)
        # shared database: keep the edit lock alive and show other people's new cases
        self._heartbeat_timer = QTimer(self, interval=60_000)
        self._heartbeat_timer.timeout.connect(self._heartbeat)
        self._heartbeat_timer.start()
        # v0.52: every 15 s (Administrator setting) what changed in the shared database is redrawn
        self.live = live_ui.attach(self)
        # v0.63: the case open at the grossing table, and the department database for the photo index
        from .gross_activity import GrossActivity
        self.gross_activity = GrossActivity(self)
        photo_files.use_shared_db(db)
        # a USB scanner in keyboard mode reading a case code opens the case (v0.42)
        self.scan_filter = casecode_ui.ensure_scan_filter()      # one for the program, opens in the active window

    # ------------------------------------------------------------------ UI
    def _build_toolbar(self):
        tb = WrapToolBar("Glavna")                # wraps onto a second row instead of » (Bojan 10 Dec)
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.addToolBar(tb)

        def act(text, slot, shortcut=None):
            a = QAction(text, self)
            a.triggered.connect(slot)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
                a.setToolTip(f"{text} ({shortcut})")
            tb.addAction(a)
            return a

        self.a_new = act("Novi slučaj", lambda: self.new_case(), "Ctrl+N")
        self.a_save = act("Sačuvaj", lambda: self.save("draft"), "Ctrl+S")
        self.a_final = act("Finalizuj", self.finalize, "Ctrl+Shift+F")
        self.a_reopen = act("Izmeni izveštaj", self.reopen)
        self.a_reopen.setToolTip("Izmenjeni izveštaj: potpisana verzija se čuva, nova verzija se ponovo potpisuje "
                                 "uz navedeni razlog")
        self.a_addendum = act("Dodatak", self.add_addendum)
        self.a_addendum.setToolTip("Dodatak potpisanom izveštaju (naknadni nalazi); izveštaj ostaje nepromenjen")
        self.a_comm = act(comm.BUTTON, lambda: comm_ui.record(self))      # „Saopšteno”: who was told the result
        self.a_comm.setToolTip(comm.BUTTON_TIP)
        self.a_hold = act(wl_ui.ACTION, lambda: wl_ui.toggle_hold(self))     # „Na čekanju” (worklists.py)
        self.a_hold.setToolTip(wl_ui.ACTION_TIP)
        self.a_history = act("Istorija", self.show_history)
        self.a_search = act("Pretraga", self.show_search, "Ctrl+F")
        self.a_suggest = act("Primeni sve predloge", self.apply_suggestions, "Ctrl+Shift+P")
        menu = QMenu(self)
        self.a_incl_all = menu.addAction("Uključi sve parametre u izveštaj", self.include_all)
        menu.addSeparator()
        menu.addAction("Sačuvaj trenutni izbor kao podrazumevani za ovaj protokol", self.save_default_selection)
        menu.addAction("Vrati podrazumevani izbor (sve uključeno)", self.reset_default_selection)
        menu.addSeparator()
        ext = menu.addMenu("Prošireni TNM (L, V, Pn, G, R …)")
        ext.setToolTipsVisible(True)
        self.ext_group = QActionGroup(self)
        self.ext_actions = {}
        for key, label, tip in (
                ("compact", "Spojeni zapis (podrazumevano):  pT4bN2aM1cL1V1Pn1G3R0Bd3pMMR",
                 "Sve spojeno, bez razmaka"),
                ("uicc", "UICC zapis sa razmacima:  pT4bN2aM1c L1 V1 Pn1 G3 R0 | Bd3 pMMR",
                 "Deskriptori UICC TNM odvojeni razmakom, zatim faktori specifični za organ"),
                (None, "Isključen", "Samo standardni pTNM red")):
            a = ext.addAction(label, lambda k=key: self.set_ext_tnm(k))
            a.setCheckable(True)
            a.setToolTip(tip)
            self.ext_group.addAction(a)
            self.ext_actions[key] = a
        self.ext_actions["compact"].setChecked(True)
        self.report_btn = QToolButton(text="Prikaz u izveštaju ▾")
        self.report_btn.setMenu(menu)
        self.report_btn.setPopupMode(QToolButton.InstantPopup)
        self.a_report_btn = tb.addWidget(self.report_btn)
        tb.addSeparator()
        self.a_copy =act("Kopiraj izveštaj", self.copy_report, "Ctrl+Shift+C")
        xmenu = QMenu(self)
        xmenu.addAction("JSON…", self.export_json)
        xmenu.addAction("HL7 (ORU^R01)…", self.export_hl7)
        xmenu.addSeparator()
        self.a_naaccr = xmenu.addAction("Registar za rak – ovaj slučaj (NAACCR)…", self.export_naaccr)
        self.a_registry = xmenu.addAction("Registar za rak – period (NAACCR)…", self.show_registry)
        xbtn = QToolButton(text="Izvoz ▾")
        xbtn.setMenu(xmenu)
        xbtn.setPopupMode(QToolButton.InstantPopup)
        self.a_export = tb.addWidget(xbtn)
        tb.addSeparator()
        self.a_delete = act("Obriši slučaj", self.delete_case)
        self.a_labels = act("Nalepnice", lambda: open_label_dialog(self, self._case_number_text().strip()))  # v0.37
        pmenu = QMenu(self)                                       # v0.42: case code (QR + bar code) on paper
        self.a_slip = pmenu.addAction("Štampaj kod slučaja…", lambda: casecode_ui.print_slip_dialog(self))
        self.a_tag = pmenu.addAction("Štampaj oznaku za fotografiju…",           # v0.63: beside the specimen
                                     lambda: casecode_ui.print_photo_tag_dialog(self))
        pbtn = self.print_btn = QToolButton(text="Štampa ▾")       # v0.44: tooltip by level in apply_role
        pbtn.setMenu(pmenu)
        pbtn.setPopupMode(QToolButton.InstantPopup)
        self.a_print = tb.addWidget(pbtn)
        tb.addSeparator()
        imenu = QMenu(self)
        imenu.addAction("Fotografije…", lambda: self.show_indexing(0))
        imenu.addAction("Sken…", lambda: self.show_indexing(1))
        imenu.addAction("Predlozi fotografija…", self.show_photo_suggestions)   # v0.63
        self.a_scanner_board = imenu.addAction("Narudžbenice za skener…", self.show_scanner_board)   # v0.62
        ibtn = QToolButton(text="Fotografije/Sken ▾")
        ibtn.setToolTip("Koliko je fotografija i skeniranih preparata indeksirano; ponovno indeksiranje")
        ibtn.setMenu(imenu)
        ibtn.setPopupMode(QToolButton.InstantPopup)
        self.a_index = tb.addWidget(ibtn)
        # v0.63 (Bojan 29 Nov): „Fotografije bez slučaja: N” where the photos must be given to cases
        self.duty_counter = photo_duty.DutyCounter(self.db, lambda: self.user, self._photo_root, self)
        self.duty_counter.action = tb.addWidget(self.duty_counter)
        self.duty_counter.action.setVisible(False)
        # laboratory orders (v0.34): the doctor's own orders; the administrator also gets the board and the register
        lmenu = self.lab_menu = QMenu(self)
        lmenu.addAction("Narudžbenice…", self.show_lab_orders)
        self.a_lab_board = lmenu.addAction("Tabla laboratorije…", self.show_lab_board)
        self.a_lab_registry = lmenu.addAction("Evidencija laboratorije (Excel)…", self.show_lab_registry)
        self.a_imaging_board = lmenu.addAction("Biopsije iz Centra za imidžing…", self.show_imaging_board)
        self.a_rfzo = lmenu.addAction("RFZO usluge…", self.show_rfzo)              # RFZO 4a: code sheet for BIRPIS
        self.a_lot_checks = lmenu.addAction("Verifikacija lotova…", self.show_lot_checks)    # L2: confirm
        self.lab_btn = QToolButton(text="Laboratorija")
        self.lab_btn.setToolTip("Narudžbenice za dodatnu obradu materijala i njihovo stanje u laboratoriji.\n"
                                "Broj u zagradi: predlozi lekara na specijalizaciji koji čekaju vašu potvrdu.")
        self.lab_btn.clicked.connect(lambda: self.lab_btn.menu() is None and self.show_lab_orders())
        self.a_lab = tb.addWidget(self.lab_btn)
        self.a_imaging = act("Imidžing…", self.show_imaging)    # the administrator: Centar za imidžing dijagnostiku
        self.a_imaging.setToolTip("Centar za imidžing dijagnostiku: BI-RADS izveštaji radiologa")
        self.a_nuclear = act("Nuklearna medicina…", self.show_nuclear)     # NM-2: the administrator
        self.a_nuclear.setToolTip("Nuklearna medicina: ultrazvuk štitaste žlezde (EU-TIRADS, ACR TI-RADS)")
        self.a_gyn = act("Ginekologija…", self.show_gynecology)       # v0.151.0: the administrator
        self.a_gyn.setToolTip("Ginekologija: O-RADS ultrazvuk jajnika i adneksa, šema materice, jajovoda i jajnika")
        self.sep_settings = tb.addSeparator()
        smenu = self.settings_menu = QMenu(self)
        smenu.addAction("Folder sa CAP protokolima (.docx)…", self.choose_cap_folder)
        smenu.addAction("Rezervne kopije…", self.show_backups)
        smenu.addAction("Folderi fotografija…", self.choose_photo_folder)       # v0.66: several folders
        smenu.addAction("Folderi preparata…", self.choose_slide_folder)
        smenu.addAction("Program za preparate (SlideViewer)…", self.choose_slide_viewer)
        smenu.addAction("Nerazvrstani preparati…", self.show_unassigned_slides)
        smenu.addAction("Štampači laboratorija…", self.show_lab_printers)
        smenu.addAction("Položaj koda na A4…", lambda: casecode_ui.show_position_dialog(self))   # v0.42
        smenu.addAction("Veličina oznake za fotografiju…", lambda: casecode_ui.show_tag_module_dialog(self))  # v0.63
        smenu.addAction("Saopštenja nalaza…", lambda: comm_ui.show_admin(self))   # who was told a result (Excel)
        smenu.addAction(wl_ui.SETTINGS_ACTION, lambda: wl_ui.show_reasons(self))  # reasons of „Na čekanju”
        smenu.addAction("Ex tempore – saglasnost…", lambda: et_ui.show_admin(self))   # 1b: counts, Excel
        smenu.addAction("Citologija – histologija…", lambda: ch_ui.show_admin(self))   # correlation, Excel
        smenu.addAction(cyto_settings_ui.MENU_TEXT, lambda: cyto_settings_ui.show(self))  # CY1: ROM and MKB-10
        smenu.addAction("Podsetnici…", lambda: rem_ui.show_admin(self))   # 2: rules on/off, antibody panels
        smenu.addAction(spell_ui.ADMIN_ACTION, lambda: spell_ui.show_admin(self))   # P16: department's word list
        smenu.addAction("Raniji nalazi – provereno…", lambda: prior_ui.show_admin(self))   # P12: Excel, rules
        smenu.addAction("Verzije šablona…", lambda: tv_ui.show_admin(self))   # P14: versions, diff, Excel
        smenu.addAction("Izmenjeni izveštaji…", lambda: amend_ui.show_admin(self))   # P4: counts per kind, Excel
        self.a_photo_duty = smenu.addAction("Obavezno dodeljivanje fotografija (Makroskop i Makroskopija)")
        self.a_photo_duty.setCheckable(True)
        self.a_photo_duty.setToolTip("Tehničar na Makroskopu i ko radi na računaru za makroskopiju moraju svaku "
                                     "fotografiju bez slučaja dodeliti slučaju pre nego što zatvore slučaj")
        self.a_photo_duty.setChecked(photo_duty.required(self.db))
        self.a_photo_duty.toggled.connect(self.set_photo_duty)
        self.a_database = smenu.addAction("Baza podataka…", self.show_database)
        self.a_server_setup = smenu.addAction("Podešavanje servera…", lambda: server_ui.show_setup(self))
        self.a_publish = smenu.addAction("Objavi verziju za sve računare…", lambda: update_ui.show_publish(self))  # v0.54
        self.a_users = smenu.addAction("Korisnici…", self.show_users)
        self.a_workplaces = smenu.addAction("Radna mesta računara…", self.show_workplaces)     # v0.52
        self.a_rfzo_admin = smenu.addAction("RFZO šifre…", self.show_rfzo_admin)      # RFZO 4a: codes per workplace
        smenu.addSeparator()
        smenu.addAction("Provera i dijagnostika…", self.show_diagnostics)
        smenu.addAction("Poređenje modela za diktiranje…", self.show_dictation_compare)
        smenu.addAction("Predlog teksta (učenje, model)…", lambda: wording_ui.show_settings(self))   # v0.50
        smenu.addAction("Biblioteka fraza…", lambda: phrases_ui.show_library(self))   # P18: shared phrases
        self.a_dict_learning = smenu.addAction("Učenje diktata…", lambda: dictation_ui.show_settings(self))   # v0.51
        self.a_organ_check = smenu.addAction("Provera organa na fotografijama…",                       # v0.67
                                             lambda: organ_ui.show_settings(self))
        smenu.addAction("Broj fragmenata na preparatima…", lambda: fragments_ui.show_settings(self))   # I2
        sbtn = QToolButton(text="Podešavanja ▾")
        sbtn.setMenu(smenu)
        sbtn.setPopupMode(QToolButton.InstantPopup)
        self.a_settings = tb.addWidget(sbtn)
        self.toolbar, self.export_menu = tb, xmenu
        from . import scan_open as scan_open_ui      # P9: „Skeniraj ili upiši broj” (Ctrl+K), label scans
        scan_open_ui.install(self, "main")
        if self.user is not None:
            umenu = self.user_menu = QMenu(self)   # also „Dnevnik specijalizanta…” (logbook.py)
            umenu.addAction("Promeni lozinku…", self.change_password)
            umenu.addAction("Zaključaj (Ctrl+L)", self.lock, QKeySequence("Ctrl+L"))
            self.theme_menu = theme.add_menu(umenu, lambda: self.user)     # v0.55: Svetla / Tamna / Kao sistem
            spell_ui.install(self, umenu)                                  # P16: „Provera pravopisa” (per user)
            from . import pedal as pedal_ui                                # P13: „Nožna pedala…” (dictation)
            pedal_ui.add_menu(umenu, self)
            umenu.addSeparator()         # the version used to be visible only in the diagnostics (now administrator only)
            umenu.addAction(f"BRPIS {__version__} – Patološki informacioni sistem").setEnabled(False)
            ubtn = QToolButton(text=f"{self.user.display} · {self.user.role_label} ▾")
            ubtn.setMenu(umenu)
            ubtn.setPopupMode(QToolButton.InstantPopup)
            tb.addSeparator()
            tb.addWidget(ubtn)
        # v0.45: what each option needs (auth.UI_OPTIONS); apply_role() shows only what the level may use
        self._role_options = {
            "new_case": [self.a_new], "save": [self.a_save], "finalize": [self.a_final],
            "reopen": [self.a_reopen], "addendum": [self.a_addendum], "history": [self.a_history],
            "search": [self.a_search], "suggest": [self.a_suggest], "report_view": [self.a_report_btn],
            "copy": [self.a_copy], "export": [self.a_export], "registry": [self.a_registry],
            "delete": [self.a_delete], "labels": [self.a_labels], "case_code": [self.a_slip, self.a_tag],
            "print": [self.a_print],
            "lab": [self.a_lab], "lab_board": [self.a_lab_board], "lab_registry": [self.a_lab_registry],
            "settings": [self.a_settings], "users": [self.a_users], "database": [self.a_database, self.a_publish],
            "dictation_learning": [self.a_dict_learning], "organ_check": [self.a_organ_check],
            "indexing": [self.a_index], "workplaces": [self.a_workplaces],                  # v0.52
            "scanner_board": [self.a_scanner_board],                                         # v0.62
            "imaging": [self.a_imaging], "imaging_board": [self.a_imaging_board],
            "nuclear_admin": [self.a_nuclear],                                              # NM-2
            "gynecology_admin": [self.a_gyn],                                               # v0.151.0
            "rfzo_sheet": [self.a_rfzo], "rfzo_admin": [self.a_rfzo_admin],                 # RFZO 4a
        }
        nc_ui.install_main(self)                       # L5: Neusaglašenosti (Laboratorija ▾, grossing window)
        from . import archive as archive_ui            # Laboratorija ▾ → „Arhiva kalupa i pločica…” (look up)
        archive_ui.install_main(self)
        konz_ui.install(self)                          # Konzilijum ▾ and Podešavanja → Konzilijumi…
        sl_ui.install(self)                            # Drugo mišljenje ▾ and Podešavanja → Druga mišljenja…
        from . import research as research_ui          # „Izvoz za istraživanje…” (Izvoz ▾, research.py)
        research_ui.install_main(self)
        teach_ui.install(self)                         # Nastavna zbirka ▾ (teaching.py)
        logbook_ui.install(self)                       # user menu → Dnevnik specijalizanta…

    def _build_ui(self):
        split = QSplitter()
        # v0.34: „Dodatna obrada materijala” – orders for the laboratories – right under the toolbar
        self.lab_panel = LabOrderPanel(self) if self.can("lab_order") or self.can("lab_propose") else None
        if self.lab_panel is None:
            self.setCentralWidget(split)
        else:
            holder = QWidget()
            hl = QVBoxLayout(holder)
            hl.setContentsMargins(4, 2, 4, 0)
            hl.setSpacing(2)
            hl.addWidget(self.lab_panel)
            hl.addWidget(split, 1)
            self.setCentralWidget(holder)
            self.lab_panel.orders_changed.connect(self._update_lab_count)

        # --- left: case list
        left = QWidget()
        ll = QVBoxLayout(left)
        self.search = QLineEdit(placeholderText="Traži: PH broj, ID pacijenta ili organ…")
        self.search.setToolTip("Pretraga liste slučajeva samo po broju patohistološkog protokola (npr. 1234/26),\n"
                               "hospitalnom ID-u pacijenta ili organu (npr. dojka, želudac).")
        # typing waits for a short pause before the list is read again (each read is a query on the shared
        # database); a number set by the program (a scan, a saved list) shows at once, as before
        self._search_timer = QTimer(self, singleShot=True, interval=SEARCH_PAUSE_MS)
        self._search_timer.timeout.connect(self.refresh_case_list)
        self._search_typed = False
        self.search.textEdited.connect(self._search_edited)
        self.search.textChanged.connect(self._search_changed)
        self.case_list = QListWidget()
        self.case_list.itemActivated.connect(self._open_from_list)
        self.case_list.itemClicked.connect(self._open_from_list)
        ll.setContentsMargins(4, 4, 4, 0)
        ll.addWidget(QLabel("<b>Slučajevi</b>"))
        wl_ui.build_strip(self, ll)                     # „Radne liste” (worklists.py)
        ll.addWidget(self.search)
        ll.addWidget(self.case_list, 1)
        # left third: cases on top (1/3), grossing photos of the open case below (2/3) – v0.30
        self.photo_panel = PhotoPanel()
        self.photo_panel.can_configure = self.shows("folders")     # folders are set by the administrator (v0.33)
        self.photo_panel.set_root(self._photo_root())
        self.photo_panel.count_changed.connect(self._photo_count)
        self.photo_panel.change_folder.connect(self.choose_photo_folder)
        self.photo_panel.add_photos.connect(self.add_photos_to_case)       # v0.63
        pbox = QWidget()
        pl = QVBoxLayout(pbox)
        pl.setContentsMargins(4, 4, 4, 4)
        self.photo_title = QLabel("<b>Fotografije</b>")
        pl.addWidget(self.photo_title)
        pl.addWidget(self.photo_panel, 1)
        self.photo_box = pbox
        self.left_split = QSplitter(Qt.Vertical)
        self.left_split.addWidget(left)
        self.left_split.addWidget(pbox)
        self.left_split.setStretchFactor(0, 1)
        self.left_split.setStretchFactor(1, 2)
        self.left_split.setSizes([280, 560])
        split.addWidget(self.left_split)

        # --- center: meta + form
        center = QWidget()
        cl = QVBoxLayout(center)
        meta = QFormLayout()
        self.f_case = QLineEdit(placeholderText="npr. 1234/26")
        self.f_case.setToolTip("Broj patohistološkog protokola: 1234/26, ili za više materijala istog pacijenta "
                               "raspon 110-114/26.\nBilo koji broj raspona (110/26, 112/26, 114/26) otvara isti slučaj.")
        self.f_case.editingFinished.connect(self._recall_case)
        self.f_case.editingFinished.connect(self._apply_order_links)
        self.f_case.setMinimumWidth(120)
        self.f_pid = QLineEdit(placeholderText="Hospitalni ID pacijenta")
        self.f_pid.setToolTip("Hospitalni ID pacijenta iz bolničkog informacionog sistema. BRPIS ne čuva ime i "
                              "prezime pacijenta ni broj istorije bolesti / hospitalizacije.")
        self.f_path = QLineEdit(self.user.display if self.user else self.settings.value("pathologist", ""))
        # with users the field is a pick list (v0.33): the pathologist the case is assigned to sees it in his
        # list and signs it; f_path keeps the name that is printed in the report
        self.f_assign = QComboBox()
        self.f_assign.setToolTip("Patolog kome je slučaj dodeljen: vidi ga u svojoj listi i potpisuje izveštaj.\n"
                                 "Slučaj vide još samo onaj ko ga je uneo i administrator. "
                                 "Pri finalizaciji – patolog koji potpisuje.")
        self.f_assign.activated.connect(self._assign_picked)
        (self.f_assign if self.user is None else self.f_path).hide()
        self.f_protocol = QComboBox()
        self.f_protocol.setMaxVisibleItems(30)
        self._fill_protocols()
        self.f_protocol.activated.connect(self._protocol_changed)
        self.f_search = QLineEdit(placeholderText="Traži protokol…")
        self.f_search.setMaximumWidth(170)
        titles = [f"{p.title}  [{p.category}]" for p in self.protocols.values()]
        self._title_to_id = {t: p.id for t, p in zip(titles, self.protocols.values())}
        comp = QCompleter(titles, self)
        comp.setCaseSensitivity(Qt.CaseInsensitive)
        comp.setFilterMode(Qt.MatchContains)
        comp.activated.connect(self._search_pick)
        self.f_search.setCompleter(comp)
        for w in (self.f_case, self.f_pid, self.f_path):
            w.textChanged.connect(self._meta_changed)
        # ex tempore (v0.48): marked when the case is created; macroscopy, then the EX TEMPORE NALAZ; once signed
        # the material may get a second number for the regular processing (frozen.py)
        self.f_frozen = QCheckBox("Ex tempore")
        self.f_frozen.setToolTip("Ex tempore analiza (frozen section): označava se pri unosu novog slučaja. Posle "
                                 "makroskopije patolog upisuje EX TEMPORE NALAZ.")
        self.f_frozen.toggled.connect(self._frozen_toggled)
        self.f_pair = QPushButton()
        self.f_pair.setFlat(True)
        self.f_pair.setToolTip("Otvori drugi broj istog materijala")
        self.f_pair.clicked.connect(self.open_pair)
        self.f_pair.hide()
        self.et_done_btn = QPushButton("Makroskopija završena")
        self.et_done_btn.setToolTip("Sačuvaj slučaj: makroskopija je gotova i slučaj čeka ex tempore nalaz "
                                    "(makroskopski opis se i dalje može menjati)")
        self.et_done_btn.clicked.connect(self.et_gross_done)
        self.et_done_btn.hide()
        self.et_second_btn = QPushButton(frozen_pairs.SECOND_NUMBER_TITLE)
        self.et_second_btn.setToolTip("Novi broj za redovnu histološku obradu istog materijala; makroskopski opis "
                                      "se prepisuje u novi slučaj. Nije obavezno.")
        self.et_second_btn.clicked.connect(self.assign_second_number)
        self.et_second_btn.hide()
        row1 = QHBoxLayout()
        row1.addWidget(self.f_case)
        row1.addWidget(self.f_frozen)
        row1.addWidget(self.f_pair)
        wl_ui.build_badge(self, row1)                   # NA ČEKANJU: reason
        row1.addWidget(self.et_done_btn)
        row1.addWidget(self.et_second_btn)
        self.l_protocol = QLabel("Protokol:")
        row1.addWidget(self.l_protocol)
        row1.addWidget(self.f_search)
        row1.addWidget(self.f_protocol, 1)
        meta.addRow("Broj slučaja:", row1)
        self.l_links = QLabel()            # B1: „Uputnica IMG-0042/26 · Centar za imidžing … · samo CAP …”
        self.l_links.setObjectName("labTag")
        self.l_links.setWordWrap(True)
        self.l_links.hide()
        meta.addRow("", self.l_links)
        et_ui.build(self, row1, meta)                  # 1b: „Bez daljeg materijala”, the line of the agreement
        tv_ui.build(self, meta)                        # P14: „Šablon je izmenjen od početka rada (…)”
        ch_ui.build(self, meta)                        # cytology versus histology: the line of the correlation
        meta.addRow("ID pacijenta:", self.f_pid)
        prior_ui.build(self, meta)                     # P12: the patient's earlier signed cases (strip)
        konz_ui.build(self, meta)                      # Konzilijum: boards, questions and conclusions of the case
        sl_ui.build(self, meta)                        # Drugo mišljenje: requests and answers of the case
        self.f_view = QComboBox()
        self.f_view.addItem("Ceo protokol", "all")
        self.f_view.addItem("Makroskopski opis", "gross")
        self.f_view.setToolTip("Makroskopski opis: opis preparata i elementi protokola koji se beleže pri makroskopiji "
                               "(isti odgovori kao u celom protokolu)")
        self.f_view.setCurrentIndex(max(0, self.f_view.findData(self.settings.value("form_view", "all"))))
        self.f_view.currentIndexChanged.connect(self._view_changed)
        prow = QHBoxLayout()
        prow.addWidget(self.f_path, 1)
        prow.addWidget(self.f_assign, 1)
        self.l_view = QLabel("Prikaz:")
        prow.addWidget(self.l_view)
        prow.addWidget(self.f_view)
        comm_ui.build_flag(self, prow)                 # „Hitan ili neočekivan nalaz” (communications.py)
        meta.addRow("Patolog:", prow)
        cl.addLayout(meta)
        from .rfzo_pregled import CaseStrip         # 4c: the RFZO Pregled code(s) of the open case
        self.rfzo_strip = CaseStrip(self)
        cl.addWidget(self.rfzo_strip)
        self.banner = QLabel()
        self.banner.setObjectName("banner")
        self.banner.setWordWrap(True)
        self.takeover_btn = QPushButton("Preuzmi uređivanje")
        self.takeover_btn.setToolTip("Administrator: preuzmi zaključan slučaj (npr. kada je računar kolege ostao "
                                     "uključen). Kolega neće moći da sačuva svoje izmene.")
        self.takeover_btn.clicked.connect(self.take_over)
        self.takeover_btn.hide()
        brow = QHBoxLayout()
        brow.setContentsMargins(0, 0, 0, 0)
        brow.addWidget(self.banner, 1)
        brow.addWidget(self.takeover_btn)
        self.banner_box = QWidget()
        self.banner_box.setLayout(brow)
        self.banner = _BannerProxy(self.banner, self.banner_box)
        self.banner.hide()
        cl.addWidget(self.banner_box)
        self.live_notice = live_ui.Notice()        # v0.52: a colleague saved the open case meanwhile
        cl.addWidget(self.live_notice)
        rem_ui.build(self, cl)                     # „Podsetnici”: further analyses the diagnosis calls for
        fix_ui.build(self, cl)                     # P6: fixation times of a breast specimen
        # form (top) + explanatory notes (bottom half, opened on demand)
        self.center_split = QSplitter(Qt.Vertical)
        holder = QWidget()
        self.form_holder = QVBoxLayout(holder)
        self.form_holder.setContentsMargins(0, 0, 0, 0)
        self.center_split.addWidget(holder)
        self.note_panel = NotePanel()
        self.note_panel.hide()
        self.center_split.addWidget(self.note_panel)
        self.center_split.setChildrenCollapsible(False)
        cl.addWidget(self.center_split, 1)
        # v0.39: the result of an ex tempore analysis – only on ex tempore cases
        self.frozen_box = QWidget()
        fl = QVBoxLayout(self.frozen_box)
        fl.setContentsMargins(0, 4, 0, 0)
        fl.addWidget(QLabel(f"<b>{case_sections.FROZEN_TITLE.upper()}</b>"))
        self.f_frozen_text = QPlainTextEdit()
        self.f_frozen_text.setPlaceholderText("Rezultat ex tempore analize…")
        self.f_frozen_text.setMinimumHeight(110)
        self._loading_frozen = False
        self.f_frozen_text.textChanged.connect(self._frozen_text_changed)
        spell_ui.attach(self.f_frozen_text)                          # P16: offline spell check
        fl.addWidget(self.f_frozen_text)
        self.frozen_box.hide()
        cl.addWidget(self.frozen_box)
        split.addWidget(center)

        # --- right: preview + missing
        right = QTabWidget()
        self.preview = QPlainTextEdit(readOnly=True)
        f = QFont("Consolas")
        f.setStyleHint(QFont.Monospace)
        f.setPointSize(10)
        self.preview.setFont(f)
        right.addTab(self.preview, "Izveštaj")
        self.missing_list = QListWidget()
        self.missing_list.itemActivated.connect(self._goto_missing)
        self.missing_list.itemClicked.connect(self._goto_missing)
        right.addTab(self.missing_list, "Nedostaje")
        psplit = QSplitter(Qt.Vertical)
        self.patient_list = QListWidget()
        self.patient_list.currentItemChanged.connect(self._patient_pick)
        self.patient_list.itemDoubleClicked.connect(self._patient_open)
        self.patient_view = QPlainTextEdit(readOnly=True)
        self.patient_view.setFont(f)
        self.patient_view.setPlaceholderText("Izaberite raniji nalaz; dvoklik otvara vaš slučaj.")
        psplit.addWidget(self.patient_list)
        psplit.addWidget(self.patient_view)
        psplit.setSizes([160, 500])
        right.addTab(psplit, "Pacijent")
        iccr_box = QWidget()
        il = QVBoxLayout(iccr_box)
        il.setContentsMargins(4, 4, 4, 4)
        self.iccr_head = QLabel()
        self.iccr_head.setWordWrap(True)
        self.iccr_head.setOpenExternalLinks(True)
        self.iccr_list = QListWidget()
        self.iccr_list.itemActivated.connect(self._goto_iccr)
        self.iccr_list.itemClicked.connect(self._goto_iccr)
        il.addWidget(self.iccr_head)
        il.addWidget(self.iccr_list, 1)
        right.addTab(iccr_box, "ICCR")
        from .radiology_tab import RadiologyPanel      # the imaging centre's signed reports of the patient
        self.radiology = RadiologyPanel(self.db, user=self.user)
        self.radiology.linked.connect(self._apply_order_links)
        self.radiology.open_order.connect(self.open_from_order)     # B2: „Novi slučaj po uputnici”
        right.addTab(self.radiology, "Radiologija")
        from .nm_tab import NuclearPanel               # NM-4: the signed thyroid reports of Nuklearna medicina
        self.nuclear = NuclearPanel(self.db, user=self.user)
        self.nuclear.linked.connect(self._apply_order_links)
        self.nuclear.open_order.connect(self.open_from_order)
        right.addTab(self.nuclear, "Nuklearna medicina")
        comm_ui.build_tab(self, right)                 # „Saopšteno (n)”: who was told the result, when and how
        self.right_tabs = right
        self._patient_timer = QTimer(self, singleShot=True, interval=500)
        self._patient_timer.timeout.connect(self.refresh_patient_cases)
        self._patient_timer.timeout.connect(self.refresh_photos)
        # right third: tabs on top, scanned slides of the open case in the lower half – v0.31
        self._update_slide_index()                     # v0.66: one index per slide folder (or the single one)
        self.slide_panel = SlidePanel()
        self.slide_panel.can_configure = self.shows("folders")
        self.slide_panel.viewer = self.settings.value(slide_files.VIEWER_KEY, "") or None
        self.slide_panel.set_source(self.slide_index, self._slide_root())
        self.slide_panel.count_changed.connect(self._slide_count)
        self.slide_panel.change_folder.connect(self.choose_slide_folder)
        self.slide_panel.show_unassigned.connect(self.show_unassigned_slides)
        self.slide_panel.show_check.connect(self.show_check_slides)          # v0.60: GLM-OCR disagreed
        self.slide_panel.reassign.connect(self._reassign_slide)
        self.slide_panel.user = self.user.username if self.user else None
        self.slide_panel.gross_answers = lambda: getattr(self, "answers", None)    # I2: fragment count badge
        self._index_sig = _IndexSignals(self)
        self._index_sig.found.connect(self._slide_found)
        self._index_sig.done.connect(self._slide_index_done)
        self._index_pool = QThreadPool(self)
        self._index_pool.setMaxThreadCount(1)
        self._index_busy = False
        self._index_timer = QTimer(self, interval=120_000)     # new scans are picked up every 2 minutes
        self._index_timer.timeout.connect(self.index_slides)
        self._index_timer.start()
        from .indexing import IndexSharing           # v0.53: photos and slides indexed once, for every PC
        self.index_sharing = IndexSharing(self)
        QTimer.singleShot(3000, self, self.index_slides)
        sbox = QWidget()
        sl = QVBoxLayout(sbox)
        sl.setContentsMargins(4, 4, 4, 4)
        self.slide_title = QLabel("<b>Preparati</b>")
        sl.addWidget(self.slide_title)
        sl.addWidget(self.slide_panel, 1)
        self.slide_box = sbox
        self.right_split = QSplitter(Qt.Vertical)
        self.right_split.addWidget(right)
        self.right_split.addWidget(sbox)
        self.right_split.setStretchFactor(0, 1)
        self.right_split.setStretchFactor(1, 1)
        self.right_split.setSizes([420, 420])
        split.addWidget(self.right_split)

        split.setSizes([500, 560, 440])          # left third: cases + photos
        self._preview_timer = QTimer(self, singleShot=True, interval=150)
        self._preview_timer.timeout.connect(self.update_preview)

    # -------------------------------------------------------------- helpers
    @property
    def protocol(self) -> Protocol:
        return self.protocols[self.f_protocol.currentData(Qt.UserRole)]

    def meta(self) -> dict:
        m = {"case_number": self.f_case.text().strip(),
             "patient_id": self.f_pid.text().strip(), "pathologist": self.f_path.text().strip(),
             "status": self.status}
        if self.user is not None:
            m["assigned_to"] = self.f_assign.currentData()
        prep = self.case_row.get("prepared_by")
        if prep:
            u = self.db.users.get(prep)
            if u:
                m["prepared"] = prepared_line(u)
        if self.case_row.get("signature"):              # set at signing, cleared on reopen
            m["signature"] = self.case_row["signature"]
        version = self.case_row.get("version") or 1
        m["version"] = version
        if version > 1 and self.case_id is not None:
            prev = (self.db.versions(self.case_id) or [{}])[-1]
            who = self.db.users.get(prev.get("signed_by") or "")
            at = prev.get("signed_at") or ""
            m["amended"] = (f"IZMENJENI IZVEŠTAJ – verzija {version}. Razlog izmene: "
                            f"{self.case_row.get('amend_reason') or prev.get('reason', '')}. Zamenjuje verziju "
                            f"{version - 1}" + (f" (potpisao {who.display if who else prev.get('signed_by')}, "
                                                f"{at[8:10]}.{at[5:7]}.{at[:4]}.)" if at else "") + ".")
            m["amended"] = amend_ui.amended_line(self, m["amended"])   # P4: kind of change, previous diagnosis
        if self.case_id is not None:
            m["addenda"] = self.db.addenda(self.case_id)
        fixation = fix_ui.line(self)                # P6: part of the signed report text (empty when times are missing)
        if fixation:
            m["fixation"] = fixation
        second = sl_ui.report_line(self)            # „Slučaj je pregledao i drugi patolog: …” (Administrator's choice)
        if second:
            m["second_look"] = second
        return m

    def report_text(self, meta: dict | None = None, draft_mark: bool = False) -> str:
        """The report as released: protocol text plus signed addenda. draft_mark: a report that is not signed starts
        with DRAFT_MARK (the text copied out of the window, code review C60)."""
        meta = meta or self.meta()
        # code review C38 (decision 1 of fix group 2): a signed report is always the text as it was signed
        body = tv_ui.signed_text(self) or self._with_pair(self.protocol.render_text(self.answers, meta))
        text = compose_report(body, meta.get("addenda") or [])
        if draft_mark and self.status != "final":  # C60 (decision 3): a draft copied out reads as a draft
            text = f"{DRAFT_MARK}\n\n{text}"
        return comm.with_report_line(text, self.db.conn, self.case_id)     # „Nalaz saopšten: …” (not stored)

    # ---------------------------------------------------- ex tempore: stage and the linked regular case (v0.48)
    def _et_link(self) -> tuple[str | None, dict | None]:
        """db.et_link of the open case, read when the case is opened (_set_frozen_box): ('frozen', its regular
        case), ('main', its ex tempore case) or (None, None)."""
        return getattr(self, "_et", None) or (None, None)

    def _et_stage(self) -> str | None:
        """The stage of the open case: 'gross' for a new case marked Ex tempore, the saved stage of a saved one;
        an ex tempore saved without a stage (before v0.48) counts as 'finding'."""
        if self.case_id is None:
            return frozen_pairs.STAGE_GROSS if case_sections.frozen_active(self.answers) else None
        stage = self.case_row.get("et_stage")
        if stage in frozen_pairs.STAGES:
            return stage
        return frozen_pairs.STAGE_FINDING if case_sections.frozen_active(self.answers) else None

    def _et_target(self, status: str) -> str | None:
        """The stage the save stores: none once the box is unticked; 'finding' after „Makroskopija završena” and
        when the ex tempore is signed (also straight from the macroscopy); the present stage otherwise."""
        if not case_sections.frozen_active(self.answers):
            return None
        if status == "final" or getattr(self, "_et_done", False):
            return frozen_pairs.STAGE_FINDING
        return self._et_stage() or frozen_pairs.STAGE_GROSS

    def _with_pair(self, text: str) -> str:
        """Only the linked regular case names the other number; the ex tempore report names only itself."""
        role, other = self._et_link()
        if role != "main" or not other:
            return text
        return frozen_pairs.with_line(frozen_pairs.report_line(other["case_number"]), text)

    def _frozen_toggled(self, _on=False):
        self._sync_frozen_answers()
        self._sync_pair()
        self._apply_frozen_mode()
        self._meta_changed()

    # ---------------------------------------------------- ex tempore case: Makroskopski opis + EX TEMPORE NALAZ (v0.39)
    def _sync_frozen_answers(self) -> None:
        """The answers say whether the case is an ex tempore, as the box does; the typed finding is kept
        when the box is unticked. A signed report is never changed."""
        if self.status == "final":
            return
        text = case_sections.frozen_text(self.answers)
        value = case_sections.frozen_value(self.f_frozen.isChecked(), text)
        if value:
            self.answers[case_sections.FROZEN_KEY] = value
        else:
            self.answers.pop(case_sections.FROZEN_KEY, None)

    def _frozen_text_changed(self):
        if self._loading_frozen or not self.report_editable():
            return
        self.set_case_section(case_sections.FROZEN_KEY,
                              case_sections.frozen_value(self.f_frozen.isChecked(), self.f_frozen_text.toPlainText()))

    def _apply_frozen_mode(self) -> None:
        """An ex tempore case shows only Makroskopski opis and EX TEMPORE NALAZ; unticked, everything is back."""
        on = case_sections.frozen_active(self.answers)
        has_gross = bool(self.protocol.frozen_ids())
        self._loading_frozen = True
        text = case_sections.frozen_text(self.answers)
        if self.f_frozen_text.toPlainText() != text:
            self.f_frozen_text.setPlainText(text)
        self._loading_frozen = False
        self.frozen_box.setVisible(on)
        for w in (self.f_protocol, self.f_search, self.l_protocol):
            w.setVisible(not on or not has_gross)        # a protocol without Makroskopski opis can still be changed
        for w in (self.f_view, self.l_view):           # v0.52: the Grossing PC shows the Makroskopski opis only
            w.setVisible(not on and not workplace.gross_view_only(self.user))
        self.a_report_btn.setVisible(not on and self.shows("report_view"))
        self.a_suggest.setVisible(not on and self.shows("suggest"))
        if self.lab_panel is not None:
            self.lab_panel.setVisible(not on)
        if getattr(self, "grossing", False):          # v0.43: the technician – the Makroskopski opis only
            for w in (self.frozen_box, self.f_view, self.l_view):
                w.setVisible(False)
            self.a_report_btn.setVisible(False)
            self.a_suggest.setVisible(False)
        self._apply_view()

    def _sync_pair(self, editable: bool | None = None):
        if editable is None:
            editable = self.status != "final" and self.lock_holder is None and self.can("edit")
        role, other = self._et_link()
        stage = self._et_stage()
        active = case_sections.frozen_active(self.answers)
        # v0.48: marked when the case is created; changed later only in the macroscopy, before it is signed or
        # linked (the technician may not change the mark of a saved case)
        self.f_frozen.setVisible(role != "main" and self.shows("frozen")
                                 and (self.case_id is None or stage is not None))
        self.f_frozen.setEnabled(editable and (self.case_id is None or (
            stage == frozen_pairs.STAGE_GROSS and role is None and not self.grossing)))
        number = (other or {}).get("case_number") or ""
        self.f_pair.setVisible(role == "main" or (role == "frozen" and opens_case(self.user, other)))
        self.f_pair.setText(f"Redovna obrada: {number} →" if role == "frozen" else f"Ex tempore: {number} →")
        self.et_done_btn.setVisible(active and stage == frozen_pairs.STAGE_GROSS and self.status != "final"
                                    and (self.user is None or self.user.can("gross")))
        self.et_done_btn.setEnabled(editable)
        self.et_second_btn.setVisible(self.case_id is not None and self.status == "final" and stage is not None
                                      and role is None and self.shows("et_second_number"))

    def _set_frozen_box(self):
        try:
            self._et = self.db.et_link(self.case_id)
        except (storage.StorageError, *storage.Errors):
            self._et = (None, None)
        self.f_frozen.blockSignals(True)
        self.f_frozen.setChecked(case_sections.frozen_active(self.answers) or (
            self.case_id is not None and self.case_row.get("et_stage") in frozen_pairs.STAGES))
        self.f_frozen.blockSignals(False)
        self._sync_frozen_answers()          # an ex tempore saved before v0.39 opens in the ex tempore view
        self._sync_pair()
        self._apply_frozen_mode()

    def et_gross_done(self):
        """„Makroskopija završena”: the case is saved and waits for the EX TEMPORE NALAZ. Nothing is locked – the
        pathologist may still change the Makroskopski opis."""
        if self._et_stage() != frozen_pairs.STAGE_GROSS or not case_sections.frozen_active(self.answers):
            return
        self._et_done = True
        try:
            ok = self.save("draft")
        finally:
            self._et_done = False
        if ok:
            self.statusBar().showMessage("Makroskopija je završena – slučaj čeka ex tempore nalaz.", 6000)

    def assign_second_number(self):
        """„Dodeli broj za redovnu obradu…”: the signed ex tempore gets a regular case nnnn+1/yy; the
        Makroskopski opis is copied and then shared (db.create_linked_case) and the new case opens."""
        if self.case_id is None or not self.shows("et_second_number"):
            return
        title = frozen_pairs.SECOND_NUMBER_TITLE.rstrip("…")
        here = self.f_case.text().strip()
        nxt = frozen_pairs.second_number(here)
        if not nxt:
            QMessageBox.warning(self, title, f"Ex tempore {here} nema sledeći broj za redovnu obradu.")
            return
        text, ok = QInputDialog.getText(
            self, title, f"Redovna histološka obrada materijala ex tempore {here} dobija broj {nxt}"
            " (ili raspon koji počinje tim brojem).\nMakroskopski opis se prepisuje u novi slučaj.",
            QLineEdit.Normal, nxt)
        if not ok or not text.strip() or not self._confirm_discard():
            return
        try:
            cid = self.db.create_linked_case(self.case_id, text.strip(), self.protocol, self.user)
        except (ValueError, AuthError) as e:
            QMessageBox.warning(self, title, str(e))
            return
        except (storage.StorageError, *storage.Errors) as e:
            QMessageBox.critical(self, title, f"Baza trenutno nije dostupna ({e}). Pokušajte ponovo.")
            return
        self.open_case(cid)
        self.refresh_case_list()
        self.statusBar().showMessage(f"Redovna obrada materijala ex tempore {here}: novi slučaj "
                                     f"{self.f_case.text().strip()}.", 6000)

    # ---------------------------------------------------- only C before a PH number (24 Dec 2026)
    def _saved_number(self, text: str | None = None) -> bool:
        """Whether the text (default: the case-number field) is the number the open case was loaded with. A case
        saved before the C-only rule may carry other letters ('X-12/26'): it still opens, shows and saves."""
        t = (self.f_case.text() if text is None else text).strip()
        loaded = ((getattr(self, "_loaded_row", None) or {}).get("case_number") or "").strip()
        return self.case_id is not None and bool(t) and t == loaded

    def _case_number_text(self) -> str:
        """The case-number field as the panels, the form and the lookups read it: an old saved number with other
        letters as its digits ('X-12/26' -> '12/26'); newly typed other letters as no number at all ('')."""
        t = self.f_case.text()
        if casenum.parse(t) is not None:
            return t
        if self._saved_number(t):
            return casenum.saved_text(t)
        return "" if casenum.letters_refusal(t) else t

    # ---------------------------------------------------- recall by any number of a range (v0.40)
    def _blank_new_case(self) -> bool:
        return (self.case_id is None and not self.f_pid.text().strip()
                and {k: v for k, v in self.answers.items() if v} == {k: v for k, v in self._default_answers().items() if v})

    def _recall_case(self):
        """A number typed for a new case that belongs to an existing case (110/26, 112/26 or 114/26 of
        110-114/26) opens that case instead of starting a new one."""
        if self.case_id is not None or getattr(self, "_recalling", False):
            return
        text = self.f_case.text().strip()
        number, _why = casenum.check(text)
        if number is None:
            refused = casenum.refusal(text)       # an order number, or letters other than C: said at once
            if refused:
                self.statusBar().showMessage(refused, 10_000)
            return
        found = [r for r in self.db.numbered_cases(text) if opens_case(self.user, r)]
        if not found:
            return
        if len(found) > 1:              # several reports with the number: they are listed on the left
            self.search.setText(number.keys()[0])
            self.statusBar().showMessage(f"Broj {text} ima više slučajeva – izaberite ga u listi levo.", 8000)
            return
        c = found[0]
        if not (self._blank_new_case() and not c["exact"]) and QMessageBox.question(
                self, "Broj slučaja", f"Broj {text} pripada slučaju {c['case_number']}. Otvoriti taj slučaj?"
                + ("\n(Ne: nastavljate novi, poseban izveštaj sa istim brojem.)" if c["exact"] else "")) \
                != QMessageBox.Yes:
            return
        self._recalling = True
        try:
            self.dirty = False
            self.open_case(c["id"])
        finally:
            self._recalling = False

    def open_scanned(self, number: str, ask: bool = False) -> None:
        """A case code read by a scanner (v0.42), already as n/yy. ask: the user was active in the last minute,
        so the program asks first. Opening goes the way of a typed number; unsaved changes are never lost."""
        app = QApplication.instance()
        if self._locked or app.activeModalWidget() is not None:
            return
        if self.case_id is not None and number in casenum.case_numbers(self._case_number_text()):
            self.statusBar().showMessage(f"Slučaj {self.f_case.text().strip()} je već otvoren.", 5000)
            return
        found = [r for r in self.db.numbered_cases(number) if opens_case(self.user, r)]
        if not found:
            if not self.can("edit"):
                QMessageBox.information(self, "Skeniran kod", f"Slučaj {number} ne postoji.")
                return
            if QMessageBox.question(self, "Skeniran kod",
                                    f"Slučaj {number} ne postoji. Započeti novi slučaj sa tim brojem?",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            if not self._leave_ok() or not self._confirm_discard():
                return
            self.new_case(ask=False)
            self.f_case.setText(number)
            self.search.setText(number)           # v0.42.1: an accepted scan also fills the search on the left
            return
        if ask and QMessageBox.question(self, "Skeniran kod", f"Skeniran je kod za slučaj {number}. Otvoriti ga?",
                                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if len(found) > 1:              # several reports with the number: they are listed on the left
            self.search.setText(number)
            self.statusBar().showMessage(f"Broj {number} ima više slučajeva – izaberite ga u listi levo.", 8000)
            return
        if self._confirm_discard():
            self.open_case(found[0]["id"])
            self.search.setText(number)           # v0.42.1: the list on the left shows the case too

    def open_pair(self):
        """Opens the other case of the same material: the ex tempore case from its regular case and back."""
        role, other = self._et_link()
        if not role or not other:
            return
        if not opens_case(self.user, other):
            QMessageBox.information(self, "Ex tempore", f"Slučaj {other['case_number']} je kod drugog korisnika.")
            return
        if self._confirm_discard():
            self.open_case(other["id"])

    # ------------------------------------------------------------ the form of the case (finding 5: reused)
    FORM_CACHE = 3                 # forms kept for the next case: the current one and two more protocols

    def _form_shape(self) -> tuple:
        """What a form is built for: protocol and its template version, the signed-in user and level, the
        workplace role of the PC and whether the case can be edited. A form is reused only for the same."""
        p, u = self.protocol, self.user
        return (p.id, p.version, getattr(u, "username", None), getattr(u, "role", None), workplace.current_role(),
                self._editable())

    def _editable(self) -> bool:
        final = self.status == "final"
        locked = self.lock_holder is not None and not final
        gone = getattr(self, "_deleted_elsewhere", False)       # L5: deleted on another PC
        return not final and not locked and not gone and self.can("edit")

    def _spare_form(self, shape) -> ProtocolForm | None:
        """The form of the same protocol and shape, if one is kept and free: the open one or one put away."""
        spares = self._spare_forms
        for f in [self.form, *reversed(spares)]:
            if f is not None and f.protocol is self.protocol and f.shape == shape and f.reusable():
                if f in spares:
                    spares.remove(f)
                return f
        return None

    def _put_away(self, form: ProtocolForm) -> None:
        """The form leaves the window; it is kept for a later case of its protocol (the last FORM_CACHE - 1) or,
        when it cannot be reused, it goes away as before."""
        self.form_holder.removeWidget(form)
        form.setParent(None)
        form.hide()                    # explicitly: a show still queued from the layout must not open it as a window
        spares = self._spare_forms
        if not form.reusable():
            form.deleteLater()
            return
        spares.append(form)
        while len(spares) > self.FORM_CACHE - 1:
            spares.pop(0).deleteLater()

    def _discard_form(self, form: ProtocolForm) -> None:
        if self.form_holder.indexOf(form) >= 0:
            self.form_holder.removeWidget(form)
        form.setParent(None)
        form.deleteLater()

    def _new_form(self) -> ProtocolForm:
        form = ProtocolForm(self.protocol, self.answers)
        form.changed.connect(self._form_changed)
        form.noteRequested.connect(self.show_note)
        form.wordingRequested.connect(lambda item_id: wording_ui.open_for(self, item_id))   # v0.50
        form.dictationCaptured.connect(lambda item_id, d: dictation_ui.on_captured(self, item_id, d))   # v0.51
        form.trainRequested.connect(lambda: dictation_ui.open_training(self))
        return form

    def _set_form(self):
        shape = self._form_shape()
        form = self._spare_form(shape)
        if self.form is not None and self.form is not form:
            self._put_away(self.form)
        if form is not None:
            try:
                form.reuse(self.answers)           # the next case into the form it already has (finding 5)
            except Exception:                      # noqa: BLE001 - never a half-reset form: build it anew
                import traceback
                from .. import opening
                opening.log("GREŠKA (obrazac se ne može ponovo koristiti, pravi se nov): "
                            + traceback.format_exc()[-1500:])
                self._discard_form(form)
                form = None
        if form is None:
            form = self._new_form()
        form.shape = shape
        self.form = form
        self.form.set_numbers(casenum.case_numbers(self._case_number_text()))  # a range: one Makroskopski opis per number
        self.ihc_section = IhcSection()              # v0.49: one row per ordered antibody, after the protocol
        self.ihc_section.changed.connect(self._ihc_changed)
        self.form.add_section(self.ihc_section, before=case_sections.CODE_SECTION_IDS)
        self.form.set_wording_visible(self.shows("wording"))
        self.form.set_training_visible(dictation_ui.DictationBar.TRAIN_VISIBLE)
        self.form.set_dictation_visible(self.shows("dictation"))     # v0.52: only where the PC dictates
        self.note_panel.set_protocol(self.protocol, self.settings.value("cap_folder", ""))
        self.note_panel.hide()
        self._sync_ext_menu()
        if self.form_holder.indexOf(self.form) < 0:
            self.form_holder.addWidget(self.form)
            if self.form.testAttribute(Qt.WA_WState_ExplicitShowHide) and self.form.isHidden():
                self.form.show()                    # a kept form (_put_away hid it); a new one shows by itself
        self._apply_frozen_mode()                  # v0.39: also applies the view
        self._apply_status()
        self.update_preview()

    # ------------------------------------------------------------ what the level sees (v0.45)
    def shows(self, option: str) -> bool:
        """Whether the signed-in level may use the option at all (auth.UI_OPTIONS, the same permissions the
        functions and the database check)."""
        return ui_visible(self.user, option)

    def apply_role(self, user: User | None = ...) -> None:
        """Shows only the options the signed-in level may use; runs after the sign-in and again whenever the user
        of the window changes. What the level may use but not in the present state stays visible and disabled
        (_apply_status). The functions keep their own checks."""
        if user is not ...:
            self.user = user
            self.slide_panel.user = user.username if user else None
            self.radiology.user = user                  # Hitno part B: the action in „Radiologija”
            self.radiology._hitno_menu()
            self.nuclear.user = user                    # NM-4: who may link or start a case from an order
            self.nuclear._menus()
        self.grossing = self.user is not None and self.user.can("gross_only")
        for option, actions in self._role_options.items():
            for a in actions:
                a.setVisible(self.shows(option))
        self.a_search.setEnabled(self.shows("search"))            # the shortcut too
        for panel in (self.photo_panel, self.slide_panel):        # folders are set by the administrator (v0.33)
            panel.can_configure = self.shows("folders")
            panel.folder_btn.setVisible(self.shows("folders"))
        self.photo_box.setVisible(self.shows("photos"))           # v0.52: what the workplace of the PC offers
        self.right_tabs.setTabVisible(self.right_tabs.indexOf(self.radiology), self.shows("radiology"))
        self.right_tabs.setTabVisible(self.right_tabs.indexOf(self.nuclear), self.shows("nuclear_tab"))
        self.photo_panel.add_btn.setVisible(self.shows("photo_assign"))      # v0.63
        if hasattr(self, "duty_counter"):
            self.duty_counter.refresh()
        if not self.grossing:
            self.slide_box.setVisible(self.shows("slides"))
        # 5 Dec 2026: the printed grossing sheet was removed; „Štampa ▾” is hidden when none of its entries is shown
        self.print_btn.setToolTip("Kod slučaja (bar kod ili QR) i oznaka za fotografiju")
        self.a_print.setVisible(self.shows("print") and any(a.isVisible() for a in self.print_btn.menu().actions()))
        if self.grossing:
            self._apply_grossing_mode()
        from . import lot_checks as lot_ui        # L2: a pathologist or the Administrator confirms lot verifications
        self.a_lot_checks.setVisible(False)
        self._lot_menu_set = False
        lot_ui.refresh_menu(self)
        # „Laboratorija”: a menu when there is more than „Narudžbenice…” to choose from, else a plain button
        many = sum(a.isVisible() for a in self.lab_menu.actions()) > 1
        self.lab_btn.setMenu(self.lab_menu if many else None)
        self.lab_btn.setPopupMode(QToolButton.InstantPopup if many else QToolButton.DelayedPopup)
        from . import research as research_ui      # Izvoz ▾ → „Izvoz za istraživanje…”: the level and the grant
        research_ui.refresh_menu(self)
        for menu in (self.export_menu, self.settings_menu):
            tidy_separators(menu.actions())
        tidy_separators(self.toolbar.actions())
        dictation_ui.on_login(self)                # v0.51: the user's words, corrections and own dictation model
        if self.form is not None:
            self.form.set_wording_visible(self.shows("wording"))
            self.form.set_dictation_visible(self.shows("dictation"))
            self._apply_frozen_mode()
            self._apply_status()

    def _apply_grossing_mode(self) -> None:
        """v0.43: the laboratory technician's window – number, patient ID, protocol and pathologist of a new case,
        the Makroskopski opis with dictation, the grossing photos, the printing of the case code and the cassette and slide labels (v0.44). Nothing of the
        report (preview, earlier reports of the patient, ICCR, notes, slides) and no action on it."""
        for a in (self.a_final, self.a_reopen, self.a_addendum, self.a_history, self.a_suggest, self.a_copy,
                  self.a_delete, self.a_search, self.a_export, self.a_lab, self.a_settings,
                  self.a_report_btn, self.a_index):
            a.setVisible(False)
        for a in (self.a_final, self.a_reopen, self.a_addendum, self.a_suggest, self.a_delete, self.a_search):
            a.setEnabled(False)                    # the shortcuts too
        for w in (self.l_view, self.f_view):          # v0.48: the Ex tempore box of a new case stays
            w.hide()
        self.right_split.hide()
        self.slide_panel.setEnabled(False)

    def can(self, action: str) -> bool:
        if self.user is None:          # tests / no users: everything allowed, as before v0.17
            return True
        if action == "edit" and self.grossing:     # v0.43: the technician edits only the Makroskopski opis
            return self.user.can("gross")
        if action == "reopen":         # administrator always; the signer himself for REOPEN_DAYS days
            return may_reopen(self.user, self.case_row.get("finalized_by"), self.case_row.get("finalized_at"))
        if action == "delete" and (self.status == "final" or (self.case_row.get("version") or 1) > 1):
            return self.user.can("delete_final")       # a report that was signed: administrator only
        return self.user.can(action)

    def _settings_allowed(self) -> bool:
        if self.can("settings"):
            return True
        self.statusBar().showMessage("Ovo podešava administrator.", 5000)
        return False

    # ---------------------------------------------------- pathologist of the case (v0.33)
    def _set_assigned(self, username: str | None):
        """Fills the „Patolog” list with the users who can sign and selects `username`."""
        cb = self.f_assign
        cb.blockSignals(True)
        cb.clear()
        cb.addItem(UNASSIGNED_LABEL if self.grossing else "— nije dodeljen —", None)
        if username == UNASSIGNED:                      # v0.43: a technician's case, waiting for a pathologist
            cb.addItem(UNASSIGNED_LABEL, UNASSIGNED)
        for u in self.db.users.signers():
            cb.addItem(u.display, u.username)
        if username and cb.findData(username) < 0:      # signed earlier by someone who is no longer active
            u = self.db.users.get(username)
            cb.addItem(u.display if u else username, username)
        cb.setCurrentIndex(max(0, cb.findData(username)) if username else 0)
        cb.blockSignals(False)

    def _assign_picked(self, _idx=None):
        self.f_path.blockSignals(True)
        self.f_path.setText(self.f_assign.currentText()
                            if self.f_assign.currentData() not in (None, UNASSIGNED) else "")
        self.f_path.blockSignals(False)
        self._meta_changed()

    def _keeps_case(self, assigned: str | None) -> bool:
        """Whether the signed-in user still sees the open case after it is saved with this pathologist."""
        u = self.user
        if u is None or u.can("see_all") or self.case_id is None or u.role == "resident":
            return True                 # a resident's save marks the case as prepared by him
        if u.can("gross_any_case"):     # v0.43: the technician opens any case by its number anyway
            return True
        if assigned == UNASSIGNED and u.can("see_unassigned"):
            return True
        return u.username in (assigned, *(self.case_row.get(k) for k in ("created_by", "prepared_by", "finalized_by")))

    def _apply_status(self):
        final = self.status == "final"
        locked = self.lock_holder is not None and not final
        editable = self._editable()
        if self.form:
            self.form.set_read_only(not editable)
        # v0.43: number, patient, protocol and pathologist of an existing case are the pathologist's
        meta_editable = editable and not (self.grossing and self.case_id is not None)
        for w in (self.f_case, self.f_pid):
            w.setReadOnly(not meta_editable)
        self._sync_pair(editable)
        self.f_frozen_text.setReadOnly(not editable or self.grossing)
        if self.user is None:
            self.f_path.setReadOnly(final)
        self.f_assign.setEnabled(meta_editable)
        self.f_protocol.setEnabled(meta_editable)
        self.f_search.setEnabled(meta_editable)
        self.a_save.setEnabled(editable)
        gone = getattr(self, "_deleted_elsewhere", False)
        self.a_final.setEnabled(not final and not gone and self.can("finalize"))
        self.a_final.setToolTip("" if self.can("finalize") else "Finalizuje (potpisuje) patolog")
        self.a_suggest.setEnabled(editable)
        self.report_btn.setEnabled(editable)
        self.a_reopen.setEnabled(final and self.can("reopen"))
        self._apply_order_links()
        self.a_addendum.setEnabled(final and self.case_id is not None and self.can("finalize"))
        self.a_history.setEnabled(self.case_id is not None)
        self.takeover_btn.setVisible(locked and self.user is not None and self.shows("takeover"))
        self.a_new.setEnabled(self.can("edit"))
        self.a_delete.setEnabled(self.case_id is not None and self.can("delete") and not locked)
        self.a_delete.setToolTip("" if self.case_id is None or self.can("delete") else
                                 "Potpisan izveštaj briše samo administrator" if self.user.can("delete") else
                                 "Slučaj briše patolog (dok nije potpisan) ili administrator")
        self.banner.set_warning(locked or gone)
        if gone:
            self.banner.setText("⚠ " + live_ui.DELETED)
            self.banner.show()
        elif locked:
            h = self.lock_holder
            since = _local_hm(h.get("since"))
            self.banner.setText(f"🔒 Slučaj trenutno uređuje {h.get('display') or h.get('username')} "
                                f"(računar {h.get('host')}, od {since}). Prikaz je samo za čitanje; "
                                "osvežava se kada kolega završi.")
            self.banner.show()
        elif not final and (self.case_row.get("version") or 1) > 1:
            self.banner.setText(f"Izmena izveštaja u toku – verzija {self.case_row.get('version')}. Razlog: "
                                f"{self.case_row.get('amend_reason') or ''}. Prethodna potpisana verzija je sačuvana "
                                "(Istorija). Novu verziju treba ponovo finalizovati.")
            self.banner.show()
        elif final:
            who = self.case_row.get("finalized_by")
            u = self.db.users.get(who) if who else None
            who = u.display if u else who
            # the pathologist who signed may change the report himself for REOPEN_DAYS days (v0.33)
            own = (self.user is not None and self.user.can("reopen_own")
                   and self.case_row.get("finalized_by") == self.user.username)
            limit = reopen_deadline(self.case_row.get("finalized_at")) if own else None
            if self.can("reopen"):
                hint = " Naknadni nalaz: „Dodatak”; ispravka: „Izmeni izveštaj”" + (
                    f" (možete do {limit:%d.%m.%Y. %H:%M})." if limit else ".")
            elif self.can("finalize"):
                hint = " Naknadni nalaz: „Dodatak”." + (
                    f" Rok od {REOPEN_DAYS} dana za „Izmeni izveštaj” je istekao – izmenu otvara administrator."
                    if own else "")
            else:
                hint = ""
            self.banner.setText("Slučaj je finalizovan – izmene nisu moguće." + hint
                                + (f"  Potpisao: {who}" if who else ""))
            self.banner.show()
        elif self.grossing:
            self.banner.setText("Makroskopija: unosite makroskopski opis. Broj slučaja, ID pacijenta, protokol i "
                                "patologa postojećeg slučaja menja patolog.")
            self.banner.show()
        elif self.user is not None and not self.can("edit"):
            self.banner.setText("Ovaj nivo naloga je ukinut. Administrator treba da vam dodeli nivo patologa ili "
                                "lekara na specijalizaciji (Podešavanja → Korisnici…).")
            self.banner.show()
        else:
            self.banner.hide()
        self._update_title()
        self.refresh_ihc()                         # v0.49: rows open only while the report can be changed
        comm_ui.refresh(self)                      # „Saopšteno”: flag, action and tab of the case
        wl_ui.refresh_case(self)                   # „Na čekanju”: badge and action of the case
        et_ui.refresh(self)                        # 1b: ex tempore versus the final diagnosis
        tv_ui.refresh(self)                        # P14: the template changed since the case was started
        ch_ui.refresh(self)                        # cytology versus histology
        konz_ui.refresh(self)                      # Konzilijum: the strip and „Za konzilijum…”
        sl_ui.refresh(self)                        # Drugo mišljenje: the strip, „Traži drugo mišljenje…”, the count
        teach_ui.refresh(self)                     # Nastavna zbirka: „Dodaj u nastavnu zbirku…”

    def _update_title(self):
        name = self.f_case.text().strip() or "novi slučaj"
        role, other = self._et_link()
        if role == "main" and other and self.f_case.text().strip():     # v0.48: the regular case shows both
            name = frozen_pairs.both_numbers(name, other["case_number"])
        mode = "makroskopija – " if getattr(self, "grossing", False) else ""
        self.setWindowTitle(f"BRPIS – {mode}{name}{' *' if self.dirty else ''}")

    def _form_changed(self):
        if (self.user is not None and not self.answers.get("gross_by") and self.form is not None
                and any(k.startswith("gross_") and k != "gross_by" for k in self.answers)
                and "gross_by" in self.form.widgets):
            self.answers["gross_by"] = self.user.display          # who grossed: first person filling the section
            self.form.widgets["gross_by"].load()
        self.dirty = True
        self._update_title()
        self._preview_timer.start()

    def _view_changed(self, _i=None):
        self.settings.setValue("form_view", self.f_view.currentData())
        self._apply_view()

    def _apply_view(self):
        self._apply_view_filter()
        self.refresh_ihc()                         # v0.49: a view of a few items shows no immunohistochemistry

    def _apply_view_filter(self):
        from .. import gross
        if self.form is None:
            return
        if case_sections.frozen_active(self.answers) and self.protocol.frozen_ids():   # v0.39: ex tempore
            self.form.set_filter(self.protocol.frozen_ids())
            return
        if getattr(self, "grossing", False) and not gross.applies(self.protocol):
            self.form.set_filter(set())            # v0.43: a protocol without Makroskopski opis – nothing to write
            self.statusBar().showMessage("Ovaj protokol nema makroskopski opis – izaberite protokol resekcije ili "
                                         "biopsije.", 8000)
            return
        gross_view = ((self.grossing or workplace.gross_view_only(self.user) or self.f_view.currentData() == "gross")
                      and gross.applies(self.protocol))
        self.form.set_filter(gross.gross_ids(self.protocol) if gross_view else None)

    def _meta_changed(self):
        self.dirty = True
        if getattr(self, "form", None) is not None:          # a range: one Makroskopski opis per number
            self.form.set_numbers(casenum.case_numbers(self._case_number_text()))
        if hasattr(self, "f_pair"):
            self._sync_pair()
        self._update_title()
        self._preview_timer.start()
        self._patient_timer.start()

    def update_preview(self):
        p = self.protocol
        fix_ui.refresh(self)                        # P6: before the report text, which holds its sentence
        self.preview.setPlainText(self.report_text())
        missing = p.missing_required(self.answers)
        self.missing_list.clear()
        for it in missing:
            li = QListWidgetItem(it.label)
            li.setData(Qt.UserRole, it.id)
            self.missing_list.addItem(li)
        self.right_tabs.setTabText(1, f"Nedostaje ({len(missing)})")
        self.update_iccr()
        msg = "Svi obavezni elementi su popunjeni." if not missing else \
            f"Nedostaje obaveznih elemenata: {len(missing)}"
        n_ex = len(self.answers.get(EXCLUDED_KEY) or [])
        if n_ex:
            msg += f"    Isključeno iz izveštaja: {n_ex}"
        self.statusBar().showMessage(f"{msg}    Status: {STATUS_LABEL[self.status]}")
        rem_ui.refresh(self)

    def show_note(self, key: str):
        first_open = self.note_panel.isHidden()
        self.note_panel.show_note(key)
        self.note_panel.show()
        if first_open:
            total = sum(self.center_split.sizes()) or self.center_split.height()
            self.center_split.setSizes([total // 2, total - total // 2])

    def _goto_missing(self, li):
        self.form.scroll_to(li.data(Qt.UserRole))

    def _confirm_discard(self) -> bool:
        if not self.dirty or self.status == "final":
            return True
        r = QMessageBox.question(self, "Nesačuvane izmene",
                                 "Postoje nesačuvane izmene. Sačuvati ih pre nastavka?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save("draft")
        return r == QMessageBox.Discard

    # -------------------------------------------------------------- actions
    def new_case(self, ask=True):
        if ask and self.case_id is not None and not self._leave_ok():
            return
        if ask and not self._confirm_discard():
            return
        self._drop_lock()
        self.from_order = None                         # B2: a new case started from an imaging order
        dictation_ui.leave_case(self)                  # v0.51: dictations of a case that was never saved
        live_ui.case_opened(self)
        self.case_id, self.status, self.answers = None, "draft", self._default_answers()
        self._loaded_answers, self._loaded_row = None, {}
        self.case_row = {}
        self._gross_shown("")
        if self.user is not None:          # a pathologist's new case is his own; a resident picks the pathologist
            mine = self.user.username if self.user.can("finalize") else None
            self._set_assigned(mine)
            self.f_path.blockSignals(True)
            self.f_path.setText(self.user.display if mine else "")
            self.f_path.blockSignals(False)
        for w in (self.f_case, self.f_pid):
            w.blockSignals(True)
            w.clear()
            w.blockSignals(False)
        self._set_frozen_box()
        self._set_form()
        self.dirty = False
        self._apply_status()
        self.case_list.clearSelection()
        self.refresh_patient_cases()
        self.refresh_photos()
        self._lab_refresh(reset=True)
        self.f_case.setFocus()

    def _protocol_changed(self, _idx) -> bool:
        from .. import gross
        new = self.protocols[self.f_protocol.currentData(Qt.UserRole)]
        kept_gross = gross.kept(self.answers, new)     # v0.43: the shared part of the Makroskopski opis stays
        has_data = any(not k.startswith("_") and k not in kept_gross for k in self.answers)
        if has_data and QMessageBox.question(
                self, "Promena protokola",
                "Promena protokola briše unete odgovore" + (" (makroskopski opis ostaje)" if kept_gross else "")
                + ". Nastaviti?") != QMessageBox.Yes:
            idx = self.f_protocol.findData(self.form.protocol.id, Qt.UserRole)
            self.f_protocol.setCurrentIndex(idx)
            return False
        self.settings.setValue("last_protocol", self.f_protocol.currentData(Qt.UserRole))
        kept = case_sections.kept(self.answers)      # results of the laboratory belong to the case (v0.38)
        self.answers = {**self._default_answers(), **kept, **kept_gross}
        self._set_form()
        self.dirty = has_data or (self.dirty and bool(kept))
        return True

    def save(self, status="draft", quiet: bool = False, signing=()) -> bool:
        """Sačuvaj (draft) or the signature (final). quiet: the save from the lock screen (code review, the point
        left by fix group 1): no question and no message at all – whatever would ask leaves the draft unsaved on
        the screen (False). signing: the records that belong to the signature (SO1), written by CaseDB.save in the
        same transaction. On every refusal of a signature the signature line goes away again (C60)."""
        ok = False
        try:
            ok = self._save(status, quiet, signing)
        finally:
            if status == "final" and not ok:
                self.case_row.pop("signature", None)
        return ok

    def _say(self, quiet: bool, kind: str, title: str, text: str) -> None:
        if not quiet:
            getattr(QMessageBox, kind)(self, title, text)

    def _save(self, status: str, quiet: bool, signing) -> bool:
        if dictation_busy(self, quiet):                  # C62: the fast draft text must not be saved or signed
            return False
        meta = self.meta()
        if not meta["case_number"]:
            if quiet:
                return False
            QMessageBox.warning(self, "Broj slučaja", "Unesite broj slučaja pre čuvanja.")
            self.f_case.setFocus()
            return False
        if not self.can("edit"):
            return False
        number, why = casenum.check(meta["case_number"],       # v0.40: nnnnn/yy or nnnnn-nnnnn/yy; a number
                                    saved=self._saved_number(meta["case_number"]))   # saved before the C-only rule stays
        if number is None:
            self._say(quiet, "warning", "Broj slučaja", why)
            self.f_case.setFocus()
            return False
        if number.is_range and meta["case_number"] != number.text():   # a range is kept as 110-114/26
            self.f_case.blockSignals(True)
            self.f_case.setText(number.text())
            self.f_case.blockSignals(False)
            meta["case_number"] = number.text()
        from .. import gross                    # a number left out of the range must not take its gross text along
        why = gross.parts_error(self.answers, number.keys(), meta["case_number"])
        if why:
            self._say(quiet, "warning", "Broj slučaja", why)
            self.f_case.setFocus()
            return False
        gross.trim_parts(self.answers, number.keys())
        matches = self.db.numbered_cases(meta["case_number"], exclude=self.case_id)
        partial = [r for r in matches if not r["exact"]]
        if partial:                     # no two cases share a number, unless it is exactly the same number
            names = ", ".join(r["case_number"] if sees_case(self.user, r) else f"{r['case_number']} (kod drugog "
                              "korisnika)" for r in partial[:5])
            self._say(quiet, "warning", "Broj slučaja",
                      f"Broj {meta['case_number']} se preklapa sa postojećim slučajem: {names}.\n"
                      "Otvorite postojeći slučaj (upišite njegov broj) ili ispravite broj.")
            self.f_case.setFocus()
            return False
        same_ok = [r["id"] for r in matches if r["exact"]] if self.case_id is None else []   # F5: asked below
        handed_over = status != "final" and not self._keeps_case(meta.get("assigned_to"))
        if quiet and (handed_over or (self.case_id is None and any(r["exact"] for r in matches))):
            return False                    # these ask a question: the draft stays on the screen, unsaved
        self.settings.setValue("pathologist", meta["pathologist"])
        self.status = status
        meta["status"] = status
        if self.user is not None and self.user.role == "resident" and status == "draft":
            meta["prepared"] = prepared_line(self.user)
            self.case_row["prepared_by"] = self.user.username
        if self.case_id is None:
            same = [r for r in matches if r["exact"]]
            others = [r for r in same if not sees_case(self.user, r)]
            if others:                 # the number is with a colleague: say with whom, not what is in the case
                names = []
                for r in others:
                    who = next((r[k] for k in ("assigned_to", "prepared_by", "created_by", "finalized_by") if r[k]), None)
                    u = self.db.users.get(who) if who else None
                    name = u.display if u else who or "nedodeljen slučaj"
                    if name not in names:
                        names.append(name)
                question = (f"Broj slučaja {meta['case_number']} već postoji kod drugog korisnika "
                            f"({', '.join(names[:3])}).\nAko je to isti slučaj, ne unosite ga ponovo: dogovorite se "
                            "sa tim korisnikom ili administratorom (slučaj se dodeljuje u polju „Patolog”)."
                            "\n\nSačuvati ipak kao poseban izveštaj?")
            else:
                question = (f"Broj slučaja {meta['case_number']} već postoji ({len(same)}× – "
                            + ", ".join(self.protocols[r["protocol_id"]].title.split("–")[0].strip()
                                        if r["protocol_id"] in self.protocols else r["protocol_id"] for r in same[:3])
                            + ").\nSačuvati ipak kao poseban izveštaj (npr. drugi tumor istog pacijenta)?")
            if same and QMessageBox.question(self, "Broj slučaja već postoji", question) != QMessageBox.Yes:
                self.status = self.case_row.get("status", "draft")
                return False
        given_to = self.f_assign.currentText() if meta.get("assigned_to") else None
        if handed_over and QMessageBox.question(
                self, "Dodela slučaja",
                (f"Slučaj dodeljujete drugom patologu ({given_to})." if given_to else "Slučaj više neće biti dodeljen vama.")
                + " Posle čuvanja ga više nećete videti u svojoj listi.\nNastaviti?") != QMessageBox.Yes:
            self.status = self.case_row.get("status", "draft")
            return False
        stage = self._et_target(status)                 # v0.48: the stage of an ex tempore case
        if stage != (self.case_row.get("et_stage") if self.case_id is not None else None):
            meta["et_stage"] = stage
        text = self._with_pair(self.protocol.render_text(self.answers, meta))
        new = self.case_id is None
        if not self._order_link_ok(meta["case_number"], quiet):
            self.status = self.case_row.get("status", "draft")
            return False
        try:
            self.case_id = self._db_save(meta, text, status, signing, same_ok)
        except NumberTaken as e:           # F5: another PC saved an overlapping number a moment ago
            self.status = self.case_row.get("status", "draft")
            self.case_row.pop("signature", None)
            if not getattr(self, "_number_again", False):
                self._number_again = True  # the checks above once more: the usual question / message, nothing lost
                try:
                    return self._save(status, quiet, signing)
                finally:
                    self._number_again = False
            self._say(quiet, "warning", "Broj slučaja", str(e))
            self.f_case.setFocus()
            return False
        except ConflictError as e:
            self.status = "draft"
            self.case_row.pop("signature", None)
            if not quiet:
                self._save_conflict(str(e), text)
            return False
        except AuthError as e:             # v0.43: what this level may not change (CaseDB.save checks it)
            self.status = self.case_row.get("status", "draft")
            self._say(quiet, "warning", "Čuvanje", str(e))
            return False
        except ValueError as e:            # SO1: a record of the signature was refused – nothing was signed
            self.status = self.case_row.get("status", "draft")
            self._say(quiet, "warning", "Potpis nije sačuvan", f"Izveštaj nije potpisan: {e}")
            return False
        except (storage.StorageError, *storage.Errors) as e:
            self.status = self.case_row.get("status", "draft")
            self.case_row.pop("signature", None) if status == "final" else None
            live_ui.reconnect(self.db)             # RCN1: the program's one reconnect (the live refresh, if any)
            self._say(quiet, "critical", "Čuvanje nije uspelo",
                      f"Baza trenutno nije dostupna ({e}).\n\nIzmene su i dalje na ekranu – proverite "
                      "mrežu i pokušajte ponovo (Ctrl+S). Za svaki slučaj možete kopirati izveštaj.")
            return False
        row = self.db.get(self.case_id) or {}
        self.case_row.update({k: v for k, v in row.items()
                              if k in ("created_by", "prepared_by", "finalized_by", "finalized_at", "assigned_to",
                                       "rev", "version", "amend_reason", "et_stage")})
        self._loaded_row = {k: row.get(k) for k in self.LOADED_FIELDS}
        if self.user is not None and self.case_row.get("assigned_to") != self.f_assign.currentData():
            self._set_assigned(self.case_row.get("assigned_to"))   # a technician's new case: „nedodeljen” (v0.48)
        self._link_from_order()
        self._loaded_answers = copy.deepcopy(self.answers)    # L4: what the store now holds (the merge below)
        fix_ui.after_save(self, status, meta)          # P6: times written before the first save (a draft)
        if new and status != "final":
            self._take_lock()
        elif status == "final":
            self._drop_lock()
        wording_ui.after_save(self, status)             # v0.50: drafts inserted before the first save
        dictation_ui.after_save(self)                   # v0.51: dictations made before the first save
        if new:
            self._gross_shown(self.f_case.text())       # v0.63: the case at the grossing table
        self.dirty = False
        if handed_over:                    # the case now belongs to the colleague: it leaves this user's screen
            self.new_case(ask=False)
            self.refresh_case_list()
            self.statusBar().showMessage(f"Sačuvano. Slučaj je dodeljen: {given_to}." if given_to
                                         else "Sačuvano. Slučaj više nije u vašoj listi.", 6000)
            return True
        self._apply_status()
        self.refresh_case_list()
        self.update_preview()
        self._lab_refresh(reset=False)      # a case saved for the first time: the strip now knows its number
        if self.user is not None and status != "final" and not meta.get("assigned_to") and not self.user.can("finalize"):
            self.statusBar().showMessage("Sačuvano. Slučaj još nije dodeljen patologu – izaberite ga u polju „Patolog” "
                                         "da bi ga video u svojoj listi.", 8000)
        else:
            self.statusBar().showMessage("Sačuvano.", 3000)
        return True

    # ------------------------------------------------------ protocol picker
    CATEGORY_ORDER = CATEGORY_ORDER

    def open_from_order(self, order: dict) -> bool:
        """B2 „Novi slučaj po uputnici”: a new case with the order's patient ID and suggested protocol; the order is
        linked to it at the first save (once the PH number is written). NM-4: an order of Nuklearna medicina
        (order['_source'] == 'nm') starts a Betezda thyroid cytology case with five fields filled in from the
        order and its nodule, and the PH number the laboratory gave at the reception."""
        from .. import order_links
        if self.case_id is not None or self.dirty:
            self.new_case(ask=True)
            if self.case_id is not None or self.dirty:
                return False                           # the user stayed with the open case
        source = order.get("_source") or order_links.IMG
        start = order_links.order_start(self.db.conn, order, source)     # the source's own start (order_sources)
        pid = start["protocol"]
        if pid in self.protocols and pid != self.f_protocol.currentData(Qt.UserRole):
            self.f_protocol.setCurrentIndex(self.f_protocol.findData(pid, Qt.UserRole))
            self._protocol_changed(0)
        if start["answers"] and pid in self.protocols:
            self.answers.update(start["answers"])
            self._set_form()
            self.dirty = True
        self.f_pid.setText(order.get("patient_id") or "")
        if start["case_number"]:
            self.f_case.setText(start["case_number"])
        self.from_order = order
        self.refresh_patient_cases()
        self._apply_order_links()
        self.f_case.setFocus()
        self.statusBar().showMessage(f"Novi slučaj po uputnici {order.get('number')}: "
                                     + ("proverite broj slučaja (PH)" if start["case_number"]
                                        else "upišite broj slučaja (PH)") + "; uputnica se povezuje pri čuvanju.",
                                     8000)
        return True

    def _db_save(self, meta: dict, text: str, status: str, signing, same_ok=()) -> int:
        """CaseDB.save of the open case. L4 (coordinator's decision 8): when a draft save is refused only because
        the Makroskopski opis shared with the linked ex tempore case changed meanwhile (or someone changed only that
        section) and the user did not touch their own copy of it, the new text is taken over and the draft is saved
        again without the conflict message. A signature is never put on a text the user has not seen: a final save
        keeps the conflict."""
        kw = {"user": self.user, "expected_rev": self.case_row.get("rev")}
        if signing:
            kw["signing"] = signing
        if same_ok:                        # F5: the cases with this exact number the user agreed to save beside
            kw["same_number_ok"] = same_ok
        try:
            return self.db.save(self.case_id, meta, self.protocol, self.answers, text, status, **kw)
        except NumberTaken:
            raise
        except ConflictError:
            if status == "final" or (rev := self._take_shared_gross()) is None:
                raise
        kw["expected_rev"] = rev
        text = self._with_pair(self.protocol.render_text(self.answers, meta))
        cid = self.db.save(self.case_id, meta, self.protocol, self.answers, text, status, **kw)
        self._set_form()
        self.statusBar().showMessage("Makroskopski opis je u međuvremenu promenjen na drugom računaru (zajednički "
                                     "tekst sa povezanim slučajem) – preuzet je i slučaj je sačuvan.", 10_000)
        return cid

    def _take_shared_gross(self) -> int | None:
        """The stored revision when the only change since the case was loaded is in its Makroskopski opis and the
        user left that section as loaded (its answers are then taken from the store); None otherwise."""
        from .. import gross
        loaded = getattr(self, "_loaded_answers", None)
        if self.case_id is None or loaded is None:
            return None
        try:
            if self.db.lock_holder(self.case_id, self.user):
                return None                        # a colleague holds the case: that conflict stays
            c = self.db.get(self.case_id)
        except storage.Errors:
            return None
        if not c or c["status"] == "final" or c["protocol_id"] != self.protocol.id:
            return None
        if any(c.get(k) != self._loaded_row.get(k) for k in self._loaded_row):
            return None                            # number, patient, pathologist … changed too
        ids = {it.id for sec in self.protocol.sections if sec.id == gross.SECTION_ID for it in sec.items}
        ids.add(gross.PARTS_KEY)
        stored = c["answers"] or {}
        changed = {k for k in set(stored) | set(loaded) if stored.get(k) != loaded.get(k)}
        if not changed or not changed <= ids:
            return None
        if any(self.answers.get(k) != loaded.get(k) for k in ids):
            return None                            # the user typed in the gross section too: they choose
        for k in ids:
            if k in stored:
                self.answers[k] = copy.deepcopy(stored[k])
            else:
                self.answers.pop(k, None)
        self._loaded_answers = copy.deepcopy(stored)
        return c["rev"]

    def take_shared_gross_now(self) -> bool:
        """C5, at the live refresh: the linked ex tempore case's save changed only the shared Makroskopski opis and
        the user did not edit that section here – it is taken over at once and said in the status bar, so nothing
        is written silently under an open case; the user's other unsaved changes stay. False: nothing taken (the
        notice of a newer version and, at save, the conflict message stay)."""
        rev = self._take_shared_gross()
        if rev is None:
            return False
        self.case_row["rev"] = rev
        self._set_form()                       # the form again from self.answers: the user's other changes stay
        self.refresh_ihc()                     # the new form's „Imunohistohemija” rows, as open_case fills them
        self.update_preview()
        self.statusBar().showMessage("Makroskopski opis je promenjen u povezanom slučaju (zajednički tekst) – "
                                     "preuzet je u ovaj slučaj; vaše ostale izmene su ostale.", 15_000)
        return True

    _loaded_row: dict = {}
    LOADED_FIELDS = ("case_number", "patient_id", "pathologist", "assigned_to", "status", "version")

    def _order_link_ok(self, case_number: str, quiet: bool = False) -> bool:
        """Before the save of a case started from an order: the order may still be linked to that number, with this
        protocol (the save is refused otherwise, with the reason)."""
        from .. import order_links
        o = getattr(self, "from_order", None)
        if o is None:
            return True
        source = o.get("_source") or order_links.IMG
        mine = order_links.allowed_for_order(source, o)
        why = None
        if mine is not None and self.protocol.id not in mine:
            why = (f"Slučaj po uputnici {o.get('number')} može imati samo: {order_links.what_allowed(mine)}. "
                   "Izaberite takav protokol.")
        else:
            try:
                order_links.check_link(self.db.conn, source, o["id"], case_number)
            except order_links.LinkError as e:
                why = str(e)
            except (storage.StorageError, *storage.Errors):
                why = None                             # the save itself says the database is away
        if why:
            self._say(quiet, "warning", "Uputnica", why)
            return False
        return True

    def _link_from_order(self) -> None:
        from .. import order_links
        o = getattr(self, "from_order", None)
        if o is None or self.case_id is None:
            return
        try:
            order_links.link(self.db.conn, o.get("_source") or order_links.IMG, o["id"], self.f_case.text(),
                             self.user)
        except order_links.LinkError as e:
            QMessageBox.warning(self, "Uputnica", f"Slučaj je sačuvan, ali uputnica nije povezana: {e}")
        except (storage.StorageError, *storage.Errors):
            tab = order_links.source_tab(o.get("_source") or order_links.IMG)
            QMessageBox.information(self, "Uputnica", "Slučaj je sačuvan; baza nije bila dostupna za vezu sa "
                                    f"uputnicom – povežite je iz kartice {tab}.")
        else:
            self.from_order = None
            self.refresh_radiology()

    def _apply_order_links(self) -> None:
        """B1: a case answering an order of a centre may have only the protocols the order allows – the others are
        greyed in the protocol list, and a line under the number names the order (CaseDB.save refuses the rest)."""
        lab = getattr(self, "l_links", None)
        if lab is None:
            return
        from .. import order_links
        try:
            allowed, _lim = order_links.allowed_for_case(self.db.conn, self.case_id, self.f_case.text())
            line = order_links.link_line(self.db.conn, self.case_id, self.f_case.text())
        except (storage.StorageError, *storage.Errors):
            allowed, line = None, ""
        o = getattr(self, "from_order", None)
        if o is not None:                              # B2: the order this new case answers, linked at the save
            source = o.get("_source") or order_links.IMG
            mine = order_links.allowed_for_order(source, o)
            if mine is not None:
                allowed = mine if allowed is None else allowed & mine
            line = (f"Uputnica {o.get('number')} · {order_links.source_name(source)} · "
                    + (order_links.what_allowed(mine) if mine else "protokol po izboru patologa")
                    + " · povezuje se pri čuvanju") + (f"\n{line}" if line else "")
        model = self.f_protocol.model()
        for i in range(model.rowCount()):
            it = model.item(i)
            pid = it.data(Qt.UserRole)
            if pid is not None:
                it.setEnabled(allowed is None or pid in allowed)
        lab.setText(line)
        lab.setVisible(bool(line))

    def _fill_protocols(self):
        from PySide6.QtGui import QFont, QStandardItem, QStandardItemModel
        model = QStandardItemModel(self)
        cats = {}
        for p in self.protocols.values():
            cats.setdefault(p.category, []).append(p)
        order = [c for c in self.CATEGORY_ORDER if c in cats] + sorted(c for c in cats if c not in self.CATEGORY_ORDER)
        bold = QFont()
        bold.setBold(True)
        for c in order:
            h = QStandardItem(c.upper())
            h.setEnabled(False)
            h.setFont(bold)
            model.appendRow(h)
            for p in sorted(cats[c], key=lambda x: (x.kind != "Resekcija", x.title)):
                it = QStandardItem("    " + p.title)
                it.setData(p.id, Qt.UserRole)
                model.appendRow(it)
        self.f_protocol.setModel(model)
        last = self.settings.value("last_protocol", "breast_invasive_res")
        idx = self.f_protocol.findData(last, Qt.UserRole)
        if idx < 0:
            idx = next(i for i in range(model.rowCount()) if model.item(i).isEnabled())
        self.f_protocol.setCurrentIndex(idx)

    def _search_pick(self, text):
        pid = self._title_to_id.get(text)
        self.f_search.clear()
        if not pid or pid == self.f_protocol.currentData(Qt.UserRole):
            return
        prev = self.f_protocol.currentIndex()
        self.f_protocol.setCurrentIndex(self.f_protocol.findData(pid, Qt.UserRole))
        if not self._protocol_changed(0):
            self.f_protocol.setCurrentIndex(prev)

    def choose_cap_folder(self):
        if not self._settings_allowed():
            return
        path = QFileDialog.getExistingDirectory(self, "Folder sa CAP protokolima (.docx)",
                                                self.settings.value("cap_folder", str(Path.home())))
        if path:
            self.settings.setValue("cap_folder", path)
            self.note_panel.set_protocol(self.protocol, path)
            self.statusBar().showMessage(f"CAP folder: {path}", 4000)

    # ---------------------------------------------------- report selection
    def _default_key(self, protocol_id=None):
        return f"excluded/{protocol_id or self.f_protocol.currentData(Qt.UserRole)}"

    def _default_answers(self) -> dict:
        ex = self.settings.value(self._default_key(), [], type=list) or []
        out = {EXCLUDED_KEY: list(ex)} if ex else {}
        style = self.settings.value("ext_tnm_style", "compact") or "compact"   # "off" = turned off
        if style in ("uicc", "compact"):
            out[EXT_KEY] = style
        return out

    def set_ext_tnm(self, style):
        """Turn the optional extended TNM line on/off for this case; remembered for new cases."""
        if style:
            self.answers[EXT_KEY] = style
        else:
            self.answers.pop(EXT_KEY, None)
        self.settings.setValue("ext_tnm_style", style or "off")
        self.dirty = True
        self.update_preview()

    def _sync_ext_menu(self):
        a = self.ext_actions.get(self.answers.get(EXT_KEY)) or self.ext_actions[None]
        a.setChecked(True)

    def include_all(self):
        if self.answers.pop(EXCLUDED_KEY, None) is not None:
            self.form.reload()
            self.update_preview()
        self.statusBar().showMessage("Svi parametri su uključeni u izveštaj.", 3000)

    def save_default_selection(self):
        ex = list(self.answers.get(EXCLUDED_KEY) or [])
        self.settings.setValue(self._default_key(), ex)
        self.statusBar().showMessage(
            f"Podrazumevani izbor sačuvan ({len(ex)} parametara isključeno) – važi za nove slučajeve ovog protokola.", 5000)

    def reset_default_selection(self):
        self.settings.remove(self._default_key())
        self.statusBar().showMessage("Podrazumevano su svi parametri uključeni u izveštaj (za nove slučajeve).", 4000)

    def finalize(self):
        """Finalizuj: the checks, the password, then the signature. No live reload of the case runs while this goes
        on (C63, decision 4: ui/live.py waits for _signing); the fixation times are read again from the database
        before anything is shown or signed (C65); what belongs to the signature is written in its transaction (SO1)."""
        if getattr(self, "_signing", False):
            return
        self._signing = True
        try:
            self._finalize()
        finally:
            self._signing = False
            live_ui.replay(self)                     # what changed meanwhile on other PCs is shown now

    def _finalize(self):
        if dictation_busy(self):                     # C62
            return
        if not ihc_ready(self):                      # v0.38: rows of the immunohistochemistry without a result
            return
        fix_ui.reload(self)                          # C65: times written meanwhile at the grossing PC
        if case_sections.frozen_active(self.answers) and not case_sections.frozen_text(self.answers):
            if QMessageBox.warning(self, "Ex tempore", "EX TEMPORE NALAZ je prazan. Finalizovati ipak?",
                                   QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                self.f_frozen_text.setFocus()
                return
        if wording_ui.signing_blocked(self):            # v0.50: a „[___ …]” of a proposal is still in the text
            return
        hidden_core = self.protocol.excluded_required(self.answers)
        if hidden_core:
            names = "\n• ".join(it.label for it in hidden_core[:12])
            r = QMessageBox.warning(
                self, "Obavezni elementi isključeni iz izveštaja",
                f"Sledeći obavezni (CAP core) elementi neće biti prikazani u izveštaju:\n• {names}\n\n"
                "Izveštaj tada ne ispunjava CAP zahteve za sinoptički format. Finalizovati ipak?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if r != QMessageBox.Yes:
                return
        missing = self.protocol.missing_required(self.answers)
        if missing:
            names = "\n• ".join(it.label for it in missing[:12])
            more = f"\n… i još {len(missing) - 12}" if len(missing) > 12 else ""
            r = QMessageBox.warning(
                self, "Nepotpun izveštaj",
                f"Nisu popunjeni obavezni elementi:\n• {names}{more}\n\nFinalizovati ipak?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if r != QMessageBox.Yes:
                self.right_tabs.setCurrentIndex(1)
                return
        if self.user is None or self.can("finalize"):
            # SC1: the advisory checks (they remind, never block) cannot block by their own error; the required
            # choices (ex tempore agreement, kind of change, second reading) stay strict
            for kind, what, check in (
                    (_advisory, "saopštenje nalaza", comm_ui.sign_reminder),
                    (_required, "saglasnost ex tempore", et_ui.sign_check),
                    (_advisory, "podsetnici", rem_ui.sign_warning),
                    (_advisory, "raniji nalazi", prior_ui.sign_check),
                    (_required, "vrsta izmene", amend_ui.sign_check),
                    (_advisory, "citologija – histologija", ch_ui.sign_check),
                    (_required, "obavezno drugo čitanje", sl_ui.sign_check)):
                if not kind(self, what, check):
                    return
        if self.user is not None:
            if not self.can("finalize"):
                QMessageBox.information(self, "Finalizacija", "Izveštaj finalizuje (potpisuje) patolog.")
                return
            if not confirm_password(self, self.db.users, self.user,
                                    "Finalizacija je elektronski potpis izveštaja."):
                return
            self.f_path.blockSignals(True)
            self.f_path.setText(self.user.display)
            self.f_path.blockSignals(False)
            self._set_assigned(self.user.username)
            self.case_row["signature"] = signature_line(self.user)    # save() removes it again on any refusal
        was_frozen = case_sections.frozen_active(self.answers)
        signing = [r for r in (fix_ui.signing_record(self),          # P6: the sentence as signed
                               et_ui.signing_record(self),           # 1b: the agreement judged before the signature
                               prior_ui.signing_record(self),        # P12: „Provereno” marks of a new case
                               amend_ui.signing_record(self),        # P4: the kind of change
                               ch_ui.signing_record(self),           # cytology versus histology
                               sl_ui.signing_record(self)) if r is not None]   # Drugo mišljenje
        if self.save("final", signing=signing):
            self.copy_report(silent=True)
            self.statusBar().showMessage("Finalizovano i potpisano. Izveštaj je kopiran u clipboard.", 5000)
            for what, after in (("saglasnost ex tempore", et_ui.after_signed),     # each in its own try (SC1)
                                ("raniji nalazi", prior_ui.after_signed),
                                ("vrsta izmene", amend_ui.after_signed),
                                ("citologija – histologija", ch_ui.after_signed),
                                ("drugo mišljenje", sl_ui.after_signed),
                                ("saopštenje nalaza", lambda w: comm_ui.after_signed(w, was_frozen))):
                try:
                    after(self)
                except Exception:  # noqa: BLE001 - the report is signed; the next step must still run
                    _log_error(f"posle potpisa: {what}")
        else:
            for clear in (et_ui, prior_ui, amend_ui, ch_ui, sl_ui):     # answers of a signature that did not happen
                try:
                    clear.signing_cancelled(self)
                except Exception:  # noqa: BLE001
                    _log_error("posle odbijenog potpisa")

    def apply_suggestions(self):
        applied, conflicts = self.form.apply_all_suggestions()
        self.update_preview()
        msg = f"Primenjeno predloga: {applied}."
        if conflicts:
            msg += f" Odstupanja od izračunatih vrednosti: {conflicts} (označena sa ⚠ u obrascu)."
        self.statusBar().showMessage(msg, 6000)

    def reopen(self):
        """Amended report: the signed version is archived; the new version needs a reason and a new signature."""
        if self.case_id is None:
            return
        if not self.can("reopen"):
            self._apply_status()           # e.g. the limit passed while the case was open
            QMessageBox.information(
                self, "Izmeni izveštaj",
                f"Potpisan izveštaj menja patolog koji ga je potpisao, najkasnije {REOPEN_DAYS} dana posle "
                "potpisa. Posle toga izmenu otvara administrator, a naknadni nalaz se dodaje kao „Dodatak”.")
            return
        reason, ok = QInputDialog.getMultiLineText(
            self, "Izmeni izveštaj",
            "Razlog izmene potpisanog izveštaja (štampa se u izmenjenom izveštaju i upisuje u istoriju).\n"
            "Za naknadne nalaze koji ne menjaju izveštaj koristite „Dodatak”.")
        if not ok:
            return
        if not reason.strip():
            QMessageBox.warning(self, "Izmeni izveštaj", "Razlog je obavezan.")
            return
        holder = self.db.acquire_lock(self.case_id, self.user)
        if holder:
            self.lock_holder = holder
            self._apply_status()
            QMessageBox.warning(self, "Izmeni izveštaj", "Slučaj je zaključao drugi korisnik.")
            return
        self.has_lock = True
        try:
            version = self.db.amend(self.case_id, self.user, " ".join(reason.split()))
        except (ConflictError, ValueError, AuthError) as e:
            QMessageBox.warning(self, "Izmeni izveštaj", str(e))
            return
        self.case_row.update(version=version, amend_reason=" ".join(reason.split()), rev=self.db.rev(self.case_id),
                             status="draft")
        self.case_row.pop("signature", None)
        self.status = "draft"
        self._apply_status()
        self.refresh_case_list()
        self.update_preview()

    def add_addendum(self, *, text: str = "", answers: dict | None = None) -> bool:
        """text: what the addendum starts with – a result of the laboratory that came after signing (v0.38).
        answers: the table of the immunohistochemistry that text shows ({IHC_KEY: …}); its rows are kept with the
        addendum only when the text is signed as offered, its orders always. True when the addendum was signed."""
        if self.case_id is None or self.status != "final" or not self.can("finalize"):
            return False
        from .addenda import AddendumDialog
        d = AddendumDialog(self.case_row.get("addenda_count", 0) + 1, self, self.protocols, self.protocol.id,
                           text=text)
        if not d.exec():
            return False
        if self.user is not None and not confirm_password(self, self.db.users, self.user,
                                                          "Dodatak je elektronski potpisan."):
            return False
        sig = signature_line(self.user) if self.user is not None else ""
        extra = case_sections.for_addendum((answers or {}).get(case_sections.IHC_KEY),
                                           not d.protocol_id and d.text() == text.strip())
        try:
            if d.protocol_id:
                self.db.add_addendum(self.case_id, d.text(), self.user, sig, kind="biomarker",
                                     protocol_id=d.protocol_id, answers={**d.answers, **extra})
            else:
                self.db.add_addendum(self.case_id, d.text(), self.user, sig, answers=extra or None)
        except (ConflictError, ValueError, AuthError) as e:
            QMessageBox.warning(self, "Dodatak", str(e))
            return False
        self.case_row["rev"] = self.db.rev(self.case_id)
        self.case_row["addenda_count"] = self.case_row.get("addenda_count", 0) + 1
        self.update_preview()
        self.refresh_case_list()
        self.copy_report(silent=True)
        self.statusBar().showMessage("Dodatak je potpisan. Ceo izveštaj sa dodatkom je kopiran u clipboard.", 6000)
        return True

    def show_history(self):
        if self.case_id is None:
            return
        from .addenda import HistoryDialog
        HistoryDialog(self.db, self.case_id, self.report_text(), self).exec()

    # ------------------------------------------------------------ ICCR dataset (v0.24)
    def update_iccr(self):
        from .. import iccr
        ds = iccr.dataset_for(self.protocol.id)
        self.iccr_list.clear()
        idx = self.right_tabs.indexOf(self.iccr_list.parentWidget())
        if not ds:
            self.iccr_head.setText("Za ovaj protokol ne postoji ICCR set podataka.")
            self.right_tabs.setTabText(idx, "ICCR")
            return
        states = iccr.status(self.protocol, self.answers, self.case_row.get("addenda_list") or
                             (self.db.addenda(self.case_id) if self.case_id is not None else []))
        done, total = iccr.summary(states)
        self.iccr_head.setText(
            f"<b>{ds['title']}</b> (ICCR, {ds['edition']}. izdanje) – <a href=\"{ds['url']}\">iccr-cancer.org</a><br>"
            f"Osnovni (core) elementi: {done} od {total} popunjeno. ✓ popunjeno · ○ nije popunjeno · "
            "＋ u dodatku (biomarkeri) · – nema u CAP protokolu (po potrebi u komentaru). Klik vodi na pitanje.")
        mark = {"done": "✓", "open": "○", "addendum": "＋", "absent": "–"}
        order = {"open": 0, "absent": 1, "addendum": 2, "done": 3}
        for st in sorted(states, key=lambda s: (not s.core, order[s.state])):
            labels = [self.protocol.item(i).label for i in st.items[:2]]
            li = QListWidgetItem(f"{mark[st.state]} {iccr.pretty(st.name)}  [{iccr.LEVEL_LABEL[st.level]}]"
                                 + (f"\n     → {', '.join(labels)}" if labels else ""))
            li.setData(Qt.UserRole, st.first_open or (st.items[0] if st.items else None))
            if st.state == "open" and st.core:
                theme.set_item_tone(li, "alarm")
            elif st.state == "absent":
                theme.set_item_tone(li, "inactive")
            self.iccr_list.addItem(li)
        self.right_tabs.setTabText(idx, f"ICCR ({done}/{total})")

    def _goto_iccr(self, li):
        item_id = li.data(Qt.UserRole)
        if not item_id or self.form is None:
            return
        w = self.form.widgets.get(item_id)
        if w is not None and w.isHidden() and self.f_view.currentData() != "all":
            self.f_view.setCurrentIndex(self.f_view.findData("all"))
        self.form.scroll_to(item_id)

    # ------------------------------------------------------------ patient's earlier cases
    def refresh_patient_cases(self):
        """The patient's earlier cases. RT7 (code review 22 Dec 2026): the live refresh calls this at every save on
        any PC; the list is rebuilt only when its rows changed, the chosen earlier report stays chosen with its text
        and scroll position, and its text is read again only when that case itself changed. Another case or another
        patient ID starts the list afresh, as before."""
        pid = self.f_pid.text().strip()
        # own cases, and the signed reports of colleagues for the same patient – those are only read (v0.33)
        rows = self.db.patient_cases(pid, self.case_id, user=self.user) if pid else []
        entries = []
        for r in rows:
            p = self.protocols.get(r["protocol_id"])
            at = r["finalized_at"] or r["created_at"] or ""
            extra = f" (+{r['n_addenda']} dod.)" if r["n_addenda"] else ""
            who = ""
            if not r["own"]:
                signer = self.db.users.get(r["finalized_by"]) if r["finalized_by"] else None
                who = f"  ·  {signer.display if signer else r['pathologist'] or 'kolega'} – samo čitanje"
            text = (f"{r['case_number']}  ·  {at[8:10]}.{at[5:7]}.{at[:4]}.  ·  "
                    f"{STATUS_LABEL.get(r['status'], r['status'])}{extra}{who}\n    "
                    f"{p.title if p else r['protocol_id']}")
            entries.append((r["id"], text, bool(r["own"]), r.get("report_text")))
        key = (pid, self.case_id)
        same_case = getattr(self, "_patient_key", None) == key
        old = getattr(self, "_patient_rows", None)
        if not same_case or entries != old:
            self._fill_patient_list(entries, old if same_case else None)
        self._patient_key, self._patient_rows = key, entries
        self.right_tabs.setTabText(2, f"Pacijent ({len(rows)})" if rows else "Pacijent")
        prior_ui.refresh(self)                         # P12: the strip of earlier signed cases
        self.refresh_radiology()

    def _fill_patient_list(self, entries: list, old: list | None) -> None:
        lst, view = self.patient_list, self.patient_view
        keep = old is not None
        cur = lst.currentItem() if keep else None
        chosen = cur.data(Qt.UserRole) if cur is not None else None
        before = next((e for e in old or [] if e[0] == chosen), None)
        now = next((e for e in entries if e[0] == chosen), None)
        list_pos, view_pos = lst.verticalScrollBar().value(), view.verticalScrollBar().value()
        lst.blockSignals(True)                         # no _patient_pick while the rows are put back
        try:
            lst.clear()
            again = None
            for rid, text, own, _report in entries:
                li = QListWidgetItem(text)
                li.setData(Qt.UserRole, rid)
                li.setData(Qt.UserRole + 1, own)
                if not own:
                    li.setToolTip("Potpisan nalaz kolege za istog pacijenta. Tekst nalaza možete da pročitate "
                                  "ispod, a slučaj se ne otvara i ne menja.")
                lst.addItem(li)
                if chosen is not None and rid == chosen:
                    again = li
            if again is not None:
                lst.setCurrentItem(again)
        finally:
            lst.blockSignals(False)
        if keep:
            lst.verticalScrollBar().setValue(list_pos)
        if again is None:
            view.clear()
        elif now != before:                            # the chosen case itself changed: its text again, same place
            view.setPlainText(self.db.full_report(chosen))
            view.verticalScrollBar().setValue(view_pos)

    def refresh_radiology(self):
        """„Radiologija (n)”: the signed BI-RADS reports of the case's patient ID (read only); NM-4: the same for
        „Nuklearna medicina (n)”."""
        self.refresh_nuclear()
        idx = self.right_tabs.indexOf(self.radiology)
        if not self.shows("radiology"):
            self.right_tabs.setTabVisible(idx, False)
            return
        self.right_tabs.setTabVisible(idx, True)
        self.radiology.case_ref = (self.case_id, self._case_number_text())
        n = self.radiology.set_patient(self.f_pid.text())
        self.right_tabs.setTabText(idx, f"Radiologija ({n})" if n else "Radiologija")

    def refresh_nuclear(self):
        """NM-4 „Nuklearna medicina (n)”: the signed thyroid ultrasound reports of the case's patient ID."""
        idx = self.right_tabs.indexOf(self.nuclear)
        if not self.shows("nuclear_tab"):
            self.right_tabs.setTabVisible(idx, False)
            return
        self.right_tabs.setTabVisible(idx, True)
        self.nuclear.case_ref = (self.case_id, self._case_number_text())
        n = self.nuclear.set_patient(self.f_pid.text())
        self.right_tabs.setTabText(idx, f"Nuklearna medicina ({n})" if n else "Nuklearna medicina")

    # ------------------------------------------------------------ grossing photos (v0.30)
    def _gross_shown(self, case_number: str) -> None:
        """v0.63: the case now open, for the photos taken at the grossing table (only a Grossing PC records)."""
        activity = getattr(self, "gross_activity", None)
        if activity is not None:
            activity.case_shown(case_number)

    def _leave_ok(self, what: str | None = None) -> bool:
        """v0.63 „Obavezno dodeljivanje fotografija”: on a Makroskop or Grossing PC every open photo is given to
        a case (or marked as belonging to none) before the user leaves the case or closes the window."""
        number = self.f_case.text().strip()
        what = what or (f"zatvorite slučaj {number}" if number else "zatvorite ovaj slučaj")
        return photo_duty.before_leaving(self, self.db, self.user, self._photo_root(), what)

    def add_photos_to_case(self) -> None:
        """„Dodaj fotografije ovom slučaju…”: photos without a case, the ones tied to this case first."""
        if not self.shows("photo_assign"):
            return
        number, _why = casenum.check(self._case_number_text())
        if number is None:
            return
        from .photo_suggestions import SuggestionsDialog
        SuggestionsDialog(self._photo_root(), self.db, self.user, self, target=number.text()).exec()
        photo_duty.refresh_counters()
        self._reload_photo_index()

    def set_photo_duty(self, on: bool) -> None:
        """Administrator: „Obavezno dodeljivanje fotografija” on or off (counts from the moment it is turned on)."""
        if not self.shows("settings"):
            return
        if on == photo_duty.required(self.db):
            return
        from .. import photo_store
        photo_store.set_required(self.db.conn, on)
        photo_duty.refresh_counters()
        self.statusBar().showMessage(
            "Obavezno dodeljivanje fotografija je uključeno: važi za fotografije snimljene od sada." if on else
            "Obavezno dodeljivanje fotografija je isključeno.", 10_000)

    def _reload_photo_index(self) -> None:
        from .. import sources
        root = self._photo_root()
        folders = sources.current(sources.PHOTOS)              # v0.66: every photo folder of the list
        for idx in ([photo_files.FolderIndex.for_folder(f) for f in folders] if folders else
                    [photo_files.FolderIndex.for_root(root)] if root else []):
            try:
                idx.reload()                                   # decisions show in the panel at once
            except Exception:
                pass
        self.refresh_photos()
        self.photo_panel.reload()

    def refresh_photos(self):
        # v0.48: the linked regular case also shows the material of its ex tempore case (labelled with that
        # number); the ex tempore case shows only its own
        role, other = self.db.et_link(getattr(self, "case_id", None))
        also = casenum.saved_text((other or {}).get("case_number")) if role == "main" else ""
        self.photo_panel.set_case(self._case_number_text(), also)
        if hasattr(self, "slide_panel"):
            self.slide_panel.set_case(self._case_number_text(), also)

    def _photo_count(self, n: int):
        self.photo_title.setText(f"<b>Fotografije ({n})</b>" if n else "<b>Fotografije</b>")

    # ------------------------------------------------------------ source folders (v0.66)
    def _load_sources(self) -> None:
        """The lists „Folderi fotografija” / „Folderi preparata” into memory; a folder still set the v0.65 way
        (one setting) becomes the first folder of its list."""
        from .. import sources
        try:
            with self.db.conn:
                sources.migrate(self.db.conn)
        except Exception:
            pass
        try:
            sources.load(self.db.conn, self.settings)
        except Exception:
            pass

    def _reload_sources(self) -> None:
        """The lists again, with this computer's own folder setting as it is now (it applies to the migrated
        folder only)."""
        from .. import sources
        try:
            sources.load(self.db.conn, self.settings)
        except Exception:
            pass

    def _sources_changed(self) -> None:
        """A folder was added, removed, renamed or given to another computer (here or on another PC)."""
        self.photo_panel.set_root(self._photo_root())
        if hasattr(self, "slide_panel"):
            self._update_slide_index()
            self.slide_panel.set_source(self.slide_index, self._slide_root())

    def _photo_root(self) -> str | None:
        """The main photo folder (v0.66, Folderi fotografija); before the lists: the folder on this computer (if
        set) wins over the department folder in the shared database."""
        from .. import sources
        self._reload_sources()
        main = sources.main_folder(sources.current(sources.PHOTOS))
        if main is not None:
            return main.where
        from ..indexshare import local_path            # v0.53: a folder of this very PC is read from its disk
        return local_path(self.settings.value(photo_files.SETTING_KEY, "") or self.db.setting(photo_files.SETTING_KEY))

    def _source_dialog(self, kind: str) -> None:
        from .. import sources
        from .source_folders import SourceFoldersDialog
        dlg = SourceFoldersDialog(self.db, kind, self.user, parent=self, sharing=getattr(self, "index_sharing", None))
        dlg.exec()
        if dlg.changed:
            sources.load(self.db.conn, self.settings)
            self._sources_changed()
            if kind == sources.SLIDES:
                self.index_slides()

    def choose_photo_folder(self):
        if not self._settings_allowed():
            return
        from .. import sources
        self._source_dialog(sources.PHOTOS)

    # ------------------------------------------------------------ scanned slides (v0.31)
    def _slide_count(self, n: int):
        self.slide_title.setText(f"<b>Preparati ({n})</b>" if n else "<b>Preparati</b>")

    def _slide_root(self) -> str | None:
        """The first slide folder (v0.66, Folderi preparata): the panels only ask whether there is one; each
        slide carries its own folder. Before the lists: this computer's folder, else the department folder."""
        from .. import sources
        self._reload_sources()
        got = sources.current(sources.SLIDES)
        if got:
            return got[0].where
        from ..indexshare import local_path
        return local_path(self.settings.value(slide_files.SETTING_KEY, "") or self.db.setting(slide_files.SETTING_KEY))

    def choose_slide_folder(self):
        if not self._settings_allowed():
            return
        from .. import sources
        self._source_dialog(sources.SLIDES)

    def _update_slide_index(self) -> None:
        """One index per slide folder (SlideSet) once there is a list; the single index of v0.65 before."""
        from .. import sources
        got = sources.current(sources.SLIDES)
        index = getattr(self, "slide_index", None)
        if got:
            if not isinstance(index, slide_files.SlideSet):
                self.slide_index = slide_files.SlideSet(shared=self.db.conn)
            self.slide_index.set_folders(got)
        elif index is None or isinstance(index, slide_files.SlideSet):
            self.slide_index = self._open_slide_index()
        self._slide_queue = [s for s in getattr(self, "_slide_queue", []) if s is None or
                             any(f.id == s for f in got)]

    def index_slides(self):
        """Reads labels of newly scanned slides in the background (each slide once, for all PCs): one folder at a
        time, every folder of the list that this computer indexes (v0.66)."""
        if getattr(self, "_indexing_off", False):        # a window being shut down (tests: one left open)
            return
        sharing = getattr(self, "index_sharing", None)
        index = self.slide_index
        queue = self.__dict__.setdefault("_slide_queue", [])
        if isinstance(index, slide_files.SlideSet):
            for f in index.folders():
                slot = f"slides-{f.id}"
                if f.id not in queue and (sharing is None or sharing.may_index_slides(slot)):
                    queue.append(f.id)
        elif self._slide_root() and None not in queue:
            if sharing is None or sharing.may_index_slides():
                queue.append(None)
        self._next_slide_job()

    def _next_slide_job(self) -> None:
        queue = self.__dict__.setdefault("_slide_queue", [])
        if self._index_busy or not queue or getattr(self, "_indexing_off", False):
            return
        src = queue.pop(0)
        index = self.slide_index
        if src is None:
            root, known = self._slide_root(), index.known()
        else:
            f, part = index.folder_of(src), index.index_of(src)
            if f is None or part is None:
                self._next_slide_job()
                return
            root, known = f.where, part.known()
        if not root:
            return
        self._index_busy, self._index_src = True, src
        self._index_pool.start(IndexJob(root, known, self._index_sig, src=src))

    def _open_slide_index(self):
        """The slide index file on this computer (v0.41), filled from and sharing manual assignments with the
        department database; the department database alone if the file cannot be opened."""
        from .. import localindex
        try:
            return slide_files.SlideIndex(localindex.connect(localindex.SLIDES), shared=self.db.conn)
        except Exception:
            return slide_files.SlideIndex(self.db.conn)

    def _slide_found(self, folder, read):
        try:
            self.slide_index.record_read(folder, read)
        except ValueError:                     # v0.66: its folder was taken out of the list during the pass
            pass

    def _slide_index_done(self, n, err):
        self._index_busy = False
        src = getattr(self, "_index_src", None)
        if not err and getattr(self, "index_sharing", None) is not None:
            self.index_sharing.slide_pass_done(n, src)      # v0.53: publish for the other PCs
        if not err and n < 200:                # nothing left to read: everything in the folder is indexed
            try:
                self.db.set_setting(slide_files.DONE_KEY, datetime.now().isoformat(timespec="seconds"))
            except Exception:
                pass
        queue = self.__dict__.setdefault("_slide_queue", [])
        if n:
            self.slide_panel.reload()
            if n >= 200 and src not in queue:  # first run over an old archive: continue in small steps
                queue.append(src)
        if queue:
            QTimer.singleShot(1000, self, self._next_slide_job)

    def show_indexing(self, tab: int = 0):
        from .indexing import IndexingDialog
        IndexingDialog(self._photo_root(), self._slide_root(), self.slide_index, self.index_slides,
                       db=self.db, tab=tab, parent=self,
                       can_reread=self.shows("reread_labels"),
                       sharing=getattr(self, "index_sharing", None), can_admin=self.shows("folders"),
                       user=self.user).exec()
        self.slide_panel.reload()
        self.refresh_photos()
        photo_duty.refresh_counters()

    def show_photo_suggestions(self):
        """v0.63: photos offered a case by time, active case or burst, and photos whose sources disagree."""
        from .photo_suggestions import SuggestionsDialog
        SuggestionsDialog(self._photo_root(), self.db, self.user, parent=self).exec()
        photo_duty.refresh_counters()
        self._reload_photo_index()

    def show_unassigned_slides(self):
        root = self._slide_root()
        if not root:
            self.choose_slide_folder()
            return
        UnassignedDialog(self.slide_index, root, self.slide_panel.viewer,
                         self.user.username if self.user else None, parent=self).exec()
        self.slide_panel.reload()

    def show_check_slides(self):
        root = self._slide_root()
        if not root:
            return
        from .slides import CheckDialog
        CheckDialog(self.slide_index, root, self.slide_panel.viewer,
                    self.user.username if self.user else None, parent=self).exec()
        self.slide_panel.reload()

    def _reassign_slide(self, folder):
        if ask_reassign(self, self.slide_index, folder, self.user.username if self.user else None):
            self.slide_panel.reload()

    def choose_slide_viewer(self):
        if not self._settings_allowed():
            return
        from PySide6.QtWidgets import QFileDialog
        current = self.settings.value(slide_files.VIEWER_KEY, "")
        found = slide_files.find_slideviewer(current or None)
        box = QMessageBox(self)
        box.setWindowTitle("Program za preparate")
        box.setText(f"Preparati se otvaraju u: <b>{found or 'programu koji Windows ima za .mrxs'}</b>"
                    + ("<br>(izabran ručno na ovom računaru)" if current else "<br>(pronađen sam)" if found else ""))
        pick = box.addButton("Izaberi SlideViewer.exe…", QMessageBox.ActionRole)
        auto = box.addButton("Traži sam", QMessageBox.ResetRole) if current else None
        box.addButton(QMessageBox.Close)
        box.exec()
        if box.clickedButton() is pick:
            exe, _ = QFileDialog.getOpenFileName(self, "SlideViewer", str(found.parent) if found else "",
                                                 "Program (*.exe)")
            if exe:
                self.settings.setValue(slide_files.VIEWER_KEY, str(Path(exe)))
        elif auto is not None and box.clickedButton() is auto:
            self.settings.remove(slide_files.VIEWER_KEY)
        self.slide_panel.viewer = self.settings.value(slide_files.VIEWER_KEY, "") or None

    def _patient_pick(self, li, _prev=None):
        if li is not None:
            self.patient_view.setPlainText(self.db.full_report(li.data(Qt.UserRole)))

    def _patient_open(self, li):
        cid = li.data(Qt.UserRole)
        if li.data(Qt.UserRole + 1) is False:      # a colleague's signed report: read here, never opened
            self.statusBar().showMessage("Nalaz kolege je samo za čitanje – tekst je prikazan ispod liste.", 6000)
            return
        if cid != self.case_id and self._confirm_discard():
            self.open_case(cid)

    def delete_case(self):
        if self.case_id is None:
            return
        question = f"Trajno obrisati slučaj {self.f_case.text()}?"
        try:
            orders = [o for o in self.db.lab.for_case(self.case_id) if o["status"] in lab_register.OPEN]
        except Exception:  # noqa: BLE001 - the question is asked without the note
            orders = []
        if orders:
            question += (f"\n\nSlučaj ima otvorenih narudžbenica za laboratoriju: {len(orders)}. One koje laboratorija "
                         "još nije preuzela biće otkazane, a one koje su u radu ostaju na tabli laboratorije.")
        if QMessageBox.question(self, "Brisanje", question) != QMessageBox.Yes:
            return
        if not self.can("delete"):
            return
        try:
            self.db.delete(self.case_id, self.user)
        except (ConflictError, AuthError) as e:
            QMessageBox.warning(self, "Brisanje", str(e))
            return
        self.has_lock = False
        self.dirty = False
        self.refresh_case_list()
        self.new_case(ask=False)

    def copy_report(self, silent=False):
        QGuiApplication.clipboard().setText(self.report_text(draft_mark=True))
        if not silent:
            self.statusBar().showMessage("Izveštaj kopiran u clipboard.", 3000)

    def _export(self, ext, content):
        default = (self.f_case.text().strip() or "izvestaj").replace("/", "-") + ext
        start = str(Path(self.settings.value("export_dir", str(Path.home()))) / default)
        path, _ = QFileDialog.getSaveFileName(self, "Izvoz", start, f"*{ext}")
        if not path:
            return
        Path(path).write_text(content, encoding="utf-8", newline="")
        self.settings.setValue("export_dir", str(Path(path).parent))
        self.statusBar().showMessage(f"Sačuvano: {path}", 4000)

    def export_meta(self) -> dict:
        """What an export of the open case carries: meta(), and for a signed report the text it was signed with, so
        the exported text is the signed one and is never rendered again with today's settings (C38, SG1)."""
        meta = self.meta()
        signed = tv_ui.signed_text(self)
        if signed:
            meta["signed_text"] = signed
        return meta

    def export_json(self):
        if self.can("export"):
            self._export(".json", export.to_json(self.protocol, self.answers, self.export_meta()))

    def export_hl7(self):
        if self.can("export"):                        # SG1: the HL7 message of a signed report = the signed text
            self._export(".hl7", export.to_hl7(self.protocol, self.answers, self.export_meta()))

    def export_naaccr(self):
        from .. import naaccr
        if not self.can("export"):
            return
        if self.case_id is None:
            QMessageBox.information(self, "Registar za rak", "Prvo sačuvajte i finalizujte slučaj.")
            return
        try:
            msg = naaccr.build_message(self.db, self.case_id, self.protocols)
        except naaccr.ExportError as e:
            QMessageBox.warning(self, "Registar za rak", str(e))
            return
        prev = naaccr.last_export(self.db, self.case_id)
        if prev and QMessageBox.question(self, "Registar za rak",
                                         f"Ovaj slučaj je već izvezen za registar ({prev[:16].replace('T', ' ')}). "
                                         "Izvesti ponovo?") != QMessageBox.Yes:
            return
        default = (self.f_case.text().strip() or "slucaj").replace("/", "-") + "_registar.hl7"
        start = str(Path(self.settings.value("export_dir", str(Path.home()))) / default)
        path, _ = QFileDialog.getSaveFileName(self, "Registar za rak", start, "*.hl7")
        if not path:
            return
        try:                             # RG1: the file and the mark „sent” together, or neither
            naaccr.write_export(self.db, path, msg, [self.case_id], self.user)
        except (OSError, *storage.Errors) as e:
            QMessageBox.warning(self, "Registar za rak", f"Datoteka nije sačuvana: {e}")
            return
        self.settings.setValue("export_dir", str(Path(path).parent))
        self.statusBar().showMessage(f"Sačuvano za registar: {path}", 4000)

    def show_registry(self):
        if not self.can("registry"):           # a period holds every pathologist's cases: administrator only
            return
        from .registry import RegistryDialog
        RegistryDialog(self.db, self.protocols, self.user, self).exec()

    # ------------------------------------------------------------ case list
    def refresh_case_list(self):
        from ..frozen import list_label
        bar = self.case_list.verticalScrollBar()
        top = bar.value()                              # v0.52: a live refresh keeps the user's place in the list
        self.case_list.setUpdatesEnabled(False)
        self.case_list.clear()
        locks = self.db.locks()
        self._list_locks = set(locks)                  # _heartbeat: a lock that runs out redraws the list
        for c in wl_ui.rows(self):         # own cases (administrator: all), narrowed by the chosen worklist
            p = self.protocols.get(c["protocol_id"])
            pname = p.title.split("–")[0].strip() if p else c["protocol_id"]
            mark = "✔" if c["status"] == "final" else "✎"
            lk = locks.get(c["id"])
            if lk and c["status"] != "final" and not (self.user and lk["username"] == self.user.username
                                                      and lk["host"] == self.db.host):
                mark = "🔒"
            number, note = list_label(c)                 # v0.48: both numbers of a linked case, ET stage
            li = QListWidgetItem(f"{mark}{wl_ui.list_mark(self, c)} {number}  ·  {c['patient_id'] or ''}\n"
                                 f"    {pname}, {c['updated_at'][:10]}"
                                 + (f"  ·  {note}" if note else "") + wl_ui.list_note(self, c))
            li.setData(Qt.UserRole, c["id"])
            self.case_list.addItem(li)
            if c["id"] == self.case_id:
                li.setSelected(True)
        bar.setValue(min(top, bar.maximum()))
        self.case_list.setUpdatesEnabled(True)

    def _search_edited(self, _text=""):
        """The user typed in the search (Qt sends textEdited just before textChanged)."""
        self._search_typed = True
        self._search_timer.start()

    def _search_changed(self, _text=""):
        if self._search_typed:                         # typing: the timer reads the list after the pause
            self._search_typed = False
            return
        self._search_timer.stop()                      # set by the program: at once
        self.refresh_case_list()

    def _open_from_list(self, li):
        cid = li.data(Qt.UserRole)
        if cid == self.case_id or not self._confirm_discard():
            return
        self.open_case(cid)

    def open_case(self, cid: int):
        c = self.db.get(cid)
        if not c:
            return
        if not opens_case(self.user, c):       # e.g. given to a colleague since the list was filled
            self.statusBar().showMessage("Ovaj slučaj je dodeljen drugom korisniku.", 6000)
            QTimer.singleShot(0, self, self.refresh_case_list)
            return
        if c["protocol_id"] not in self.protocols:
            QMessageBox.critical(self, "Greška", f"Protokol {c['protocol_id']} nije dostupan.")
            return
        if self.case_id is not None and cid != self.case_id and not self._leave_ok():
            return                                     # v0.63: photos to give to cases first
        self._drop_lock()
        self.from_order = None
        live_ui.case_opened(self)
        same_case = cid == self.case_id
        if not same_case:
            dictation_ui.leave_case(self)              # v0.51
        self.case_id, self.status, self.answers = cid, c["status"], c["answers"]
        self._loaded_answers = copy.deepcopy(c["answers"])     # L4: what the store held when the case was loaded
        self._loaded_row = {k: c.get(k) for k in self.LOADED_FIELDS}
        self.case_row = {k: c.get(k) for k in ("created_by", "prepared_by", "finalized_by", "finalized_at",
                                               "assigned_to", "rev", "status", "version", "amend_reason",
                                               "et_stage")}
        self.case_row["addenda_count"] = len(self.db.addenda(cid))
        if c["status"] != "final" and self.can("edit"):
            self._take_lock()
        if c["status"] == "final":
            m = re.search(r"^Elektronski potpisao: .*$", c.get("report_text") or "", re.M)
            if m:
                self.case_row["signature"] = m.group(0)
        for w, k in ((self.f_case, "case_number"),
                     (self.f_pid, "patient_id"), (self.f_path, "pathologist")):
            w.blockSignals(True)
            w.setText(c[k] or "")
            w.blockSignals(False)
        self._set_assigned(c.get("assigned_to"))
        self._set_frozen_box()
        self.f_protocol.setCurrentIndex(self.f_protocol.findData(c["protocol_id"], Qt.UserRole))
        self._set_form()
        self.dirty = False
        self._apply_status()
        self.refresh_patient_cases()
        self.refresh_photos()
        self._lab_refresh(reset=not same_case)
        self._gross_shown(c["case_number"])            # v0.63: the case at the grossing table

    def _register_children(self) -> None:
        """LK1, LK2 (fix group 6): every window this reporting window opened is registered with it (lockguard), so
        it locks in place and closes with it. The attributes are the ones the show_… functions keep."""
        for name in ("_imaging_win", "_gyn_win", "_nuclear_win", "_lab_board", "_scanner_board", "_imaging_board",
                     "_search_win"):
            w = getattr(self, name, None)
            if w is not None and lockguard._alive(w):
                lockguard.register(w, self)
        lockguard.adopt(self)

    def _is_program_window(self) -> bool:
        return lockguard.owner_of(self) is None and not getattr(self, "grossing", False)

    def _save_quietly(self) -> bool:
        """The open case goes to the database as a draft without a question; True when nothing is left unsaved."""
        if not (self.dirty and self.status != "final"):
            return True
        if not (self.f_case.text().strip() and self.can("edit")):
            return False
        was, self._locked = self._locked, False
        try:
            return bool(self.save("draft", quiet=True)) and not self.dirty
        except Exception:  # noqa: BLE001 - the database away: the draft is kept on this PC instead
            return False
        finally:
            self._locked = was

    def _keep_for_close(self, mode: str) -> bool:
        """A quiet close (lock, a locked owner, forced update): the open case is saved, or else kept on this PC and
        offered back at the next sign-in (update_ui.keep_report_draft). False only when it could be kept nowhere
        and this is not a forced restart (then nothing typed is thrown away: the window stays)."""
        if self._save_quietly():
            return True
        if update_ui.keep_report_draft(self, last_resort=mode == lockguard.QUIET_RESTART):
            return True
        if mode == lockguard.QUIET_RESTART:
            self.dirty = False
            return True
        return False

    def closeEvent(self, e):
        mode = lockguard.quiet_mode(self)     # locked, closing with a locked owner, or restarting: nobody is asked
        self._register_children()
        if not lockguard.close_owned(self, mode):   # LK1, LK2: every child window first, quietly when there is a mode
            e.ignore()                              # a child refused (asked and stayed, or its draft kept nowhere)
            return
        if mode:
            if not self._keep_for_close(mode):
                e.ignore()                          # its own draft could be kept nowhere: it stays (and the lock)
                return
            self._locked = True                     # no question and no photo duty below: closed for the program
        elif not self._leave_ok("zatvorite prozor"):
            e.ignore()                           # v0.63: photos to give to cases first
            return
        if self._locked or self._confirm_discard():
            program = self._is_program_window()
            if program:
                # closing (a restart stays a restart); a lock is read from the windows and never stored here, or
                # the program would count as locked after this window is gone
                restarting = lockguard.program_state() == lockguard.QUIET_RESTART
                lockguard.set_program_state(lockguard.QUIET_RESTART if restarting else lockguard.QUIET_CLOSE)
            try:
                self._close_cleanup()
            finally:
                if program and lockguard.program_state() == lockguard.QUIET_CLOSE:
                    lockguard.set_program_state(None)       # "closing" lasts while the window closes
            e.accept()
        else:
            e.ignore()

    def _close_cleanup(self) -> None:
        """What every accepted close does: the edit lock let go, the day's copy, the grossing table cleared."""
        try:
            self._drop_lock()
        except Exception:  # noqa: BLE001 - network gone: the lock expires by itself
            pass
        if self.user is not None and self.backups.active and self.backups.folder and self.backups.needed():
            try:
                self.backups.run("auto")
            except BackupError:
                pass
        self._gross_shown("")                # v0.63: nothing is open at the grossing table any more
        for f in self._spare_forms:          # finding 5: the forms kept for later cases go with the window
            f.deleteLater()
        self._spare_forms = []

    # ------------------------------------------------------------ results of the laboratory in the report (v0.38)
    def report_editable(self) -> bool:
        """Whether the report of the open case can be changed now: not signed, not held by a colleague."""
        return self.status != "final" and self.lock_holder is None and self.can("edit")

    def set_case_section(self, key: str, value, dirty: bool = True) -> None:
        """A section that belongs to the case (case_sections) is written into its answers, or taken out when
        the value is empty. It is saved with the case, as the answers of the form are. dirty=False: rows that
        came by themselves from finished orders – they alone do not ask for a save; they are saved with the
        next one."""
        if not self.report_editable():
            return
        if value:
            self.answers[key] = value
        else:
            self.answers.pop(key, None)
        if dirty:
            self.dirty = True
        self._update_title()
        self.update_preview()

    def refresh_ihc(self) -> None:
        """The section „Imunohistohemija” of the form shows the rows of the case as the orders stand now: grey
        while the laboratory works, open for the result once the order is finished and the report can be
        changed (v0.49)."""
        section = getattr(self, "ihc_section", None)
        if section is None or self.form is None:
            return
        value = case_sections.ihc_value_of(self.answers)
        rows = IHC.rows_of(value) if IHC.is_v2(value) else []
        panel = getattr(self, "lab_panel", None)
        states = IHC.states(panel.orders if panel is not None else [])
        visible = (self.form.filter is None and not getattr(self, "grossing", False) and self.shows("ihc_results")
                   and not case_sections.frozen_active(self.answers))
        section.set_rows(rows, states, self.report_editable(), visible)
        from . import lot_checks as lot_ui          # L2: „lot nije verifikovan” under a row (never blocks)
        lot_ui.mark_section(section, self.db, panel.orders if panel is not None else [])

    def _ihc_changed(self) -> None:
        """A result typed in the section goes into the answers of the case (saved with Ctrl+S)."""
        if not self.report_editable():
            return
        old = case_sections.ihc_value_of(self.answers)
        value = IHC.value(self.ihc_section.rows(), IHC.dropped_of(old), IHC.dropped_lines_of(old))
        if value != case_sections.ihc_value_of(self.answers):
            self.set_case_section(case_sections.IHC_KEY, value)

    def case_addenda(self) -> list[dict]:
        """The signed addenda of the open case (what they reported of the laboratory's results)."""
        if self.case_id is None:
            return []
        return self.db.addenda(self.case_id)

    # ------------------------------------------------------------ laboratory orders (v0.34)
    def lab_case(self) -> dict | None:
        """What an order for the laboratory takes from the open case; the strip asks for it right before sending.
        A new or changed case is saved first, so that an order always belongs to a case that is in the database.
        None: nothing can be ordered now (the reason was shown)."""
        title = "Dodatna obrada materijala"
        if not self.f_case.text().strip():
            QMessageBox.warning(self, title, "Unesite broj slučaja (PH broj) pre naručivanja.")
            self.f_case.setFocus()
            return None
        editable = self.status != "final" and self.lock_holder is None and self.can("edit")
        if self.case_id is None or (self.dirty and editable):
            if not editable or not self.save("draft"):
                return None
            if self.case_id is None:        # that save gave the case to a colleague: it left this screen
                QMessageBox.information(self, title, "Narudžbenica nije poslata: slučaj više nije kod vas.")
                return None
        try:
            c = self.db.get(self.case_id)
        except Exception as e:  # noqa: BLE001 - the share is away
            QMessageBox.warning(self, title, f"Baza trenutno nije dostupna ({e}). Pokušajte ponovo.")
            return None
        if c is None:
            QMessageBox.warning(self, title, "Ovaj slučaj je u međuvremenu obrisan.")
            return None
        who, name = c.get("assigned_to"), (c.get("pathologist") or "").strip()
        if who:
            u = self.db.users.get(who)
            name = u.display if u else name or who
        elif self.user is not None and self.user.can("lab_order"):
            who, name = self.user.username, self.user.display       # nobody is assigned: whoever orders
        return {"case_id": self.case_id, "case_number": (c["case_number"] or "").strip(),
                "patient_id": (c["patient_id"] or "").strip(), "organ": organ_name(self.protocols.get(c["protocol_id"])),
                "pathologist": name, "pathologist_user": who}

    def _lab_refresh(self, reset: bool | None = None):
        """The strip follows the open case. reset: clear what was entered in it (another case was opened)."""
        if getattr(self, "lab_panel", None) is not None:
            self.lab_panel.set_case(self.case_id, reset)
        if getattr(self, "rfzo_strip", None) is not None:
            self.rfzo_strip.set_case(self.case_id)

    def _update_lab_count(self):
        """„Laboratorija (2)”: proposals that wait for this pathologist to confirm them."""
        n = 0
        if self.can("lab_order"):
            try:
                n = self.db.lab.waiting(self.user, self.db._own(self.user, "c."))
            except Exception:  # noqa: BLE001 - the share is away: the old number stays
                return
        self.lab_btn.setText("Laboratorija" + (f" ({n})" if n else "") + (" ▾" if self.lab_btn.menu() else ""))

    def show_lab_orders(self):
        if not (self.can("lab_order") or self.can("lab_propose")):
            return
        from .lab_orders import LabOverviewDialog
        d = LabOverviewDialog(self)
        d.exec()
        if self.lab_panel is not None:
            self.lab_panel.reload(force=True)
        self._update_lab_count()
        if d.open_case_id is not None and d.open_case_id != self.case_id and self._confirm_discard():
            self.open_case(d.open_case_id)
            self.refresh_case_list()

    def show_lab_board(self):
        """The administrator looks at (and works on) the laboratory's board without leaving the reports."""
        if not self.can("lab_work"):
            return
        from .lab_window import LabWindow
        board = getattr(self, "_lab_board", None)
        if board is None:
            board = self._lab_board = LabWindow(self.db, self.user, standalone=False, parent=self)
        lockguard.register(board, self)                  # LK2: the board and its windows close with this one
        board.reload(force=True)
        board.show()
        board.raise_()
        board.activateWindow()

    def show_scanner_board(self):
        """v0.62: the board of the Skener workplace (the Administrator looks at it from any computer)."""
        from .scanner_board import ScannerBoard, visible
        if not visible(self.user):
            return
        board = getattr(self, "_scanner_board", None)
        if board is None:
            board = self._scanner_board = ScannerBoard(self.db, self.user, standalone=False, parent=self,
                                                       index=self.slide_index)
        lockguard.register(board, self)
        board.reload()
        board.show()
        board.raise_()
        board.activateWindow()

    def show_imaging(self):
        """The administrator opens the window of the Centar za imidžing dijagnostiku without leaving the reports."""
        if self.user is not None and not self.user.can("imaging"):
            return
        from .imaging_window import ImagingWindow
        win = getattr(self, "_imaging_win", None)
        if win is None:
            win = self._imaging_win = ImagingWindow(self.db, self.user, standalone=False, parent=self)
        lockguard.register(win, self)
        win.refresh_list()
        win.show()
        win.raise_()
        win.activateWindow()

    def show_nuclear(self):
        """The administrator opens the Nuklearna medicina window without leaving the reports (NM-2)."""
        if self.user is not None and not self.user.can("nm_reopen"):
            return
        from .thyroid_window import ThyroidWindow
        win = getattr(self, "_nuclear_win", None)
        if win is None:
            win = self._nuclear_win = ThyroidWindow(self.db, self.user, standalone=False, parent=self)
        lockguard.register(win, self)                    # LK1: it locks and closes with the reporting window
        win.refresh_list()
        win.show()
        win.raise_()
        win.activateWindow()

    def show_gynecology(self):
        """The administrator opens the Ginekologija window without leaving the reports (v0.151.0)."""
        if self.user is not None and not self.user.can("orads_reopen"):
            return
        from .gyn_window import GynWindow
        win = getattr(self, "_gyn_win", None)
        if win is None:
            win = self._gyn_win = GynWindow(self.db, self.user, standalone=False, parent=self)
        lockguard.register(win, self)
        win.refresh_list()
        win.show()
        win.raise_()
        win.activateWindow()

    def show_imaging_board(self):
        """The Administrator's board of the biopsies ordered by the Centar za imidžing dijagnostiku."""
        if self.user is not None and not self.user.can("imaging_board"):
            return
        from .imaging_orders import ImagingBoard
        board = getattr(self, "_imaging_board", None)
        if board is None:
            board = self._imaging_board = ImagingBoard(self.db, self.user, parent=self)
        lockguard.register(board, self)
        board.reload(force=True)
        board.show()
        board.raise_()
        board.activateWindow()

    def show_lab_registry(self):
        if not self.can("lab_registry"):
            return
        from .lab_orders import LabRegistryDialog
        LabRegistryDialog(self.db, self).exec()

    def show_rfzo(self):
        from . import rfzo as rfzo_ui
        rfzo_ui.show_sheet(self, self.db, self.user)

    def show_rfzo_admin(self):
        from . import rfzo as rfzo_ui
        rfzo_ui.show_admin(self, self.db, self.user)

    def show_lot_checks(self):
        """„Verifikacija lotova…” (L2): a pathologist or the Administrator confirms what Imunolab entered."""
        from .. import lot_checks
        if not lot_checks.may_confirm(self.user):
            return
        from .lot_checks import LotChecksDialog
        LotChecksDialog(self.db, self.user, self).exec()
        from . import lot_checks as lot_ui
        lot_ui.refresh_menu(self)

    def show_lab_printers(self):
        if not self._settings_allowed():
            return
        from .lab_orders import LabPrintersDialog
        LabPrintersDialog(self.db, self.settings, self).exec()

    # ------------------------------------------------------------ edit locks (shared database)
    def _take_lock(self):
        holder = self.db.acquire_lock(self.case_id, self.user) if self.case_id is not None else None
        self.has_lock = holder is None and self.case_id is not None
        self.lock_holder = holder

    def _drop_lock(self):
        if self.has_lock:
            self.db.release_lock(self.case_id, self.user)
        self.has_lock = False
        self.lock_holder = None

    def _heartbeat(self):
        if dbguard.server_away():          # H1S: no read on the window's thread while the server is away (the edit
            return                         # lock is kept alive again at the first minute after it is back)
        try:
            if self.has_lock and not self.db.heartbeat(self.case_id, self.user):
                self.has_lock = False
                self.lock_holder = self.db.lock_holder(self.case_id, self.user) or {
                    "username": "?", "host": "?", "since": None}
                self._apply_status()
                QMessageBox.warning(self, "Slučaj je preuzet",
                                    "Drugi korisnik je preuzeo uređivanje ovog slučaja. Vaše nesačuvane izmene "
                                    "nisu upisane – kopirajte ih ako su vam potrebne (Kopiraj izveštaj).")
            elif self.lock_holder is not None and self.case_id is not None:
                if self.db.lock_holder(self.case_id, self.user) is None:     # colleague finished
                    if not self.dirty:
                        self.open_case(self.case_id)
            # the case list follows the shared database through live refresh (live.py: every save, lock and
            # release on any PC); the minute heartbeat reads it again only when a lock ran out without a release
            # (a PC that crashed or lost the network), which no write announces – one read of the small lock table
            if not self.search.hasFocus() and set(self.db.locks()) != getattr(self, "_list_locks", set()):
                self.refresh_case_list()
        except Exception as e:  # noqa: BLE001 - network hiccup: try again next minute
            self.statusBar().showMessage(f"Baza trenutno nije dostupna: {e}", 30_000)
            if dbguard.is_away(e):                 # RCN1: the program's one reconnect, only for a store error
                live_ui.reconnect(self.db)
            else:                                  # a fault of the program, not of the network: logged
                from .. import errorhook
                errorhook.log_exception(e, "otkucaj zaključavanja")

    def take_over(self):
        if self.case_id is None or self.user is None or not self.user.can("manage"):
            return
        h = self.lock_holder or {}
        if QMessageBox.question(self, "Preuzmi uređivanje",
                                f"Preuzeti slučaj od korisnika {h.get('display') or h.get('username')}"
                                f" (računar {h.get('host')})?\nNjegove nesačuvane izmene neće moći da se sačuvaju."
                                ) != QMessageBox.Yes:
            return
        try:
            self.db.acquire_lock(self.case_id, self.user, force=True)
        except AuthError as e:                       # C24: the store refuses too
            QMessageBox.warning(self, "Preuzmi uređivanje", str(e))
            return
        self.open_case(self.case_id)

    def _save_conflict(self, reason: str, text: str):
        box = QMessageBox(QMessageBox.Warning, "Izmene nisu sačuvane", reason, parent=self)
        box.setInformativeText("Vaš tekst izveštaja možete kopirati u clipboard i ponovo otvoriti slučaj.")
        copy = box.addButton("Kopiraj moj izveštaj", QMessageBox.AcceptRole)
        reload_ = box.addButton("Otvori aktuelnu verziju", QMessageBox.DestructiveRole)
        box.addButton("Zatvori", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is copy:
            QGuiApplication.clipboard().setText(text)
            self.statusBar().showMessage("Vaš izveštaj je kopiran u clipboard.", 5000)
        elif box.clickedButton() is reload_ and self.case_id is not None:
            self.dirty = False
            self.open_case(self.case_id)

    # ------------------------------------------------------------ search screen
    def show_search(self):
        if self.user is not None and not self.user.can("search"):
            return
        from .search import SearchWindow
        if not dbguard.opened(getattr(self, "_search_win", None)):      # OP1: a window that never opened is
            win = SearchWindow(self.db, self.protocols, self)              # not kept: the next click builds it
            if not dbguard.opened(win):                                    # again (the user was told)
                self._search_win = None
                return
            self._search_win = win
            self._search_win.openCase.connect(self._open_from_search)
        self._search_win.show()
        self._search_win.raise_()
        self._search_win.activateWindow()

    def _open_from_search(self, cid: int):
        if cid != self.case_id and self._confirm_discard():
            self.open_case(cid)
            self.raise_()
            self.activateWindow()

    # ------------------------------------------------------------ users
    def change_password(self):
        if ChangePasswordDialog(self.db.users, self.user, self).exec():
            self.statusBar().showMessage("Lozinka je promenjena.", 4000)

    def show_workplaces(self):
        """v0.52: the workplace role of every PC, the PCs that run Sinoptik now and the refresh interval."""
        if self.user is None or not self.user.can("manage"):
            return
        from .workplace import WorkplacesDialog
        WorkplacesDialog(self.db, self.user, self).exec()
        self.live.apply_interval()

    def show_users(self):
        if self.user is not None and self.user.can("manage"):
            UsersDialog(self.db.users, self.db, self, actor=self.user).exec()

    def _check_idle(self):
        if not self._locked and (datetime.now() - self.last_activity).total_seconds() > AUTO_LOCK_MINUTES * 60:
            self.lock()

    def lock(self):
        """Auto-lock / Ctrl+L: the open case stays as it was and unlocks with the password."""
        if self._locked or self.user is None:
            return
        self._locked = True
        self._register_children()
        lockguard.lock_owned(self)            # LK1, LK2: every child window stays as it is, unusable, until unlocked
        note = ""
        while True:
            d = LoginDialog(self.db.users, self, "Zaključano", locked_user=self.user, note=note)
            ok = d.exec()
            self.last_activity = datetime.now()
            if ok:
                self._locked = False
                lockguard.unlock_owned(self)
                live_ui.replay(self)          # L3: what other PCs changed during the lock is shown now
                return
            if self._close_from_lock():
                return
            # LOCK1: a draft here or in the BI-RADS / Ginekologija window could not be saved – the work stays on
            # the screen and the lock stays up over it: a cancelled lock never leaves the window usable
            note = LOCK_CLOSE_REFUSED

    def _close_from_lock(self) -> bool:
        """„Zatvori program” on the lock screen: every child window and the open case are saved as drafts or kept on
        this PC (offered back at the next sign-in), then everything closes without questions (closeEvent in the
        QUIET_LOCK mode). False only when a draft could be kept nowhere and its window stays (LK1, fix group 6)."""
        self.close()
        return not self.isVisible()

    def show_database(self):
        if self.user is None or not self.user.can("manage"):
            return
        from .. import storage
        from .storage_dialogs import DatabaseDialog
        if not self._confirm_discard():
            return
        self._drop_lock()
        cfg = self.config or storage.Config(self.db.path, encrypted=self.db.key is not None)
        d = DatabaseDialog(self.db, cfg, self.user, self)
        d.exec()
        if d.restart_needed:
            self._locked = True          # skip the discard question and backup on close
            self.close()
            QApplication.instance().quit()

    def show_dictation_compare(self):
        if not self._settings_allowed():
            return
        from .dictation_compare import CompareDialog
        CompareDialog(self).exec()

    def show_diagnostics(self):
        if not self._settings_allowed():
            return
        from .diagnostics import DiagnosticsDialog, run_check
        DiagnosticsDialog(run_check(self.db, self.backups, self, self.settings), self).exec()

    # ------------------------------------------------------------ backups
    def _build_status_widgets(self):
        self.backup_label = QLabel()
        self.backup_label.setContentsMargins(8, 0, 8, 0)
        self.statusBar().addPermanentWidget(self.backup_label)
        self._update_backup_label()

    def _update_backup_label(self):
        level, text = self.backups.status()
        self.backup_label.setText(text)
        theme.set_tone(self.backup_label, level)                  # v0.55: ok / warn / alarm from theme.py
        self.backup_label.setStyleSheet("" if level == "ok" else "font-weight: bold;")

    def auto_backup(self):
        from .backup_worker import run_auto              # PR B: the day's first copy in a worker thread
        run_auto(self)

    def show_backups(self):
        if self.user is None or not self._settings_allowed():
            return
        d = BackupDialog(self.backups, self.user, self)
        d.exec()
        self._update_backup_label()
        if d.restored:
            self.refresh_case_list()
            self.new_case(ask=False)
