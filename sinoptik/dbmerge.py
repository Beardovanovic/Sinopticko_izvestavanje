"""G7: cases from an old local database into the department database (coordinator design, 6 Dec 2026).

Several PCs worked on their own local database before the shared one existed. An Administrator brings each of
them in with „Uvezi lokalnu bazu…” (Podešavanje servera):

* the source file is never changed: it is copied (online backup API, same encryption) to a temporary folder and
  that copy is opened – and upgraded there when an older program made it;
* always a dry run first (``make_plan``): per case new / identical (already in the shared database) / conflicting
  (the same PH number with a different content, or an overlapping range), the authors found and what is left out;
* ``run`` makes a verified backup of the shared database, then imports only the NEW cases with all their rows
  (report versions, addenda, audit, lab orders with antibodies and IHC results, communications, holds, ...), with
  new ids, one transaction per case. Identical cases are skipped; conflicting ones are never written – they go on
  a list the Administrator saves and settles by hand;
* authors are matched by user name; a missing one becomes a disabled account (authorship stays readable),
  existing accounts are never changed;
* settings, stock, registers and other shared tables are not imported in this version (``Plan.left_out``);
* running the same import again changes nothing (the imported cases are then identical).

No patient data goes to the log: only PH numbers and counts. No schema change."""
from __future__ import annotations

import json
import secrets
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import casenum, storage

HISTORY_KEY = "local_imports"                    # settings: JSON list of the imports done (date, file, counts, who)

# columns compared to decide that a case is already in the shared database (the content, not the timestamps)
FP_COLS = ("case_number", "patient_id", "protocol_id", "protocol_version", "answers", "status", "report_text",
           "finalized_at")
# columns that hold a user name (authors to be found or created)
USER_COLS = ("created_by", "updated_by", "finalized_by", "prepared_by", "assigned_to", "signed_by", "replaced_by",
             "by_user", "user", "username", "held_by", "released_by", "told_by", "set_by", "proposed_by",
             "ordered_by", "taken_by", "done_by", "closed_by", "kept_by", "linked_by", "pathologist_user",
             "handed_by")
# rows owned by a case through case_id, copied with every new case (order_id remapped where present)
CASE_TABLES = ("audit", "addenda", "report_versions", "report_amendments", "case_communications", "case_comm_flags",
               "case_fixation", "released_reports", "case_templates", "wording_log", "case_holds", "case_reminders",
               "case_values")
ORDER_CHILDREN = ("lab_order_antibodies", "lab_log", "ihc_results", "ihc_result_log")
# rows found by the PH number (text), one of the numbers of a range for label_prints
NUMBER_TABLES = (("external_cases", "case_number"), ("rfzo_entered", "case_number"), ("rfzo_pregled", "case_number"),
                 ("photo_drawings", "case_number"), ("photo_drawings_log", "case_number"))
# rows that pair two cases by id: imported when both cases are in the shared database afterwards
PAIR_TABLES = (("cyto_histo", "histo_case", "cyto_case"), ("et_agreement", "et_case", "linked_case"),
               ("prior_checks", "case_id", "prior_case"))
HANDLED = ({"cases", "users", "case_nums", "lab_orders", "wording_docs", "wording_sents", "label_prints",
            "template_versions"} | set(CASE_TABLES) | set(ORDER_CHILDREN) | {t for t, _ in NUMBER_TABLES}
           | {t for t, *_ in PAIR_TABLES})
# internal tables of a database: never imported and never reported as left out
SYSTEM = {"settings", "backups", "variables", "variable_map", "case_locks", "changes", "workplaces", "sqlite_sequence",
          "proba", "gross_activity", "positivity_changes"}
_LABELS = {      # the order tables of the centres are labelled in order_sources.py (labels())
    "dictation_clips": "snimci diktata", "dictation_words": "učenje diktata", "dictation_subs": "učenje diktata",
    "dictation_rounds": "obuka diktata", "dictation_models": "modeli diktata", "dictation_fix_off": "učenje diktata",
    "lab_antibodies": "spisak antitela", "lab_services": "usluge laboratorije", "lab_stock_moves": "zalihe antitela",
    "lab_devices": "uređaji", "lab_runs": "ture bojenja", "lab_run_lines": "ture bojenja",
    "lab_run_controls": "kontrole bojenja", "lab_he_controls": "kontrole HE", "lab_sendout_lists": "spiskovi slanja",
    "lab_supply_items": "zalihe potrošnog materijala", "lab_supply_moves": "zalihe potrošnog materijala",
    "lab_supply_categories": "zalihe potrošnog materijala", "ab_lot_checks": "verifikacija lotova",
    "nonconformances": "neusaglašenosti", "nc_kinds": "neusaglašenosti", "temp_points": "temperature",
    "temp_readings": "temperature", "temp_signoffs": "temperature", "chem_items": "hemikalije",
    "chem_moves": "hemikalije", "chem_sds": "hemikalije", "chem_item_log": "hemikalije", "eqa_schemes": "EQA",
    "eqa_rounds": "EQA", "eqa_documents": "EQA", "eqa_history": "EQA", "sop_procedures": "procedure (SOP)",
    "sop_versions": "procedure (SOP)", "sop_files": "procedure (SOP)", "sop_signs": "procedure (SOP)",
    "board_notices": "oglasna tabla", "board_reads": "oglasna tabla", "phrases": "biblioteka fraza",
    "spell_words": "rečnik odeljenja", "rot_stations": "rotacija reagenasa", "rot_log": "rotacija reagenasa",
    "external_senders": "pošiljaoci spoljašnjeg materijala", "order_cases": "veze sa uputima",
    "slide_index": "indeks preparata",
    "orads_reports": "O-RADS nalazi", "orads_log": "O-RADS nalazi",
    "slide_meta": "indeks preparata", "scanner_orders": "nalozi skenera", "scanner_order_log": "nalozi skenera",
    "photo_file": "indeks fotografija", "photo_meta": "indeks fotografija", "photo_folder": "indeks fotografija",
    "photo_assign": "fotografije", "photo_pending": "fotografije", "source_folders": "izvorni folderi",
    "bug_reports": "prijave grešaka", "bug_report_shots": "prijave grešaka", "user_worklists": "radne liste",
    "rfzo_codes": "RFZO šifre", "rfzo_workplaces": "RFZO radna mesta", "rfzo_workplace_codes": "RFZO radna mesta",
    "rfzo_map": "RFZO šifre", "positivity_settings": "stope pozitivnosti", "ab_panels": "paneli antitela",
    "wording_terms": "predlozi formulacija", "slide_fragments": "broj fragmenata", "ocr3_queue": "čitanje nalepnica",
    "emb": "provera organa", "archive_places": "arhiva kalupa i pločica", "archive_items": "arhiva kalupa i pločica",
    "archive_loans": "arhiva kalupa i pločica", "archive_loan_items": "arhiva kalupa i pločica",
    "archive_log": "arhiva kalupa i pločica", "konz_boards": "konzilijumi", "konz_entries": "konzilijumi",
    "second_looks": "druga mišljenja", "second_look_rules": "druga mišljenja", "second_look_passes": "druga mišljenja",
    "teach_entries": "nastavna zbirka", "teach_items": "nastavna zbirka",
    "track_stations": "praćenje uzoraka", "track_scans": "praćenje uzoraka", "track_log": "praćenje uzoraka",
    "track_latest": "praćenje uzoraka", "track_checked": "praćenje uzoraka",
    "lirads_reports": "nalazi LI-RADS", "lirads_log": "nalazi LI-RADS",
    "label_reprints": "ponovna štampa nalepnica", "update_releases": "zapisi objavljenih verzija",
    "research_exports": "zapis izvoza za istraživanje"}      # DM1: not imported, named in the report



def labels() -> dict[str, str]:
    """{table: the words of the import report}: the tables above and those of every order source (order_sources)."""
    from . import order_sources
    return {**_LABELS, **order_sources.table_labels()}


def __getattr__(name):
    """LABELS: labels() at the time of use, so a source registered later is in it too."""
    if name == "LABELS":
        return labels()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class MergeError(Exception):
    """The import cannot go on (shown to the Administrator as it is)."""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _tables(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _cols(conn, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def _pk_auto(conn, table: str) -> bool:
    """True when the table's key is a lone INTEGER id (a new one is given on insert)."""
    pk = [(r[1], (r[2] or "").upper()) for r in conn.execute(f"PRAGMA table_info({table})") if r[5]]
    return len(pk) == 1 and pk[0][0] == "id" and pk[0][1] == "INTEGER"


def _log_default(line: str) -> None:
    from .opening import log
    log(line)


# ================================================================ the source: an untouched copy of the old file
def needs_key(path: Path) -> bool:
    return not storage.is_plain_sqlite(Path(path))


def candidate_keys(db, path: Path) -> list[bytes]:
    """Keys worth trying before asking for the recovery code: the shared database's own key (one key for the
    department) and a key file beside the old database (readable only on the PC that wrote it)."""
    keys = [db.key] if db.key else []
    try:
        k = storage.read_key(Path(path).parent / storage.KEY_FILE)
        if k and k not in keys:
            keys.append(k)
    except Exception:                                  # noqa: BLE001 - another PC's protected key: not readable here
        pass
    return keys


class Source:
    """The old database, copied to a temporary folder and opened there (upgraded there when it is older)."""

    def __init__(self, path: Path, key: bytes | None, protocols: dict | None = None, target=None):
        from .db import CaseDB, NewerSchemaError
        self.path = Path(path)
        if not self.path.is_file() or self.path.stat().st_size == 0:
            raise MergeError(f"Datoteka {self.path} ne postoji ili je prazna.")
        if target is not None and self.path.resolve() == Path(target.path).resolve():
            raise MergeError("Izabrana je baza odeljenja – izaberite staru lokalnu bazu.")
        self.encrypted = needs_key(self.path)
        if self.encrypted and key is None:
            raise storage.StorageError("Stara baza je šifrovana – potreban je njen kod za oporavak ključa.")
        self.key = key if self.encrypted else None
        ro = storage.connect(self.path, self.key, readonly=True)
        try:
            self.schema = ro.execute("PRAGMA user_version").fetchone()[0]
            if "cases" not in _tables(ro):
                raise MergeError("Izabrana datoteka nije baza BRPIS-a (nema slučajeva).")
            self._tmp = tempfile.TemporaryDirectory(prefix="brpis_uvoz_")
            copy = Path(self._tmp.name) / "lokalna.db"
            storage.copy_database(ro, copy, self.key)
        except BaseException:
            ro.close()
            if hasattr(self, "_tmp"):
                self._tmp.cleanup()
            raise
        ro.close()
        try:
            self.db = CaseDB(copy, protocols, key=self.key)
        except NewerSchemaError as e:
            self._tmp.cleanup()
            raise MergeError(f"Stara baza je novija od ovog programa (šema {e.found}, program zna do {e.known}). "
                             "Uvezite je posle nadogradnje BRPIS-a.") from None
        except BaseException:
            self._tmp.cleanup()
            raise
        self.conn = self.db.conn

    def close(self) -> None:
        try:
            self.conn.close()
        finally:
            self._tmp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


# ================================================================ dry run
@dataclass
class CaseRef:
    src_id: int
    number: str
    protocol_id: str
    status: str
    target_id: int | None = None                       # identical: the case in the shared database
    reason: str = ""                                   # conflicting: why


@dataclass
class Plan:
    source: Path
    encrypted: bool
    schema: int
    new: list[CaseRef] = field(default_factory=list)
    same: list[CaseRef] = field(default_factory=list)
    conflicts: list[CaseRef] = field(default_factory=list)
    users_found: list[str] = field(default_factory=list)     # authors that already have an account
    users_new: list[dict] = field(default_factory=list)      # authors to be created as disabled accounts
    left_out: list[tuple[str, int]] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.new) + len(self.same) + len(self.conflicts)

    def summary(self) -> str:
        lines = [f"Stara baza: {self.source.name}" + (" (šifrovana)" if self.encrypted else ""),
                 f"Slučajeva u njoj: {self.total}",
                 f"  • novih (biće uvezeni): {len(self.new)}",
                 f"  • već u bazi odeljenja, isti (preskaču se): {len(self.same)}",
                 f"  • u sukobu – isti broj, drugačiji sadržaj (NE uvoze se, rešavaju se ručno): {len(self.conflicts)}"]
        if self.users_found or self.users_new:
            lines.append(f"Autori: {len(self.users_found)} već imaju nalog"
                         + (f", {len(self.users_new)} dobija isključen nalog ({', '.join(u['username'] for u in self.users_new)})"
                            if self.users_new else ""))
        if self.left_out:
            lines.append("Ne uvozi se u ovoj verziji: " + ", ".join(f"{label} ({n})" for label, n in self.left_out))
        return "\n".join(lines)


def _fp(conn, case_id: int, cols: list[str]) -> tuple:
    row = conn.execute(f"SELECT {', '.join(cols)} FROM cases WHERE id=?", (case_id,)).fetchone()
    adds = []
    if "addenda" in _tables(conn):
        adds = [tuple(r) for r in conn.execute("SELECT n, text FROM addenda WHERE case_id=? ORDER BY n, id", (case_id,))]
    return tuple(row) + (tuple(adds),)


def _overlapping(conn, number: str) -> set[int]:
    k = casenum.parse(number or "", saved=True)          # numbers of a saved database (also old letters)
    if k is None or k.last < k.first or k.last - k.first + 1 > casenum.MAX_RANGE:
        return set()
    return {r[0] for r in conn.execute("SELECT case_id FROM case_nums WHERE year=? AND num BETWEEN ? AND ?",
                                       (k.year, k.first, k.last))}


def make_plan(db, src: Source) -> Plan:
    """What an import would do – nothing is written."""
    plan = Plan(src.path, src.encrypted, src.schema)
    s, t = src.conn, db.conn
    cols = [c for c in FP_COLS if c in _cols(s, "cases") and c in _cols(t, "cases")]
    for r in s.execute("SELECT id, case_number, protocol_id, status FROM cases ORDER BY id").fetchall():
        ref = CaseRef(r["id"], r["case_number"], r["protocol_id"], r["status"])
        mine = _fp(s, r["id"], cols)
        same_number = [x[0] for x in t.execute("SELECT id FROM cases WHERE case_number=?", (r["case_number"],))]
        hit = next((cid for cid in same_number if _fp(t, cid, cols) == mine), None)
        if hit is not None:
            ref.target_id = hit
            plan.same.append(ref)
            continue
        others = set(same_number) | _overlapping(t, r["case_number"])
        if others:
            nums = sorted(x[0] for x in t.execute(
                f"SELECT case_number FROM cases WHERE id IN ({','.join('?' * len(others))})", tuple(others)))
            ref.reason = ("isti broj, drugačiji sadržaj" if same_number else
                          "broj se preklapa sa: " + ", ".join(nums))
            plan.conflicts.append(ref)
            continue
        plan.new.append(ref)
    found, new = _authors(db, src, [c.src_id for c in plan.new])
    plan.users_found, plan.users_new = found, new
    plan.left_out = _left_out(s)
    return plan


def _authors(db, src: Source, case_ids: list[int]) -> tuple[list[str], list[dict]]:
    """User names written in the rows of these cases: (already in the shared database, to be created)."""
    names: set[str] = set()
    s = src.conn
    for table, col, ids in _owned(src, case_ids):
        ucols = [c for c in _cols(s, table) if c in USER_COLS]
        for chunk in _chunks(ids):
            for c in ucols:
                names |= {r[0] for r in s.execute(
                    f"SELECT DISTINCT {c} FROM {table} WHERE {col} IN ({','.join('?' * len(chunk))})", chunk) if r[0]}
    src_users = {r["username"]: dict(r) for r in s.execute("SELECT * FROM users")}
    have = {r[0].lower() for r in db.conn.execute("SELECT username FROM users")}
    found = sorted(n for n in names if n.lower() in have)
    new = [src_users[n] for n in sorted(names) if n in src_users and n.lower() not in have]
    return found, new


def _chunks(ids: list, size: int = 500):
    ids = list(ids)
    for i in range(0, len(ids), size):
        yield tuple(ids[i:i + size])


def _owned(src: Source, case_ids: list[int]):
    """(table, key column, key values) of every row these cases own – for the author search."""
    s = src.conn
    have = _tables(s)
    yield "cases", "id", case_ids
    for t in CASE_TABLES:
        if t in have:
            yield t, "case_id", case_ids
    if "lab_orders" in have:
        orders = [r[0] for chunk in _chunks(case_ids) for r in s.execute(
            f"SELECT id FROM lab_orders WHERE case_id IN ({','.join('?' * len(chunk))})", chunk)]
        yield "lab_orders", "id", orders
        for t in ORDER_CHILDREN:
            if t in have:
                yield t, "order_id", orders


def _left_out(s) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for t in sorted(_tables(s) - HANDLED - SYSTEM):
        if t.startswith(("report_fts", "sqlite_")):
            continue
        try:
            n = s.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        except storage.OperationalErrors:
            continue
        if n:
            label = labels().get(t, t)
            counts[label] = counts.get(label, 0) + n
    return sorted(counts.items())


# ================================================================ the import
@dataclass
class Result:
    imported: int
    skipped: int
    conflicts: list[CaseRef]
    users_created: list[str]
    backup: Path | None
    failed: list[CaseRef] = field(default_factory=list)   # C26: not imported because of an error (reason set)


def _insert(t, table: str, row: dict, cols: list[str], drop_id: bool, ignore: bool = False) -> int:
    use = [c for c in cols if c in row and not (drop_id and c == "id")]
    verb = "INSERT OR IGNORE" if ignore else "INSERT"
    cur = t.execute(f"{verb} INTO {table} ({', '.join(use)}) VALUES ({','.join('?' * len(use))})",
                    [row[c] for c in use])
    return cur.lastrowid


def _ensure_table(s, t, table: str) -> list[str] | None:
    """Columns the row can carry into the shared database; the table is made there from the source's definition
    when the shared database never had it. None when neither has it."""
    if table not in _tables(s):
        return None
    if table not in _tables(t):
        sql = s.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()[0]
        t.execute(sql.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS", 1))
    tc = set(_cols(t, table))
    return [c for c in _cols(s, table) if c in tc]


def _backup(db, backups) -> Path:
    """A verified copy of the shared database before anything is written."""
    if backups is not None and getattr(backups, "folder", None):
        rec = backups.run(kind="pre-import")
        return Path(rec["file"])
    path = db.backup("pre-import")
    n = storage.verify(path, db.key)
    if n != db.count():
        raise MergeError("Rezervna kopija pre uvoza nije ispravna (broj slučajeva se ne slaže) – ništa nije uvezeno.")
    return path


def _create_users(db, plan: Plan) -> list[str]:
    from .auth import ROLES, hash_password
    made = []
    have = {r[0].lower() for r in db.conn.execute("SELECT username FROM users")}
    with db.conn:
        for u in plan.users_new:
            if u["username"].lower() in have:
                continue
            role = u.get("role") if u.get("role") in ROLES else "pathologist"
            db.conn.execute(
                "INSERT INTO users (username, full_name, title, role, password_hash, active, must_change, created_at,"
                " lab) VALUES (?,?,?,?,?,0,1,?,?)",
                (u["username"], u.get("full_name") or u["username"], u.get("title") or "", role,
                 hash_password(secrets.token_urlsafe(24)), _now(), u.get("lab")))
            made.append(u["username"])
    return made


def _copy_templates(s, t, case_ids: list[int]) -> None:
    """The template editions the imported cases were written in (case_templates refers to them by hash)."""
    if "case_templates" not in _tables(s) or "template_versions" not in _tables(s):
        return
    cols = _ensure_table(s, t, "template_versions")
    hashes = set()
    for chunk in _chunks(case_ids):
        for r in s.execute(f"SELECT protocol_id, started_hash, signed_hash FROM case_templates WHERE case_id IN "
                           f"({','.join('?' * len(chunk))})", chunk):
            hashes |= {(r[0], h) for h in (r[1], r[2]) if h}
    for pid, h in sorted(hashes):
        if t.execute("SELECT 1 FROM template_versions WHERE protocol_id=? AND hash=?", (pid, h)).fetchone():
            continue
        row = s.execute("SELECT * FROM template_versions WHERE protocol_id=? AND hash=?", (pid, h)).fetchone()
        if row is not None:
            _insert(t, "template_versions", dict(row), cols, drop_id=True)


def _import_case(db, src: Source, ref: CaseRef, how: str, user) -> int:
    s, t = src.conn, db.conn
    row = dict(s.execute("SELECT * FROM cases WHERE id=?", (ref.src_id,)).fetchone())
    row["et_case"] = None                              # set afterwards, when the linked case is in the database too
    new_id = _insert(t, "cases", row, _ensure_table(s, t, "cases"), drop_id=True)
    db._set_numbers(new_id, row["case_number"])
    orders: dict[int, int] = {}
    if (cols := _ensure_table(s, t, "lab_orders")) is not None:
        for o in s.execute("SELECT * FROM lab_orders WHERE case_id=? ORDER BY id", (ref.src_id,)).fetchall():
            o = dict(o)
            o["case_id"] = new_id
            o["service_id"] = _same_named(s, t, "lab_services", o.get("service_id"), ("lab", "name"))
            orders[o["id"]] = _insert(t, "lab_orders", o, cols, drop_id=True)
        for table in ORDER_CHILDREN:
            if (ccols := _ensure_table(s, t, table)) is None or not orders:
                continue
            auto = _pk_auto(s, table)
            for chunk in _chunks(list(orders)):
                for r in s.execute(f"SELECT * FROM {table} WHERE order_id IN ({','.join('?' * len(chunk))})"
                                   " ORDER BY rowid", chunk).fetchall():
                    r = dict(r)
                    r["order_id"] = orders[r["order_id"]]
                    if "antibody_id" in r:
                        r["antibody_id"] = _same_named(s, t, "lab_antibodies", r["antibody_id"], ("name",))
                    if "case_id" in r:
                        r["case_id"] = new_id
                    _insert(t, table, r, ccols, drop_id=auto)
    for table in CASE_TABLES:
        if (cols := _ensure_table(s, t, table)) is None:
            continue
        auto = _pk_auto(s, table)
        for r in s.execute(f"SELECT * FROM {table} WHERE case_id=? ORDER BY rowid", (ref.src_id,)).fetchall():
            r = dict(r)
            r["case_id"] = new_id
            if "order_id" in r and r["order_id"] is not None:
                r["order_id"] = orders.get(r["order_id"])
            _insert(t, table, r, cols, drop_id=auto)
    if (dcols := _ensure_table(s, t, "wording_docs")) is not None:
        scols = _ensure_table(s, t, "wording_sents")
        for d in s.execute("SELECT * FROM wording_docs WHERE case_id=? ORDER BY id", (ref.src_id,)).fetchall():
            d = dict(d)
            old = d["id"]
            d["case_id"] = new_id
            doc = _insert(t, "wording_docs", d, dcols, drop_id=True)
            if scols is not None:
                for sr in s.execute("SELECT * FROM wording_sents WHERE doc_id=?", (old,)).fetchall():
                    sr = dict(sr)
                    sr["doc_id"] = doc
                    _insert(t, "wording_sents", sr, scols, drop_id=False)
    numbers = casenum.case_numbers(row["case_number"], saved=True) or [row["case_number"]]
    for table, col in NUMBER_TABLES:
        if (cols := _ensure_table(s, t, table)) is None:
            continue
        auto = _pk_auto(s, table)
        for r in s.execute(f"SELECT * FROM {table} WHERE {col}=? ORDER BY rowid", (row["case_number"],)).fetchall():
            r = dict(r)
            if table == "external_cases":
                r["order_id"] = orders.get(r.get("order_id")) if r.get("order_id") is not None else None
                r["sender_id"] = _same_named(s, t, "external_senders", r.get("sender_id"), ("name",))
            _insert(t, table, r, cols, drop_id=auto, ignore=True)
    if (cols := _ensure_table(s, t, "label_prints")) is not None:
        for chunk in _chunks(numbers):
            for r in s.execute(f"SELECT * FROM label_prints WHERE number IN ({','.join('?' * len(chunk))})",
                               chunk).fetchall():
                _insert(t, "label_prints", dict(r), cols, drop_id=False, ignore=True)
    _index(db, new_id, row)
    t.execute("INSERT INTO audit (case_id, at, action, user, reason) VALUES (?,?,?,?,?)",
              (new_id, _now(), "import", getattr(user, "username", None), how))
    return new_id


def _same_named(s, t, table: str, old_id, keys: tuple[str, ...]):
    """Shared lists (analyses, antibodies, senders) have their own ids in each database: the entry with the same
    name in the shared database, else none (the copied row keeps the name as text)."""
    if old_id is None or table not in _tables(s) or table not in _tables(t):
        return None
    r = s.execute(f"SELECT {', '.join(keys)} FROM {table} WHERE id=?", (old_id,)).fetchone()
    if r is None:
        return None
    hit = t.execute(f"SELECT id FROM {table} WHERE {' AND '.join(k + '=?' for k in keys)} ORDER BY id",
                    tuple(r)).fetchone()
    return hit[0] if hit else None


def _index(db, case_id: int, row: dict) -> None:
    """Search index of the new case: rebuilt from the template when this program knows it, else the copied
    case_values stay and only the text index is written."""
    if row["protocol_id"] in (db.protocols or {}):
        db._index_case(case_id, row["protocol_id"], json.loads(row["answers"] or "{}"), row)
        return
    extra = "\n".join(r[0] for r in db.conn.execute("SELECT text FROM addenda WHERE case_id=?", (case_id,)) if r[0])
    db.conn.execute("INSERT INTO report_fts (rowid, case_number, patient_id, protocol, report_text) VALUES (?,?,?,?,?)",
                    (case_id, row.get("case_number") or "", row.get("patient_id") or "", row["protocol_id"],
                     (row.get("report_text") or "") + ("\n" + extra if extra else "")))


def _links(db, src: Source, idmap: dict[int, int], new_src: set[int]) -> None:
    """Ex tempore links and the tables that pair two cases, once every imported case has its new id. Run at the end
    of every import for every case that came from this database (C26), so a link missed by a run that stopped is
    made by the next one; a link that is there already is left as it is."""
    if not new_src:
        return
    s, t = src.conn, db.conn
    with t:
        for sid in new_src:
            et = s.execute("SELECT et_case FROM cases WHERE id=?", (sid,)).fetchone()
            if et and et[0] is not None and et[0] in idmap:
                t.execute("UPDATE cases SET et_case=? WHERE id=? AND et_case IS NULL", (idmap[et[0]], idmap[sid]))
        for table, a, b in PAIR_TABLES:
            if (cols := _ensure_table(s, t, table)) is None:
                continue
            auto = _pk_auto(s, table)
            for r in s.execute(f"SELECT * FROM {table}").fetchall():
                r = dict(r)
                if r[a] not in new_src and r[b] not in new_src:
                    continue
                if r[a] not in idmap or (r[b] is not None and r[b] not in idmap):
                    continue
                r[a] = idmap[r[a]]
                r[b] = idmap[r[b]] if r[b] is not None else None
                if t.execute(f"SELECT 1 FROM {table} WHERE {a}=? AND {b} IS ?", (r[a], r[b])).fetchone():
                    continue
                _insert(t, table, r, cols, drop_id=auto, ignore=True)


def run(db, src: Source, user, backups=None, log=None, progress=None) -> Result:
    """Imports the new cases of ``src`` (the plan is made again here, against the database as it is now)."""
    if user is None or not user.can("manage"):
        raise MergeError("Uvoz lokalne baze radi samo Administrator.")
    log = log or _log_default
    plan = make_plan(db, src)
    backup = None
    if plan.new:
        if progress:
            progress("Rezervna kopija baze odeljenja…")
        backup = _backup(db, backups)
    how = f"uvoz iz lokalne baze {src.path.name}"
    created = _create_users(db, plan) if plan.new else []
    idmap = {c.src_id: c.target_id for c in plan.same}
    new_src = set()
    if plan.new:
        with db.conn:
            _copy_templates(src.conn, db.conn, [c.src_id for c in plan.new])
    failed: list[CaseRef] = []
    for i, ref in enumerate(plan.new, 1):
        if progress:
            progress(f"Uvozi se slučaj {i} od {len(plan.new)}…")
        try:
            with db.conn:                               # one transaction per case: all its rows or none
                idmap[ref.src_id] = _import_case(db, src, ref, how, user)
        except Exception as e:  # noqa: BLE001 - C26: one bad case is reported and the others still come in
            ref.reason = f"greška pri uvozu: {e}"
            failed.append(ref)
            log(f"Uvoz lokalne baze: slučaj {ref.number} NIJE uvezen ({ref.reason}) – ponovni uvoz ga pokušava opet")
            continue
        new_src.add(ref.src_id)
        log(f"Uvoz lokalne baze: slučaj {ref.number} uvezen")
    # C26: links of every case that came from this database, also those of an earlier run that stopped before this
    _links(db, src, idmap, new_src | _imported_before(db, idmap))
    for ref in plan.conflicts:
        log(f"Uvoz lokalne baze: slučaj {ref.number} NIJE uvezen ({ref.reason})")
    if plan.new:
        _remember(db, src, plan, user)
    log(f"Uvoz lokalne baze {src.path.name}: uvezeno {len(new_src)}, isto {len(plan.same)}, "
        f"u sukobu {len(plan.conflicts)}, greška {len(failed)}, novih naloga {len(created)}"
        + (f", kopija pre uvoza {backup.name}" if backup else ""))
    return Result(len(new_src), len(plan.same), plan.conflicts, created, backup, failed)


def _imported_before(db, idmap: dict[int, int]) -> set[int]:
    """Source ids of the cases already in the shared database that an import brought there (their audit row)."""
    if not idmap:
        return set()
    by_target = {v: k for k, v in idmap.items()}
    out = set()
    ids = list(by_target)
    for chunk in _chunks(ids):
        for r in db.conn.execute(f"SELECT DISTINCT case_id FROM audit WHERE action='import' AND case_id IN "
                                 f"({','.join('?' * len(chunk))})", chunk):
            out.add(by_target[r[0]])
    return out


def _remember(db, src: Source, plan: Plan, user) -> None:
    try:
        hist = json.loads(db.setting(HISTORY_KEY) or "[]")
    except ValueError:
        hist = []
    hist.append({"at": _now(), "file": src.path.name, "host": storage.hostname(), "by": getattr(user, "username", None),
                 "new": len(plan.new), "same": len(plan.same), "conflicts": len(plan.conflicts)})
    db.set_setting(HISTORY_KEY, json.dumps(hist[-50:], ensure_ascii=False))


def conflicts_text(plan_or_result) -> str:
    """The list to settle by hand: PH number, template, state, why (no patient data)."""
    refs = plan_or_result.conflicts
    lines = ["Slučajevi koji NISU uvezeni (isti broj već postoji u bazi odeljenja sa drugačijim sadržajem)",
             f"Napravljeno: {datetime.now():%d.%m.%Y. %H:%M}", "",
             "Broj\tŠablon\tStanje\tRazlog"]
    lines += [f"{r.number}\t{r.protocol_id}\t{'finalizovan' if r.status == 'final' else 'nacrt'}\t{r.reason}"
              for r in refs + list(getattr(plan_or_result, "failed", None) or [])]
    return "\n".join(lines) + "\n"


def history(db) -> list[dict]:
    try:
        return json.loads(db.setting(HISTORY_KEY) or "[]")
    except ValueError:
        return []

