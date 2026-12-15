"""Workplace role of each PC (v0.52.0, schema 15).

The Administrator gives every PC one workplace role (Podešavanja → Radna mesta računara…). The role is stored in
the shared database by the PC's machine name, so it survives a reinstall. It decides what the PC shows and what
work it does for the others; it works together with the account level: a user sees an option only when both
his level (auth.UI_OPTIONS) and the PC's role allow it. A PC without a role behaves exactly as before v0.52.
The Administrator is never limited by the role (any PC where he signs in is the "Admin PC").

Every running program also writes its own row (version, schema, who is signed in, last seen) about once a
minute, so that the Administrator – and the forced update (v0.54) – can see which PC runs what.

Stable API for the other parts of the program:
    load(conn, host=None) / current_role() / role_of(conn, host) / set_role(conn, host, role, user)
    indexes_photos(), indexes_slides(), has_dictation(), is_training_pc(), serves_model()   – this PC
    photo_indexer(conn), slide_indexer(conn), training_pc(conn), scanner_pc(conn)           – who, on the network
    seen(conn, version, schema, user), pcs(conn), set_state(conn, text)                    – running PCs
    allows(option, user), refusal(user), gross_view_only(user), opens_scanner_board(user),
    opens_external(user)                                                                     – the windows
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from . import storage

GROSSING, MAKROSKOP, PATHOLOGIST, LAB, STORAGE, STRONG, SCANNER = (
    "grossing", "makroskop", "pathologist", "lab", "storage", "strong", "scanner")
EXTERNAL = "external"         # Spoljašnji materijal: material from outside the Institute (external.py)
IMAGING = "imaging"           # Centar za imidžing dijagnostiku: the radiologist (imaging.py)
NUCLEAR = "nuclear"           # Nuklearna medicina: thyroid ultrasound with EU-TIRADS / ACR TI-RADS (thyroid.py)
GYNECOLOGY = "gynecology"     # Ginekologija: O-RADS ultrasound of the ovaries and adnexa (orads.py)
ROLES = {
    GROSSING: "Makroskopija (sto za uzorkovanje)",
    MAKROSKOP: "Makroskop (tabla laboratorije i nalepnice)",
    PATHOLOGIST: "Patolog (izveštavanje)",
    LAB: "Ostali računar laboratorije (samo tabla)",
    STORAGE: "Skladište preparata (indeksira skenove)",
    STRONG: "Jak računar (obuka diktata, model za tekst)",
    SCANNER: "Skener (narudžbenice za nerazvrstane preparate)",
    EXTERNAL: "Spoljašnji materijal (prijem materijala iz drugih ustanova)",
    IMAGING: "Imidžing (Centar za imidžing dijagnostiku)",
    NUCLEAR: "Nuklearna medicina (ultrazvuk štitaste žlezde)",
    GYNECOLOGY: "Ginekologija (ultrazvuk jajnika, O-RADS)",
}
ROLE_HINTS = {
    GROSSING: "Diktiranje, fotografije, makroskopski opis, nalepnice i kod slučaja. Ovde je deljeni folder "
              "fotografija i ovaj računar ih indeksira.",
    MAKROSKOP: "Tabla laboratorije i štampa nalepnica i koda slučaja (štampa tehničar).",
    PATHOLOGIST: "Izveštavanje, rezultati imunohistohemije, predlog teksta, pregled fotografija i preparata, "
                 "čitanje koda slučaja. Bez modela na računaru.",
    LAB: "Samo tabla laboratorije.",
    STORAGE: "Ovde je deljeni folder skeniranih preparata; ovaj računar ih indeksira i čita nalepnice. Obično "
             "niko ne radi za njim (prijavljuje se samo administrator).",
    STRONG: "Obuka diktata (na 14 dana) i model za prepisivanje teksta za računare patologa. Obično niko ne "
            "radi za njim (prijavljuje se samo administrator).",
    SCANNER: "Računar kod skenera preparata: tabla „Narudžbenice za skener” – preparat čiju nalepnicu program "
             "nije pročitao se ponovo skenira, okreće i čita ponovo ili mu se upisuje broj – i stanje "
             "indeksiranja preparata.",
    EXTERNAL: "Prijem parafinskih kalupa i pločica iz drugih ustanova: broj protokola, vrsta (konsultacija, "
              "revizija, drugo mišljenje, imunohistohemija), pločice i kalupi, ustanova koja šalje, pa „Predato "
              "Histolabu”. Radi tehničar.",
    IMAGING: "Računar radiologa: BI-RADS izveštaji centra (jedan izveštaj za jednu dojku) sa šemom dojke. Ovde se "
             "prijavljuje samo radiolog.",
    NUCLEAR: "Računar nuklearne medicine: ultrazvuk štitaste žlezde sa EU-TIRADS i ACR TI-RADS, šema štitaste žlezde "
             "i vrata. Rade specijalista (piše i potpisuje) i specijalizant (piše nacrt, ne štampa).",
    GYNECOLOGY: "Računar ginekologa: prozor „Ginekologija” – ultrazvuk jajnika i adneksa sa O-RADS kategorijom, "
                "šema materice, jajovoda i jajnika, uputnice za patologiju i potpisan nalaz patologije. Radi "
                "ginekolog (specijalista); specijalizanti nemaju pristup.",
}
NO_ROLE_LABEL = "— bez uloge (sve kao do sada) —"

# What each role offers: the UI_OPTIONS keys (auth.py) a user may see on such a PC. An option the level may use
# but the role does not list is hidden on that PC. Options only the Administrator ever has need no entry (the
# Administrator is not limited by the role); every other key must be classified here or in NOWHERE (a test checks
# it), so a new option never appears on, or disappears from, a workplace by accident.
ROLE_OPTIONS: dict[str, frozenset[str]] = {
    GROSSING: frozenset({
        "new_case", "save", "wording", "wording_model", "phrases", "dictation", "dictation_train", "frozen",
        "et_second_number", "labels", "case_code", "print", "photos", "indexing", "lab_grossing", "photo_assign",
        "radiology", "nuclear_tab"}),
    MAKROSKOP: frozenset({
        "lab_board", "lab_devices", "lab_stainer", "lab_staining", "lab_paper_order", "lab_usage", "lab_grossing",
        "labels", "case_code", "print", "photos", "photo_assign", "imaging_receive", "rfzo_sheet"}),   # v0.63 (Bojan 29 Nov): the technician gives photos to cases
    PATHOLOGIST: frozenset({
        "new_case", "save", "finalize", "reopen", "addendum", "history", "suggest", "wording", "wording_model", "phrases",
        "report_view", "frozen", "et_second_number", "copy", "export", "delete", "print", "lab", "lab_blocks",
        "lab_confirm", "lab_hitno", "ihc_results", "photos", "slides", "indexing", "photo_assign", "radiology",
        "nuclear_tab", "positivity"}),
    LAB: frozenset({"lab_board", "lab_devices", "lab_stainer", "lab_staining", "lab_paper_order", "lab_usage",
                 "imaging_receive", "rfzo_sheet"}),
    STORAGE: frozenset(),
    STRONG: frozenset(),
    SCANNER: frozenset({"scanner_board", "slides", "indexing", "lab_hitno"}),   # Hitno part B: pathologists mark cards
    EXTERNAL: frozenset({"external_material"}),
    IMAGING: frozenset({"imaging", "imaging_pathology"}),
    NUCLEAR: frozenset({"nuclear", "nm_print", "nm_order", "nm_cytology"}),
    GYNECOLOGY: frozenset({"orads", "orads_print"}),
}
NOWHERE: frozenset[str] = frozenset()      # options no workplace role offers (only a PC without a role)
# L5 Neusaglašenosti (nonconformance.py): recorded where the laboratory works – the board, the grossing table, the
# reception of outside material
for _role, _more in ((GROSSING, {"nonconformance"}), (MAKROSKOP, {"nonconformance"}),
                     (LAB, {"nonconformance"}), (EXTERNAL, {"nonconformance"})):
    ROLE_OPTIONS[_role] = ROLE_OPTIONS[_role] | _more
# Konzilijum (konzilijum.py): where pathologists and residents report
ROLE_OPTIONS[PATHOLOGIST] = ROLE_OPTIONS[PATHOLOGIST] | {"konzilijum", "konz_edit"}
# Drugo mišljenje (second_look.py): where pathologists report
ROLE_OPTIONS[PATHOLOGIST] = ROLE_OPTIONS[PATHOLOGIST] | {"second_look"}
ROLE_OPTIONS[PATHOLOGIST] = ROLE_OPTIONS[PATHOLOGIST] | {"research_export"}   # „Izvoz za istraživanje…” (research.py)
ROLE_OPTIONS[IMAGING] = ROLE_OPTIONS[IMAGING] | {"lirads"}     # „LI-RADS…” in the imaging centre window (lirads.py)
# v0.145.0: the liver biopsy order from a LI-RADS observation and the signed report back (lirads_orders.py)
ROLE_OPTIONS[IMAGING] = ROLE_OPTIONS[IMAGING] | {"lirads_order", "lirads_pathology"}

# O-RADS ultrazvuk (orads.py): the radiologist writes it in the imaging centre window too
ROLE_OPTIONS[IMAGING] = ROLE_OPTIONS[IMAGING] | {"orads", "orads_print"}
# v0.143.0: the order to pathology from an O-RADS report and the signed report back, where O-RADS is written
for _role in (IMAGING, GYNECOLOGY):
    ROLE_OPTIONS[_role] = ROLE_OPTIONS[_role] | {"orads_order", "orads_pathology"}
# v0.151.0: the Ginekologija window (ui/gyn_window.py) and its diagram of the uterus, tubes and ovaries
ROLE_OPTIONS[GYNECOLOGY] = ROLE_OPTIONS[GYNECOLOGY] | {"gyn_uterus_map"}

# „Arhiva kalupa i pločica” (archive.py): the laboratory files and issues, the pathologists look things up
for _role in (PATHOLOGIST, MAKROSKOP, LAB):
    ROLE_OPTIONS[_role] = ROLE_OPTIONS[_role] | {"archive"}
# Nastavna zbirka (teaching.py): where pathologists and residents report
ROLE_OPTIONS[PATHOLOGIST] = ROLE_OPTIONS[PATHOLOGIST] | {"teaching", "teaching_add"}

# Dnevnik specijalizanta (logbook.py): where pathologists and residents report
ROLE_OPTIONS[PATHOLOGIST] = ROLE_OPTIONS[PATHOLOGIST] | {"logbook"}

# Which levels have any work on a PC of the role (sign-in refuses the others, with the reason)
_WORKS_HERE = {
    GROSSING: {"pathologist", "resident", "technician"},
    MAKROSKOP: {"technician"},
    PATHOLOGIST: {"pathologist", "resident"},
    LAB: {"technician"},
    STORAGE: set(),
    STRONG: set(),
    SCANNER: {"technician", "pathologist", "resident"},
    EXTERNAL: {"technician"},
    IMAGING: {"radiologist"},
    NUCLEAR: {"nuclear", "resident"},
    GYNECOLOGY: {"gynecologist"},
}

ONLINE_SECONDS = 180          # a PC that wrote its row within this time counts as running
SEEN_EVERY_SECONDS = 60       # how often a running program writes its row

SCHEMA = """
CREATE TABLE IF NOT EXISTS workplaces (
    host           TEXT PRIMARY KEY COLLATE NOCASE,   -- machine name (COMPUTERNAME)
    role           TEXT,                              -- ROLES key; NULL = no role (as before v0.52)
    set_by         TEXT,
    set_at         TEXT,
    version        TEXT,                              -- program version last seen on the PC
    schema_version INTEGER,
    username       TEXT,                              -- who is signed in (NULL: the sign-in window)
    started_at     TEXT,                              -- UTC, when the running program started
    last_seen      TEXT,                              -- UTC, the last time it wrote this row
    state          TEXT                               -- free text, e.g. the forced update (v0.54)
);
"""

_current: dict = {"host": None, "role": None}


def _utc() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def create(conn) -> None:
    conn.executescript(SCHEMA)


# ---------------------------------------------------------------- the role
def role_of(conn, host: str | None = None) -> str | None:
    host = host or storage.hostname()
    r = conn.execute("SELECT role FROM workplaces WHERE host=?", (host,)).fetchone()
    role = r[0] if r else None
    return role if role in ROLES else None


def load(conn, host: str | None = None) -> str | None:
    """Reads this PC's role from the database into the process (at the start and when the Admin changes it)."""
    host = host or storage.hostname()
    try:
        role = role_of(conn, host)
    except storage.Errors:          # the share is away for a moment: keep what we had
        return _current["role"]
    _current.update(host=host, role=role)
    return role


def set_current(role: str | None, host: str | None = None) -> None:
    """For tests and for a role picked in the dialog for this PC."""
    _current.update(host=host or storage.hostname(), role=role if role in ROLES else None)


def current_role() -> str | None:
    return _current["role"]


def current_label() -> str:
    role = current_role()
    return ROLES[role] if role else "bez uloge"


def set_role(conn, host: str, role: str | None, user=None) -> None:
    """Administrator only (the dialog checks it; the database has one key for everyone)."""
    if user is not None and not user.can("manage"):
        from .auth import AuthError
        raise AuthError("Radno mesto računara određuje administrator.")
    if role is not None and role not in ROLES:
        raise ValueError(f"Nepoznata uloga računara: {role}")
    host = (host or "").strip()
    if not host:
        raise ValueError("Unesite ime računara.")
    with conn:
        conn.execute(
            "INSERT INTO workplaces (host, role, set_by, set_at) VALUES (?,?,?,?) ON CONFLICT(host) DO UPDATE SET"
            " role=excluded.role, set_by=excluded.set_by, set_at=excluded.set_at",
            (host, role, user.username if user else None, _utc()))
    if host.lower() == storage.hostname().lower():
        set_current(role, host)


def forget(conn, host: str) -> None:
    """Removes a PC that is no longer used from the list (its role goes with it)."""
    with conn:
        conn.execute("DELETE FROM workplaces WHERE host=?", (host,))


# ---------------------------------------------------------------- predicates for this PC
def indexes_photos() -> bool:
    """This PC builds the photo index: the Grossing PC (it holds the shared photo folder); with no role, every
    PC indexes for itself as before v0.52."""
    return current_role() in (None, GROSSING)


def indexes_slides() -> bool:
    """This PC builds the slide index and reads the labels: the Storage PC; with no role, every PC as before."""
    return current_role() in (None, STORAGE)


def has_dictation() -> bool:
    """This PC dictates (carries the Whisper model): the Grossing PC; with no role, as before."""
    return current_role() in (None, GROSSING)


def is_training_pc() -> bool:
    """This PC trains the dictation models (every 14 days)."""
    return current_role() == STRONG


def serves_model() -> bool:
    """This PC serves the wording model to the pathologist PCs."""
    return current_role() == STRONG


# ---------------------------------------------------------------- who does it on the network
def _host_with(conn, role: str) -> str | None:
    """The PC with the role (the one seen last when, by mistake, there are two)."""
    r = conn.execute("SELECT host FROM workplaces WHERE role=? ORDER BY COALESCE(last_seen, '') DESC LIMIT 1",
                     (role,)).fetchone()
    return r[0] if r else None


def photo_indexer(conn) -> str | None:
    return _host_with(conn, GROSSING)


def slide_indexer(conn) -> str | None:
    return _host_with(conn, STORAGE)


def training_pc(conn) -> str | None:
    return _host_with(conn, STRONG)


def scanner_pc(conn) -> str | None:
    """The PC at the slide scanner (v0.62): with one on the network, unfiled slides get orders."""
    return _host_with(conn, SCANNER)


# ---------------------------------------------------------------- what the windows show
def _admin(user) -> bool:
    return user is not None and user.can("manage")


def allows(option: str, user=None) -> bool:
    """Whether this PC's role offers the option (auth.ui_visible asks this after the level). No role, or the
    Administrator: everything."""
    role = current_role()
    if role is None or _admin(user):
        return True
    return option in ROLE_OPTIONS[role]


def refusal(user) -> str | None:
    """Why the user cannot work on this PC (None: he can). Only when the PC offers his level nothing."""
    role = current_role()
    if role is None or user is None or _admin(user):
        return None
    if user.role in _WORKS_HERE[role] or user.role not in ("pathologist", "resident", "technician", "radiologist",
                                                                    "nuclear", "gynecologist"):
        return None
    where = ", ".join(ROLES[r].split(" (")[0] for r, levels in _WORKS_HERE.items() if user.role in levels)
    return (f"Ovaj računar ({storage.hostname()}) je radno mesto „{ROLES[role]}” i za vaš nivo naloga ovde nema "
            f"posla." + (f" Prijavite se na računaru za: {where}." if where else "")
            + " Radno mesto računara menja administrator (Podešavanja → Radna mesta računara…).")


def gross_view_only(user=None) -> bool:
    """The Grossing PC shows the form in the Makroskopski opis view only (not for the Administrator)."""
    return current_role() == GROSSING and not _admin(user)


def opens_scanner_board(user) -> bool:
    """On the Skener PC everyone but the Administrator works in the board „Narudžbenice za skener” (v0.62)."""
    return current_role() == SCANNER and user is not None and not _admin(user)


def opens_external(user) -> bool:
    """A technician on the Spoljašnji materijal PC opens straight into its reception window."""
    return current_role() == EXTERNAL and user is not None and user.can("external") and not _admin(user)


def opens_nuclear(user) -> bool:
    """The Nuklearna medicina window is the whole program of its doctor (level „nuclear”), and of a resident signed in
    on a PC whose role is Nuklearna medicina (NM-2)."""
    if user is None or _admin(user):
        return False
    return user.role == "nuclear" or (current_role() == NUCLEAR and user.role == "resident")


def opens_gynecology(user) -> bool:
    """The Ginekologija window (ui/gyn_window.py, v0.151.0: O-RADS ultrasound, orders, „Patologija” and the diagram of
    the uterus and adnexa) is the whole program of the gynaecologist (level „gynecologist”). Bojan, 10 Dec 2026:
    specialists only, no residents."""
    return user is not None and not _admin(user) and user.role == "gynecologist"


def opens_grossing(user) -> bool:
    """A technician on the Grossing PC opens straight into the Makroskopija window instead of the board."""
    return current_role() == GROSSING and user is not None and user.can("gross_only")


# ---------------------------------------------------------------- running PCs
def seen(conn, version: str, schema: int, user=None, host: str | None = None, started: str | None = None) -> None:
    """This program is running: one short write, about once a minute."""
    host = host or storage.hostname()
    now = _utc()
    with conn:
        conn.execute(
            "INSERT INTO workplaces (host, version, schema_version, username, started_at, last_seen)"
            " VALUES (?,?,?,?,?,?) ON CONFLICT(host) DO UPDATE SET version=excluded.version,"
            " schema_version=excluded.schema_version, username=excluded.username,"
            " started_at=COALESCE(excluded.started_at, workplaces.started_at), last_seen=excluded.last_seen",
            (host, version, schema, user.username if user else None, started or now, now))


def gone(conn, host: str | None = None) -> None:
    """The program closes: the PC no longer counts as running (its role stays)."""
    with conn:
        conn.execute("UPDATE workplaces SET last_seen=NULL, username=NULL WHERE host=?",
                     (host or storage.hostname(),))


def set_state(conn, text: str | None, host: str | None = None) -> None:
    """Free text about this PC for the Administrator (the forced update writes its progress here)."""
    host = host or storage.hostname()
    with conn:
        conn.execute("INSERT INTO workplaces (host, state) VALUES (?,?) ON CONFLICT(host) DO UPDATE SET"
                     " state=excluded.state", (host, text))


def pcs(conn, now: datetime | None = None) -> list[dict]:
    """Every PC the database knows: its role and what it last reported; "online" when it wrote within
    ONLINE_SECONDS."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    limit = (now - timedelta(seconds=ONLINE_SECONDS)).isoformat(timespec="seconds")
    out = []
    for r in conn.execute("SELECT * FROM workplaces ORDER BY host COLLATE NOCASE"):
        d = dict(r)
        d["online"] = bool(d.get("last_seen")) and d["last_seen"] >= limit
        out.append(d)
    return out
