"""Compressed audit snapshots (optimisation review, coordinator's design of 7 Dec 2026).

New audit.snapshot values are stored zlib-compressed (BLOB with the prefix audit_store.MAGIC) in the same column,
without a schema change; rows written before stay plain text, are never rewritten and stay readable; one decode
function (audit_store.unpack / rows) reads both; a row that cannot be read is shown as unreadable, never hidden;
the local-database import copies both kinds of row unchanged."""
import json
import logging
import os
import zlib
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402

from sinoptik import audit_store, dbmerge, storage  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SERBIAN = "Čačak, Šabac, Đakovica, Žabljak, Ćuprija – ćevapčići, đak, šuma, žaba; ЉЊЏ љњџ"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("audit") / "base.db", protocols)


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "machine_dir", lambda: tmp_path / "programdata")


@pytest.fixture
def db(base, protocols, tmp_path):
    return S.fresh(base, tmp_path, protocols, "sinoptik.db")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def autopsy_answers(protocols) -> dict:
    """Every item of the adult autopsy template answered – the largest answer set there is."""
    out = {}
    for sec in protocols["autopsy_adult"].sections:
        for n, it in enumerate(sec.items):
            if it.type == "choice" and it.options:
                out[it.id] = it.options[-1].id
            elif it.type == "multi" and it.options:
                out[it.id] = [o.id for o in it.options]
            elif it.type == "number":
                out[it.id] = n + 0.5
            elif it.type == "text":
                out[it.id] = f"{SERBIAN} – nalaz {n}: " + "uredan, bez patoloških promena. " * 6
    return out


def stored(conn, case_id=None):
    """(id, storage type, bytes as hex) of audit rows – what is really in the file."""
    where, args = ("WHERE case_id=?", (case_id,)) if case_id is not None else ("", ())
    return [tuple(r) for r in conn.execute(
        f"SELECT id, typeof(snapshot), hex(snapshot) FROM audit {where} ORDER BY id", args)]


def old_row(conn, case_id, at, action, text, user="pat", reason=None):
    """An audit row as every version before v0.122.7 wrote it: the snapshot as plain text."""
    with conn:
        return conn.execute("INSERT INTO audit (case_id, at, action, snapshot, user, reason) VALUES (?,?,?,?,?,?)",
                            (case_id, at, action, text, user, reason)).lastrowid


def history_text(db, case_id) -> str:
    from sinoptik.ui.addenda import HistoryDialog
    dlg = HistoryDialog(db, case_id, "tekst")
    try:
        items = [dlg.list.item(i) for i in range(dlg.list.count())]
        audit = [li for li in items if li.text() == "Dnevnik promena (audit)"]
        assert len(audit) == 1
        from PySide6.QtCore import Qt
        return audit[0].data(Qt.UserRole)
    finally:
        dlg.deleteLater()


# ================================================================ pack / unpack
def test_round_trip_with_serbian_letters_and_a_large_autopsy_answer_set(protocols):
    answers = autopsy_answers(protocols)
    text = json.dumps(answers, ensure_ascii=False)
    assert len(text.encode("utf-8")) > 20_000 and "Đakovica" in text
    packed = audit_store.pack(text)
    assert isinstance(packed, bytes) and packed.startswith(audit_store.MAGIC)
    assert len(packed) * 5 < len(text.encode("utf-8"))           # several times smaller
    assert audit_store.unpack(packed) == text
    assert json.loads(audit_store.unpack(packed)) == answers
    long_serbian = (SERBIAN + "\n") * 20
    assert audit_store.unpack(audit_store.pack(long_serbian)) == long_serbian


def test_short_texts_and_none_stay_as_they_are():
    assert audit_store.pack(None) is None and audit_store.unpack(None) is None
    short = "Hirurgija, dr Jović (Telefon) – ščćžđ"
    assert audit_store.pack(short) == short and isinstance(audit_store.pack(short), str)
    assert audit_store.unpack(short) == short
    with pytest.raises(TypeError):
        audit_store.pack(b"bytes")


def test_old_plain_text_is_never_taken_for_a_compressed_row():
    """Old rows are TEXT; even a text that happens to start like the prefix stays text."""
    tricky = audit_store.MAGIC.decode("latin-1") + "x" * 300
    assert audit_store.unpack(tricky) == tricky
    assert audit_store.is_packed(audit_store.pack("y" * 400)) and not audit_store.is_packed(tricky)


def test_damaged_or_unknown_binary_raises_and_read_never_does(caplog):
    for bad in (audit_store.MAGIC + b"not zlib at all", b"plain bytes",
                audit_store.MAGIC + zlib.compress(b"\xff\xfe invalid utf-8")):
        with pytest.raises(audit_store.SnapshotError):
            audit_store.unpack(bad)
        with caplog.at_level(logging.ERROR, logger="sinoptik.audit_store"):
            assert audit_store.read(bad, row_id=7, case_id=3) == (None, False)
    assert "audit row 7 (case 3)" in caplog.text


# ================================================================ writing
def test_a_save_stores_the_answers_compressed_and_reads_them_back(db, protocols):
    db, u = db
    p = protocols["autopsy_adult"]
    answers = autopsy_answers(protocols)
    cid = db.save(None, {"case_number": "100/26", "patient_id": "0012345", "assigned_to": "pat",
                         "pathologist": u["pat"].display}, p, answers, "tekst", "draft", user=u["pat"])
    raw = db.conn.execute("SELECT snapshot FROM audit WHERE case_id=? AND action='save'", (cid,)).fetchone()[0]
    assert isinstance(raw, bytes) and raw.startswith(audit_store.MAGIC)
    rows = audit_store.rows(db.conn, cid)
    save = [r for r in rows if r["action"] == "save"][-1]
    assert save["readable"] and json.loads(save["snapshot"]) == answers
    assert save["user"] == "pat" and save["at"]


def test_every_audit_writer_goes_through_pack():
    """No module writes audit.snapshot without audit_store.pack (the one way in, as unpack is the one way out)."""
    import re
    src = ROOT / "sinoptik"
    found = 0
    for f in src.rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(r"INSERT INTO audit \(([^)]*)\)", text):
            if "snapshot" not in m.group(1):
                continue
            found += 1
            call = text[m.end():m.end() + 400]
            assert "audit_store.pack(" in call, f"{f.name}: audit snapshot written without audit_store.pack"
    assert found >= 9
    readers = [f.name for f in src.rglob("*.py") if f.name != "audit_store.py"
               and re.search(r"SELECT[^\"']*snapshot[^\"']*FROM audit", f.read_text(encoding="utf-8"))]
    assert readers == []


# ================================================================ old and new rows together
def test_mixed_old_and_new_rows_show_identical_content_in_the_history_window(db, protocols, qapp):
    db, u = db
    answers = autopsy_answers(protocols)
    text = json.dumps(answers, ensure_ascii=False)
    old_case = S.new_case(db, u["pat"], number="200/26")["case_id"]
    new_case = S.new_case(db, u["pat"], number="201/26")["case_id"]
    with db.conn:                                       # the same history on both, only the storage differs
        db.conn.execute("DELETE FROM audit WHERE case_id IN (?,?)", (old_case, new_case))
    rows = [("2026-12-01T08:00:00", "save", text, None), ("2026-12-01T09:00:00", "finalize", text, None),
            ("2026-12-02T10:00:00", "reopen", None, "ispravka"), ("2026-12-02T10:05:00", "addendum 1",
                                                                SERBIAN * 10, None)]
    for at, action, snap, reason in rows:
        old_row(db.conn, old_case, at, action, snap, reason=reason)
        old_row(db.conn, new_case, at, action, audit_store.pack(snap), reason=reason)
    kinds = {t for _, t, _ in stored(db.conn, new_case)}
    assert "blob" in kinds and {t for _, t, _ in stored(db.conn, old_case)} <= {"text", "null"}
    strip = [{k: v for k, v in r.items() if k != "id"} for r in audit_store.rows(db.conn, old_case)]
    assert strip == [{k: v for k, v in r.items() if k != "id"} for r in audit_store.rows(db.conn, new_case)]
    assert all(r["readable"] for r in strip) and json.loads(strip[0]["snapshot"]) == answers
    h_old, h_new = history_text(db, old_case), history_text(db, new_case)
    assert h_old == h_new and "reopen" in h_old and "ispravka" in h_old
    assert audit_store.UNREADABLE not in h_old


def test_old_rows_stay_byte_for_byte_after_the_new_version_has_run_and_saved(db, protocols):
    db, u = db
    p = protocols["autopsy_adult"]
    answers = autopsy_answers(protocols)
    meta = {"case_number": "300/26", "patient_id": "0012345", "assigned_to": "pat", "pathologist": u["pat"].display}
    cid = db.save(None, meta, p, answers, "tekst", "draft", user=u["pat"])
    with db.conn:                                       # what the old version had written for this case
        db.conn.execute("DELETE FROM audit WHERE case_id=?", (cid,))
    blob = json.dumps(answers, ensure_ascii=False)
    old_ids = [old_row(db.conn, cid, "2026-11-30T08:00:00", "save", blob),
               old_row(db.conn, cid, "2026-11-30T08:30:00", "save", blob.replace("uredan", "uredna")),
               old_row(db.conn, cid, "2026-11-30T09:00:00", "reopen", None, reason="razlog"),
               old_row(db.conn, cid, "2026-11-30T09:10:00", "saopšteno", "Hirurgija, dr Jović (Telefon)")]
    before = stored(db.conn, cid)
    assert [t for _, t, _ in before] == ["text", "text", "null", "text"]
    path = db.path
    db.conn.close()
    db = CaseDB(path, protocols)                        # the new version opens the file (upgrade runs) ...
    pat = db.users.get("pat")
    for n in range(3):                                  # ... and saves, signs and adds to the case
        answers[f"extra_{n}"] = SERBIAN
        db.save(cid, meta, p, answers, "tekst", "draft", user=pat, expected_rev=db.rev(cid))
    db.save(cid, meta, p, answers, "tekst", "final", user=pat, expected_rev=db.rev(cid))
    db.add_addendum(cid, "dopuna " + SERBIAN * 10, pat, "sig")
    after = stored(db.conn, cid)
    assert after[:len(before)] == before                # old rows untouched, byte for byte
    new = after[len(before):]
    assert len(new) == 5 and all(i not in old_ids for i, _, _ in new)
    assert all(t == "blob" for _, t, _ in new)
    texts = audit_store.rows(db.conn, cid)
    assert texts[0]["snapshot"] == blob and json.loads(texts[-2]["snapshot"]) == answers
    assert texts[-1]["snapshot"] == "dopuna " + SERBIAN * 10
    db.conn.close()


def test_an_unreadable_row_is_shown_with_its_date_and_user_and_logged(db, qapp, caplog):
    db, u = db
    cid = S.new_case(db, u["pat"], number="400/26")["case_id"]
    bad = old_row(db.conn, cid, "2026-12-03T11:22:00", "save", audit_store.MAGIC + b"\x00damaged", user="pat2")
    rows = audit_store.rows(db.conn, cid)
    assert [r["id"] for r in rows][-1] == bad
    assert rows[-1]["readable"] is False and rows[-1]["snapshot"] is None and rows[-1]["user"] == "pat2"
    with caplog.at_level(logging.ERROR, logger="sinoptik.audit_store"):
        text = history_text(db, cid)
    line = [ln for ln in text.splitlines() if "03.12.2026. 11:22" in ln]
    assert len(line) == 1 and "Jelena Jovanović" in line[0] and audit_store.UNREADABLE in line[0]
    assert f"audit row {bad} (case {cid})" in caplog.text
    assert len(text.splitlines()) == len(rows)          # nothing left out


# ================================================================ local database import
def test_import_of_a_local_database_copies_both_kinds_of_row_unchanged(base, protocols, tmp_path):
    (tmp_path / "server").mkdir()
    (tmp_path / "pc").mkdir()
    shared, su = S.fresh(base, tmp_path / "server", protocols, "sinoptik.db")
    local_db, lu = S.fresh(base, tmp_path / "pc", protocols, "sinoptik.db")
    p = protocols["autopsy_adult"]
    answers = autopsy_answers(protocols)
    meta = {"case_number": "500/26", "patient_id": "0012345", "assigned_to": "pat",
            "pathologist": lu["pat"].display}
    cid = local_db.save(None, meta, p, answers, "nalaz petsto", "final", user=lu["pat"])   # new form
    old_text = json.dumps({**answers, "staro": SERBIAN}, ensure_ascii=False)
    old_row(local_db.conn, cid, "2026-11-20T08:00:00", "save", old_text)                    # old form
    old_row(local_db.conn, cid, "2026-11-20T08:05:00", "saopšteno", "Hirurgija, dr Jović (Telefon)")
    src_rows = audit_store.rows(local_db.conn, cid)
    src_stored = [r[1:] for r in stored(local_db.conn, cid)]
    assert {"text", "blob"} <= {t for t, _ in src_stored}
    path = local_db.path
    local_db.conn.close()
    with dbmerge.Source(path, None, shared.protocols, target=shared) as src:
        res = dbmerge.run(shared, src, su["admin"])
    assert res.imported == 1
    new_id = shared.conn.execute("SELECT id FROM cases WHERE case_number='500/26'").fetchone()[0]
    got = [r[1:] for r in stored(shared.conn, new_id)]
    assert got[:len(src_stored)] == src_stored          # same storage type and the same bytes
    got_rows = audit_store.rows(shared.conn, new_id)
    strip = lambda rs: [(r["at"], r["action"], r["user"], r["reason"], r["snapshot"], r["readable"]) for r in rs]
    assert strip(got_rows)[:len(src_rows)] == strip(src_rows)
    assert got_rows[len(src_rows)]["action"] == "import"           # the import's own row comes after
    assert any(r["snapshot"] == old_text for r in got_rows)
