"""Users, passwords and permissions (no Qt here, so it can be tested on its own).

Account levels (v0.33): administrator – everything; pathologist – creates, signs and exports, sees only own
cases and may change a report he signed for REOPEN_DAYS days; resident (lekar na specijalizaciji) – as the
pathologist, but cannot sign or export. "Own" case = created, prepared or signed by the user, or assigned
to him as the pathologist (cases.assigned_to).

Laboratory technician (v0.34): works in the second environment (the laboratory board, sinoptik/lab.py) and
sees no reports at all; the account is bound to a laboratory – Imunolab, Histolab or both (users.lab).

Grossing by the technician (v0.43): from the board the technician opens the reporting window in the grossing
mode – types the PH number, the patient ID, picks the protocol and (optionally) the pathologist of a new case,
and writes the Makroskopski opis; nothing else of a report. Any case is opened by its number or scanned code
(the list shows only the technician's own); a signed case is read-only. A new case left without a pathologist
is „nedodeljen” (assigned_to = UNASSIGNED) and every pathologist and resident sees it until one takes it.
CaseDB.save enforces the same limits (gross_change_error).

Labels and codes (v0.44): cassette labels, slide labels and the case code are printed only by the technician and
the administrator (print_labels, may_print_labels); the windows hide the actions and the print dialogs refuse too.

What each level sees (v0.45): UI_OPTIONS maps every option of the windows to the permissions it needs; the windows
show only what the level may use (ui_visible) and keep every check of the functions and the database.

Radiologist (Centar za imidžing dijagnostiku): the program opens only the imaging window (sinoptik/imaging.py,
ui/imaging_window.py) – BI-RADS reports of the centre, one report per breast; the level sees every report of the centre
and no pathology case at all. The administrator opens the same window from the reporting window.

Passwords are stored only as salted scrypt hashes (Python standard library). At least 10 characters;
5 wrong attempts lock the account for 5 minutes; new users and reset passwords must be changed at
the first sign-in. Windows sign-in: a user linked to a Windows account is signed in without the
Sinoptik password, but finalizing (signing) a report always asks for the Sinoptik password.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from . import storage

MIN_PASSWORD = 10
MAX_ATTEMPTS = 5
LOCK_MINUTES = 5
EMPTY_PASSWORD = "Upišite lozinku."          # RC1: an empty password is never a failed attempt
AUTO_LOCK_MINUTES = 15

ROLES = {"admin": "Administrator", "pathologist": "Patolog", "resident": "Lekar na specijalizaciji",
         "technician": "Laboratorijski tehničar", "radiologist": "Radiolog",
         "nuclear": "Lekar nuklearne medicine",                  # NM-2: Nuklearna medicina (thyroid.py)
         "gynecologist": "Ginekolog"}                            # O-RADS ultrazvuk (orads.py, 10 Dec 2026)
LAB_ROLE = "technician"       # this level opens the laboratory environment instead of the reporting one
RAD_ROLE = "radiologist"      # this level opens the imaging window (Centar za imidžing dijagnostiku) only
NM_ROLE = "nuclear"           # this level opens the Nuklearna medicina window (thyroid ultrasound) only
GYN_ROLE = "gynecologist"     # this level opens the O-RADS ultrasound window only (orads.py)
USER_LABS = {"imuno": "Imunolab", "histo": "Histolab", "both": "Imunolab i Histolab",
             "cyto": "Citologija"}           # cyto: the cytology bench (3 Dec 2026, cyto_bench.py)
# Levels that are no longer offered (v0.33). An account that still has one can sign in, sees no cases and
# changes nothing until the administrator gives it one of the levels above.
RETIRED_ROLES = {"readonly": "Samo čitanje (ukinuto)"}
REOPEN_DAYS = 3               # a pathologist may change a report he signed for this many days

# action -> roles allowed
PERMISSIONS = {
    "read": {"admin", "pathologist", "resident", "readonly"},
    "edit": {"admin", "pathologist", "resident"},
    "finalize": {"admin", "pathologist"},
    "reopen": {"admin"},                  # change a signed report at any time
    "reopen_own": {"pathologist"},        # own signature, up to REOPEN_DAYS days after signing (may_reopen)
    "delete": {"admin", "pathologist"},   # a case that was never signed
    "delete_final": {"admin"},            # a signed case, also while it is being amended
    "export": {"admin", "pathologist"},   # Izvoz: JSON, HL7, cancer registry message of the open case
    "registry": {"admin"},                # cancer registry file for a period (all pathologists' cases)
    "see_all": {"admin"},                 # everyone else sees only own cases (sees_case)
    "settings": {"admin"},                # Podešavanja: folders, backups, diagnostics, dictation models
    "manage": {"admin"},
    "search": {"admin"},          # Pretraga (variables, report text, export): administrator only (v0.32)
    # laboratory orders (v0.34)
    "lab_order": {"admin", "pathologist"},     # sends an order to the laboratory, confirms a resident's proposal
    "lab_propose": {"resident"},               # proposes; the laboratory gets it when a pathologist confirms
    "lab_work": {"admin", "technician"},       # the laboratory board: takes over, predicts, finishes
    "lab_catalog": {"admin", "technician"},    # the lists of analyses and antibodies
    "lab_registry": {"admin"},                 # the register (Excel) and the laboratories' printers
    # v0.60.1: the laboratory enters an order a doctor wrote by hand on a paper Uputnica (its own laboratory only)
    "lab_paper": {"admin", "technician"},
    # antibody usage, „Potrošnja antitela” (Imunolab technician – lab.user_labs – and the administrator)
    "lab_usage": {"admin", "technician"},
    "chem_manage": {"admin"},                  # L13: edits the chemicals register (chemicals.py; also named users)
    # „Stope pozitivnosti…” (positivity.py): IHC marker positivity rates of signed cases, no counts per person
    "positivity": {"admin", "pathologist"},
    "eqa_manage": {"admin"},                   # L9: the EQA register (eqa.py; also the users the Admin names)
    # grossing by the laboratory technician (v0.43)
    "gross": {"admin", "pathologist", "resident", "technician"},   # writes the Makroskopski opis
    "gross_only": {"technician"},              # ... and nothing else of a report (CaseDB.save checks it)
    "gross_any_case": {"technician"},          # opens any case by its number or code, for the grossing
    "see_unassigned": {"pathologist", "resident"},   # sees the cases a technician left without a pathologist
    # labels and codes (v0.44): cassette labels, slide labels and the case code (bar code / QR) are printed only
    # by the laboratory technician and the administrator; the A4 gross sheet of others is printed without the code
    "print_labels": {"admin", "technician"},
    # printing (v0.46.1, Bojan 27 Nov 2026): the resident prints nothing – no gross sheet, no laboratory order
    "print": {"admin", "pathologist", "technician"},
    # slides (v0.62): who gives a scanned slide its case number (Preparati, Nerazvrstani); the technician only on
    # the Skener PC and only from an order card (scanner_orders.may_assign)
    "slide_assign": {"admin", "pathologist", "resident"},
    "scanner_work": {"admin", "pathologist", "resident", "technician"},   # the board „Narudžbenice za skener”
    # Spoljašnji materijal: receives FFPE material from outside the Institute and hands it to Histolab
    "external": {"admin", "technician"},
    # Centar za imidžing dijagnostiku: BI-RADS reports – writes, signs and prints them (every report of the centre)
    "imaging": {"admin", "radiologist"},
    "imaging_reopen": {"admin"},               # changes a signed BI-RADS report at any time
    "imaging_reopen_own": {"radiologist"},     # own signature, up to REOPEN_DAYS days (may_reopen)
    # biopsy orders of the centre (imaging_orders.py): written and printed with „imaging”; the laboratory accepts
    # the sample (the technician's own password); the tracking board is the Administrator's only (Bojan, 29 Nov)
    "imaging_receive": {"admin", "technician"},
    "imaging_board": {"admin"},
    # „Radiologija” in the reporting window: the signed BI-RADS reports of the case's patient, read only (Bojan)
    "imaging_view": {"admin", "pathologist", "resident"},
    # B2 (Bojan, 2 Dec 2026): the centre sees the SIGNED pathology report of the cases linked to its own orders
    "imaging_pathology_view": {"admin", "radiologist"},
    # Nuklearna medicina (thyroid.py, NM-2; Bojan, 2 Dec 2026): specialists and residents work there; a resident writes
    # drafts but only a specialist (or the administrator) signs, and residents print nothing. A resident has the
    # window only on a PC whose workplace role is Nuklearna medicina (workplace.ROLE_OPTIONS).
    "nm_report": {"admin", "nuclear", "resident"},
    "nm_sign": {"admin", "nuclear"},
    "nm_reopen": {"admin"},                    # changes a signed thyroid report at any time
    "nm_reopen_own": {"nuclear"},              # own signature, up to thyroid.REOPEN_DAYS days
    "nm_print": {"admin", "nuclear"},
    "nm_order": {"admin", "nuclear"},          # NM-3: the FNA order goes with the smears on paper (no resident)
    "sop_manage": {"admin"},                   # „Procedure (SOP)”: adds procedures and versions (sop.py)
    "nm_cytology_view": {"admin", "nuclear"},  # NM-4: the signed cytology of the department's own orders, read only
    "board_post": {"admin"},                   # „Oglasna tabla”: posts, withdraws and corrects notices (board.py)
    # „Arhiva kalupa i pločica” (archive.py): the laboratory files, issues and returns; doctors only look
    "archive_view": {"admin", "pathologist", "resident", "technician"},
    "archive_work": {"admin", "technician"},
    "konzilijum": {"admin", "pathologist", "resident"},   # Konzilijum (konzilijum.py): sees boards and conclusions
    "konzilijum_edit": {"admin", "pathologist"},          # ... puts cases on a meeting, orders them, the conclusion
    "second_look": {"admin", "pathologist"},   # „Drugo mišljenje” (second_look.py): asks, is asked, answers
    # „Izvoz za istraživanje…” (research.py): the Administrator always, a pathologist only when the Administrator named him
    "research_export": {"admin", "pathologist"},
    # LI-RADS CT/MR jetre (lirads.py, plan step 4, 10 Dec 2026): the radiologist specialist and the Administrator write,
    # sign and print; residents have no access (Bojan: "Specialists only, no residents"). Pathologists read the signed
    # reports in „Radiologija” with imaging_view, as BI-RADS (coordinator 10 Dec 2026).
    "lirads": {"admin", "radiologist"},
    "lirads_reopen": {"admin"},                # changes a signed LI-RADS report at any time
    "lirads_reopen_own": {"radiologist"},      # own signature, up to lirads.REOPEN_DAYS days
    # O-RADS ultrazvuk (orads.py; Bojan, 10 Dec 2026: radiologists and gynaecologists write it, "Specialists only,
    # no residents": residents have no access at all)
    "orads_report": {"admin", "radiologist", "gynecologist"},
    "orads_sign": {"admin", "radiologist", "gynecologist"},
    "orads_reopen": {"admin"},                 # changes a signed O-RADS report at any time
    "orads_reopen_own": {"radiologist", "gynecologist"},   # own signature, up to orads.REOPEN_DAYS days
    "orads_print": {"admin", "radiologist", "gynecologist"},
    # O-RADS MRI (v0.139.0, coordinator 10 Dec 2026): radiologists and the Administrator only, not the Ginekolog level
    "orads_mri": {"admin", "radiologist"},
    # v0.143.0: the order to pathology from an O-RADS report (biopsy or fluid) – who writes the report
    "orads_order": {"admin", "radiologist", "gynecologist"},
    "orads_pathology_view": {"admin", "radiologist", "gynecologist"},   # the signed report of their own orders
    # v0.151.0 (Bojan 15 Dec 2026): the workplace window „Ginekologija” (ui/gyn_window.py) with the diagram of the
    # uterus, tubes and ovaries (ui/uterus_map.py, gyn_map_store.py) – the gynaecologist and the Administrator
    "gyn_map": {"admin", "gynecologist"},
    # v0.145.0: the liver biopsy order from a LI-RADS observation and the signed pathology report of own orders
    "lirads_order": {"admin", "radiologist"},
    "lirads_pathology_view": {"admin", "radiologist"},
    "teaching": {"admin", "pathologist", "resident"},     # „Nastavna zbirka” (teaching.py): looks at the collection
    "teaching_add": {"admin", "pathologist"},             # ... adds cases, edits and removes own entries
    "logbook": {"admin", "pathologist", "resident"},      # „Dnevnik specijalizanta” (logbook.py): a resident their own
    "logbook_all": {"admin", "pathologist"},              # ... any resident's logbook
}
PRINT_REFUSED = "Lekar na specijalizaciji ne štampa. Štampa patolog (ili tehničar, administrator)."
# What each level sees (v0.45): an option of the windows -> the permissions of which any one lets the user use it.
# An option the level can never use is hidden (not greyed out); one the level may use but not in the present state
# (no case open, the report signed, ...) stays visible and disabled. The functions and CaseDB check the same
# permissions again, so hiding is never the only guard.
UI_OPTIONS = {
    # reporting window – toolbar
    "new_case": ("edit", "gross_only"),       # the technician starts a case in the Makroskopija window (v0.43)
    "save": ("edit", "gross_only"),
    "finalize": ("finalize",),
    "reopen": ("reopen", "reopen_own"),       # the pathologist: own signature, REOPEN_DAYS days (may_reopen)
    "addendum": ("finalize",),                # a signed addendum is signed like a report
    "history": ("read",),
    "search": ("search",),
    "suggest": ("edit",),
    "wording": ("edit", "gross_only"),      # v0.50: „Predlog…” next to Makroskopski / Mikroskopski opis
    "wording_model": ("edit", "gross_only"),  # „Prepiši mojim stilom”, once the administrator has set the model up
    "wording_settings": ("settings",),
    "phrases": ("edit", "gross_only"),        # Biblioteka fraza: the tab „Fraze” of „Predlog…”; own phrases: edit only
    "phrases_admin": ("manage",),             # Podešavanja → „Biblioteka fraza…”: approve, edit, retire, Excel
    "dictation_train": ("gross",),            # v0.51: „Treniraj…” next to the dictation – everyone who dictates
    "dictation_learning": ("settings",),      # „Učenje diktata…”: recording, schedule, models – administrator only        # learning, MKB-10 list, the model – administrator only (Bojan, 27 Nov)
    "organ_check": ("settings",),             # v0.67: „Provera organa na fotografijama…” – administrator only
    "report_view": ("edit",),                 # „Prikaz u izveštaju ▾”
    "frozen": ("edit", "gross_only"),         # the „Ex tempore” box (v0.48: the technician marks a new case too)
    "et_second_number": ("edit", "gross_only"),   # „Dodeli broj za redovnu obradu…” – whoever starts a new case
    "copy": ("read",),
    "export": ("export",),
    "registry": ("registry",),
    "delete": ("delete",),
    "labels": ("print_labels",),
    "case_code": ("print_labels",),
    "print": ("print",),                      # the whole „Štampa ▾” button (v0.46.1)
    "lab": ("lab_order", "lab_propose"),
    "lab_blocks": ("lab_order", "lab_propose"),   # „Dodaj kalup”: one IHC sending for several blocks (v0.56)
    "lab_board": ("lab_work",),
    "lab_registry": ("lab_registry",),
    "settings": ("settings",),
    "users": ("manage",),
    "database": ("manage",),
    "folders": ("settings",),                 # „Folder…” buttons of the photo and slide panels
    "takeover": ("manage",),                  # „Preuzmi uređivanje” of a case locked by a colleague
    # dialogs
    "reread_labels": ("manage",),             # Fotografije/Sken → „Pročitaj ponovo sve nalepnice…”
    "lab_confirm": ("lab_order",),            # overview of orders → „Potvrdi i pošalji”, „Odbij”
    "lab_hitno": ("lab_order",),              # schema 21: „Hitno” – only a pathologist or the administrator sets it
    # laboratory board (v0.47)
    "lab_devices": ("lab_catalog",),          # „Aparati…”: stainers and other devices
    "lab_stainer": ("lab_work",),             # „Stainer…” on an IHC card in „U radu”
    "lab_staining": ("lab_work",),            # „Na bojenju…”: a tick per antibody of an IHC card in „U radu” (v0.49)
    "lab_paper_order": ("lab_paper",),        # „Nova narudžbenica sa uputnice…” on the board (v0.60.1)
    "lab_usage": ("lab_usage",),              # „Potrošnja antitela…”, the slide marks 1/3 · 2/3 · cela, stock
    "nonconformance": ("lab_work",),          # L5: „Neusaglašenost…” / „Neusaglašenosti…” (nonconformance.py)
    "positivity": ("positivity",),            # Laboratorija ▾ → „Stope pozitivnosti…” (positivity.py)
    "archive": ("archive_view",),             # „Arhiva kalupa i pločica…” (archive.py): the board, a case's right-click
    "archive_menu": ("manage",),              # … and Laboratorija ▾ of the reporting window (the Administrator)
    # report form (v0.49)
    "ihc_results": ("lab_order", "lab_propose"),   # the section „Imunohistohemija”: rows of the ordered antibodies
    # workplace role of the PC (v0.52): parts a workplace may leave out (workplace.ROLE_OPTIONS)
    "dictation": ("gross",),                  # „🎤 Diktiraj” / „▶ Reprodukuj” above the long text fields
    "photos": ("read", "gross"),              # the grossing photos of the open case
    "slides": ("read",),                      # the scanned slides of the open case
    "indexing": ("read", "gross"),            # „Fotografije/Sken ▾”
    "photo_assign": ("gross",),               # v0.63: give photos to a case by hand (Predlozi, „Dodaj fotografije…”)
    "lab_grossing": ("gross",),               # „Makroskopija…” on the technician's board
    "workplaces": ("manage",),                # Podešavanja → „Radna mesta računara…”
    "scanner_board": ("scanner_work",),       # v0.62: „Narudžbenice za skener…” (the Skener PC's main window)
    # Spoljašnji materijal (external.py)
    "external_material": ("external",),       # „Spoljašnji materijal…”: the reception of outside material
    "external_senders": ("manage",),          # „Ustanove…”: the list of senders – administrator only
    "imaging": ("imaging",),                  # „Imidžing…”: the window of the Centar za imidžing dijagnostiku
    "imaging_receive": ("imaging_receive",),  # „Prijem biopsija…” on the laboratory board
    "imaging_board": ("imaging_board",),      # Laboratorija ▾ → „Biopsije iz Centra za imidžing…” (Administrator)
    "radiology": ("imaging_view",),           # the tab „Radiologija” of the reporting window (read only)
    "imaging_pathology": ("imaging_pathology_view",),   # B2: „Patologija” under the order in the imaging window
    "nuclear": ("nm_report",),                # NM-2: the Nuklearna medicina window (thyroid ultrasound, TI-RADS)
    "nm_print": ("nm_print",),                # its „Štampa ▾”
    "nm_order": ("nm_order",),                # NM-3: „Uputnica za punkciju (FNA)…” on a nodule card
    "nm_cytology": ("nm_cytology_view",),     # NM-4: the tab „Citologija” of the Nuklearna medicina window
    "nuclear_tab": ("imaging_view",),         # NM-4: the tab „Nuklearna medicina” of the reporting window (read only)
    "nuclear_admin": ("nm_reopen",),          # „Nuklearna medicina…” in the reporting window (the Administrator)
    "sop_manage": ("sop_manage",),            # „Procedure (SOP)”: „Nova procedura…”, „Nova verzija…” (all read)
    "rfzo_sheet": ("lab_work",),              # RFZO 4a: „RFZO usluge…” – the code sheet for BIRPIS
    "rfzo_admin": ("manage",),                # „RFZO šifre…”: codes per workplace and per event (Administrator)
    "board_post": ("board_post",),            # „Oglasna tabla”: „Novo obaveštenje…” (everyone reads)
    "konzilijum": ("konzilijum",),            # „Konzilijum ▾” → „Konzilijum…”, the strip on the case (konzilijum.py)
    "konz_edit": ("konzilijum_edit",),        # „Za konzilijum…”, add, remove, order, „Zaključak konzilijuma”
    "konz_boards": ("manage",),               # Podešavanja → „Konzilijumi…”: the boards (Administrator)
    "second_look": ("second_look",),          # „Drugo mišljenje ▾”, the strip on the case (second_look.py)
    "second_look_admin": ("manage",),         # Podešavanja → „Druga mišljenja…”, the rules (Administrator)
    "research_export": ("research_export",),  # Izvoz ▾ → „Izvoz za istraživanje…” (named pathologists, research.py)
    "lirads": ("lirads",),                    # „LI-RADS…” in the imaging centre window (lirads.py)
    "orads": ("orads_report",),               # O-RADS ultrazvuk: the gynaecologist's window, „O-RADS ultrazvuk…” (imaging)
    "orads_print": ("orads_print",),          # its „Štampa ▾”
    "orads_order": ("orads_order",),          # „Uputnica za patologiju…” on a lesion card and for the ascites
    "orads_pathology": ("orads_pathology_view",),   # „Patologija” tab of the O-RADS window (signed report, read only)
    "gyn_uterus_map": ("gyn_map",),           # v0.151.0: the diagram „Šema” of the Ginekologija window (uterus_map.py)
    "gynecology_admin": ("orads_reopen",),    # v0.151.0: „Ginekologija…” in the reporting window (the Administrator)
    "lirads_order": ("lirads_order",),        # „Uputnica za biopsiju…” on a LI-RADS observation (lirads_orders.py)
    "lirads_pathology": ("lirads_pathology_view",),   # „Patologija” tab of the LI-RADS window (signed, read only)
    "teaching": ("teaching",),                # „Nastavna zbirka ▾” → „Nastavna zbirka…” (teaching.py)
    "teaching_add": ("teaching_add",),        # „Dodaj u nastavnu zbirku…” on the open case
    "logbook": ("logbook",),                  # user menu → „Dnevnik specijalizanta…” (logbook.py)
}


def ui_visible(user: User | None, option: str) -> bool:
    """Whether the option is shown to the user at all (UI_OPTIONS), on this PC (v0.52: the workplace role of the
    PC must offer it too, workplace.allows). No users (tests, single-user use): all."""
    if user is None:
        return True
    from . import workplace
    return any(user.can(p) for p in UI_OPTIONS[option]) and workplace.allows(option, user)


LABEL_PRINT_REFUSED = "Nalepnice kasetica i pločica i kod slučaja štampa samo laboratorijski tehničar (ili administrator)."
OWNER_COLUMNS = ("created_by", "prepared_by", "finalized_by", "assigned_to")
UNASSIGNED = "*nedodeljen*"   # cases.assigned_to of a technician's case without a pathologist (no user has it)
UNASSIGNED_LABEL = "— nedodeljen (vidi svaki patolog) —"

USERS_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    username        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    full_name       TEXT NOT NULL,
    title           TEXT,                 -- dr, prof. dr ...
    role            TEXT NOT NULL,
    password_hash   TEXT NOT NULL,
    windows_account TEXT COLLATE NOCASE,
    active          INTEGER NOT NULL DEFAULT 1,
    must_change     INTEGER NOT NULL DEFAULT 1,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until    TEXT,
    last_signin     TEXT,
    created_at      TEXT NOT NULL,
    lab             TEXT                  -- laboratory technician: imuno | histo | both (v0.34)
);
"""


@dataclass
class User:
    id: int
    username: str
    full_name: str
    title: str
    role: str
    windows_account: str
    active: bool
    must_change: bool
    lab: str = ""                 # laboratory technician: imuno | histo | both | cyto

    @property
    def display(self) -> str:
        return f"{self.title} {self.full_name}".strip()

    @property
    def role_label(self) -> str:
        return ROLES.get(self.role) or RETIRED_ROLES.get(self.role, self.role)

    @property
    def level_label(self) -> str:
        """The level with the technician's laboratory: „Laboratorijski tehničar (Imunolab)”."""
        if self.role == LAB_ROLE and self.lab in USER_LABS:
            return f"{self.role_label} ({USER_LABS[self.lab]})"
        return self.role_label

    def can(self, action: str) -> bool:
        return self.role in PERMISSIONS.get(action, set())


class AuthError(Exception):
    pass


def require(user: User | None, *actions: str, what: str = "ova radnja") -> None:
    """The check of the store itself (C24, code review of v0.152.1): raises AuthError unless the user has one of the
    permissions. The windows hide what a level cannot use and test it too; the store refuses as well, so a window
    that forgets the test (or acts under the name of a user who left) cannot sign, delete or amend. user None (tests,
    single-user use without sign-in): allowed, as every other action."""
    if user is None or any(user.can(a) for a in actions):
        return
    raise AuthError(f"Nalog {user.display or user.username} ({user.role_label}) nema pravo: {what}.")


# ---------------------------------------------------------------- rules that depend on the case
def sees_case(user: User | None, case) -> bool:
    """Whether the user may see (list, open) the case. No users at all (tests, single-user use without
    sign-in): everything. `case` is a row or dict with the OWNER_COLUMNS."""
    if user is None or user.can("see_all"):
        return True
    if user.can("see_unassigned") and _get(case, "assigned_to") == UNASSIGNED:
        return True
    return any(_get(case, c) == user.username for c in OWNER_COLUMNS)


def may_print_labels(user: User | None) -> bool:
    """Cassette labels, slide labels and the case code (v0.44): the technician and the administrator. No users at
    all (tests, single-user use without sign-in): allowed, as every other action."""
    return user is None or user.can("print_labels")


def may_print(user: User | None) -> bool:
    """Any printing (v0.46.1): not the resident. No users at all: allowed, as every other action."""
    return user is None or user.can("print")


def opens_case(user: User | None, case) -> bool:
    """Whether the user may open the case typed or scanned by its number: what he sees, and for the
    laboratory technician any case (to write its Makroskopski opis; the case list still shows only his own)."""
    return sees_case(user, case) or (user is not None and user.can("gross_any_case"))


def _get(case, key):
    return case[key] if key in case.keys() else None


def gross_change_error(user: User | None, protocol, old: dict | None, meta: dict, answers: dict,
                       status: str) -> str | None:
    """Why the save is refused for a user who may change only the Makroskopski opis (laboratory technician),
    or None. old: the stored case (CaseDB.get) or None for a new case."""
    if user is None or not user.can("gross_only"):
        return None
    from . import gross
    if status != "draft":
        return "Laboratorijski tehničar ne potpisuje izveštaj."
    if not gross.applies(protocol):
        return "Ovaj protokol nema makroskopski opis."
    allowed = gross.gross_ids(protocol) | {gross.PARTS_KEY}      # a range: the boxes of the further numbers
    if old is None:
        extra = [k for k, v in answers.items() if v and not k.startswith("_") and k not in allowed]
        return f"Tehničar unosi samo makroskopski opis ({', '.join(sorted(extra)[:3])})." if extra else None
    if old.get("status") == "final":
        return "Slučaj je finalizovan – izmene nisu moguće."
    if old.get("protocol_id") != protocol.id:
        return "Protokol postojećeg slučaja menja patolog."
    # v0.48: the stage of an ex tempore case is a column, not an answer – the technician's „Makroskopija završena”
    # moves it from 'gross' to 'finding'; never back, and the mark itself (answers _ex_tempore) stays as it is
    from .case_sections import frozen_active
    was = old.get("et_stage") or ("finding" if frozen_active(old.get("answers")) else None)
    if "et_stage" in meta and (meta["et_stage"] or None) not in (was, "finding" if was else was):
        return "Ex tempore oznaku postojećeg slučaja menja patolog."
    for k in ("case_number", "patient_id", "pathologist"):
        if (meta.get(k) or "").strip() != (old.get(k) or "").strip():
            return "Broj slučaja, ID pacijenta i patologa postojećeg slučaja menja patolog."
    if "assigned_to" in meta and (meta["assigned_to"] or None) != (old.get("assigned_to") or None):
        return "Broj slučaja, ID pacijenta i patologa postojećeg slučaja menja patolog."
    before = old.get("answers") or {}
    for k in set(before) | set(answers):
        if k not in allowed and before.get(k) != answers.get(k):
            return "Tehničar menja samo makroskopski opis."
    return None


def reopen_deadline(finalized_at: str | None) -> datetime | None:
    """Until when the pathologist who signed may change the report himself."""
    try:
        return datetime.fromisoformat(finalized_at) + timedelta(days=REOPEN_DAYS) if finalized_at else None
    except ValueError:
        return None


def may_reopen(user: User | None, finalized_by: str | None, finalized_at: str | None,
               now: datetime | None = None) -> bool:
    """„Izmeni izveštaj”: the administrator always; a pathologist only for a report he signed himself,
    up to REOPEN_DAYS days after the signature. After that the administrator changes it, or the
    pathologist adds a signed addendum."""
    if user is None or user.can("reopen"):
        return True
    if not user.can("reopen_own") or not finalized_by or finalized_by != user.username:
        return False
    limit = reopen_deadline(finalized_at)
    return limit is not None and (now or _now()) <= limit


# ---------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    n, r, p = 2 ** 14, 8, 1
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, dk = stored.split("$")
        test = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt), n=int(n), r=int(r),
                              p=int(p), dklen=len(base64.b64decode(dk)))
        return hmac.compare_digest(test, base64.b64decode(dk))
    except (ValueError, TypeError):
        return False


def check_password_rules(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise AuthError(f"Lozinka mora imati najmanje {MIN_PASSWORD} znakova.")


def windows_accounts() -> list[str]:
    """The names of the account this program runs under, as the operating system itself knows them (C23, code
    review of v0.152.1): on Windows the „DOMAIN\\user” name (GetUserNameExW) and the plain user name (GetUserNameW),
    both read from the process token; elsewhere the name of the process's user id. Never from the environment:
    USERNAME, USER, LOGNAME and LNAME can be set by anybody before the program starts (a shortcut, a command
    window), and getpass.getuser() reads them first. Empty when the system does not say."""
    names: list[str] = []
    try:
        if os.name == "nt":
            names = _windows_token_names()
        else:
            import pwd
            names = [pwd.getpwuid(os.geteuid()).pw_name]
    except Exception:  # noqa: BLE001 - no name: no Windows sign-in, the sign-in dialog opens
        names = []
    out: list[str] = []
    for n in names:
        n = (n or "").strip()
        if n and n.casefold() not in {o.casefold() for o in out}:
            out.append(n)
    return out


def _windows_token_names() -> list[str]:
    import ctypes
    from ctypes import wintypes
    names = []
    try:                                     # NameSamCompatible = 2: „DOMAIN\\user” of the logged-on account
        secur32 = ctypes.WinDLL("secur32")
        size = wintypes.ULONG(0)
        secur32.GetUserNameExW(2, None, ctypes.byref(size))
        buf = ctypes.create_unicode_buffer(max(size.value, 1) + 1)
        size = wintypes.ULONG(len(buf))
        if secur32.GetUserNameExW(2, buf, ctypes.byref(size)):
            names.append(buf.value)
    except (OSError, AttributeError):
        pass
    try:                                     # the plain name, from the token of the thread (not from USERNAME)
        advapi32 = ctypes.WinDLL("advapi32")
        buf = ctypes.create_unicode_buffer(257)
        size = wintypes.DWORD(len(buf))
        if advapi32.GetUserNameW(buf, ctypes.byref(size)):
            names.append(buf.value)
    except (OSError, AttributeError):
        pass
    if names and "\\" in names[0]:             # the plain name also when GetUserNameW said nothing
        names.append(names[0].rsplit("\\", 1)[1])
    return names


def windows_account() -> str:
    """The plain name of the account this program runs under (what „Windows nalog:” offers), from the system
    itself, never from an environment variable (windows_accounts)."""
    names = windows_accounts()
    plain = [n for n in names if "\\" not in n]
    return (plain or names or [""])[0]


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


# ---------------------------------------------------------------- user store
class Users:
    def __init__(self, conn: sqlite3.Connection, ensure: bool = True):
        """ensure=False (SU2): the database's start-up found the scripts of this version already run."""
        self.conn = conn
        if not ensure:
            return
        conn.executescript(USERS_SCHEMA)
        if "lab" not in {r[1] for r in conn.execute("PRAGMA table_info(users)")}:      # a database from before v0.34
            try:
                conn.execute("ALTER TABLE users ADD COLUMN lab TEXT")
                conn.commit()
            except storage.Errors:           # another PC added it at the same moment
                if "lab" not in {r[1] for r in conn.execute("PRAGMA table_info(users)")}:
                    raise

    def _row(self, r) -> User | None:
        if r is None:
            return None
        return User(r["id"], r["username"], r["full_name"], r["title"] or "", r["role"],
                    r["windows_account"] or "", bool(r["active"]), bool(r["must_change"]), r["lab"] or "")

    @staticmethod
    def _lab_of(role: str, lab: str | None) -> str | None:
        """Only a laboratory technician has a laboratory, and he must have one."""
        if role != LAB_ROLE:
            return None
        if lab not in USER_LABS:
            raise AuthError("Izaberite laboratoriju tehničara: Imunolab, Histolab, obe ili Citologija.")
        return lab

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def all(self) -> list[User]:
        return [self._row(r) for r in self.conn.execute("SELECT * FROM users ORDER BY active DESC, full_name")]

    def signers(self) -> list[User]:
        """Active users who can sign a report – the pick list of the „Patolog” field."""
        return [u for u in self.all() if u.active and u.can("finalize")]

    def get(self, username: str) -> User | None:
        return self._row(self.conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone())

    def by_id(self, uid: int) -> User | None:
        return self._row(self.conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())

    def by_windows(self, account: str | list[str] | tuple[str, ...]) -> User | None:
        """The active user linked to the Windows account; a list: the names of one account (windows_accounts:
        „DOMAIN\\user” and „user”), tried in that order, so a link written with the domain matches only that."""
        for name in ([account] if isinstance(account, str) else list(account or ())):
            name = (name or "").strip()
            if not name:
                continue
            r = self.conn.execute("SELECT * FROM users WHERE windows_account=? AND active=1", (name,)).fetchone()
            if r is not None:
                return self._row(r)
        return None

    def create(self, username: str, full_name: str, role: str, password: str, title: str = "",
               windows_account: str = "", must_change: bool = True, lab: str | None = None) -> User:
        username = username.strip()
        if not username or not full_name.strip():
            raise AuthError("Korisničko ime i ime i prezime su obavezni.")
        if role not in ROLES:
            raise AuthError(f"Nepoznata uloga: {role}")
        lab = self._lab_of(role, lab)
        check_password_rules(password)
        if self.get(username):
            raise AuthError(f"Korisnik „{username}” već postoji.")
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO users (username, full_name, title, role, password_hash, windows_account, must_change,"
                " created_at, lab) VALUES (?,?,?,?,?,?,?,?,?)",
                (username, full_name.strip(), title.strip(), role, hash_password(password),
                 windows_account.strip() or None, int(must_change), _now().isoformat(), lab))
        return self.by_id(cur.lastrowid)

    def update(self, user_id: int, **fields) -> None:
        allowed = {"full_name", "title", "role", "windows_account", "active", "lab"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        me = self.by_id(user_id)
        if "role" in sets and sets["role"] not in ROLES and not (me and sets["role"] == me.role):
            raise AuthError(f"Nepoznata uloga: {sets['role']}")      # a retired level may only stay as it is
        if "role" in sets or "lab" in sets:        # the laboratory goes with the technician's level, and only with it
            sets["lab"] = self._lab_of(sets.get("role", me.role if me else ""), sets.get("lab", me.lab if me else None))
        if ("role" in sets and sets["role"] != "admin") or sets.get("active") in (0, False):
            others = self.conn.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1 AND id!=?",
                                       (user_id,)).fetchone()[0]
            if me and me.role == "admin" and me.active and others == 0:
                raise AuthError("Mora postojati bar jedan aktivan administrator.")
        if not sets:
            return
        with self.conn:
            self.conn.execute(f"UPDATE users SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?",
                              (*sets.values(), user_id))

    def set_password(self, user_id: int, password: str, must_change: bool = False) -> None:
        check_password_rules(password)
        with self.conn:
            self.conn.execute("UPDATE users SET password_hash=?, must_change=?, failed_attempts=0, locked_until=NULL"
                              " WHERE id=?", (hash_password(password), int(must_change), user_id))

    def authenticate(self, username: str, password: str) -> User:
        """Raises AuthError with a message for the user; counts failed attempts and locks. An empty password is no
        attempt (RC1, code review 2): a scan ending in Enter, or Enter pressed too early, is never counted and never
        locks an account."""
        if not (password or ""):
            raise AuthError(EMPTY_PASSWORD)
        r = self.conn.execute("SELECT * FROM users WHERE username=?", (username.strip(),)).fetchone()
        if r is None or not r["active"]:
            raise AuthError("Pogrešno korisničko ime ili lozinka.")
        if r["locked_until"] and datetime.fromisoformat(r["locked_until"]) > _now():
            mins = max(1, int((datetime.fromisoformat(r["locked_until"]) - _now()).total_seconds() // 60) + 1)
            raise AuthError(f"Nalog je privremeno zaključan zbog pogrešnih pokušaja. Pokušajte za {mins} min.")
        if not verify_password(password, r["password_hash"]):
            fails = r["failed_attempts"] + 1
            locked = (_now() + timedelta(minutes=LOCK_MINUTES)).isoformat() if fails >= MAX_ATTEMPTS else None
            with self.conn:
                self.conn.execute("UPDATE users SET failed_attempts=?, locked_until=? WHERE id=?",
                                  (0 if locked else fails, locked, r["id"]))
            if locked:
                raise AuthError(f"Previše pogrešnih pokušaja – nalog je zaključan {LOCK_MINUTES} minuta.")
            raise AuthError("Pogrešno korisničko ime ili lozinka.")
        with self.conn:
            self.conn.execute("UPDATE users SET failed_attempts=0, locked_until=NULL, last_signin=? WHERE id=?",
                              (_now().isoformat(), r["id"]))
        return self._row(r)

    def windows_signin(self, account: str | None = None) -> User | None:
        """Sign-in without the BRPIS password for the user linked to the Windows account this program runs under,
        as Windows itself names it (windows_accounts, C23). account: given by the caller (tests)."""
        u = self.by_windows(account if account is not None else windows_accounts())
        if u and not u.must_change:
            with self.conn:
                self.conn.execute("UPDATE users SET last_signin=? WHERE id=?", (_now().isoformat(), u.id))
            return u
        return None


def signature_line(user: User, at: datetime | None = None) -> str:
    at = at or _now()
    return f"Elektronski potpisao: {user.display}, {at:%d.%m.%Y. %H:%M}"


def prepared_line(user: User) -> str:
    return f"Pripremio: {user.display} ({user.role_label.lower()})"
