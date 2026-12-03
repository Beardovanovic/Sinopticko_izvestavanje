"""Organ check of grossing photos, part 3: scheduled retraining (organ_train), the one-step backup of the
classifier, which groups changed state, and the Administrator's window. Synthetic embeddings; no model file
needed and no test is skipped."""
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import organ_check as OC
from sinoptik import organ_train as OT
from sinoptik import workplace

ROOT = Path(__file__).resolve().parents[1]
GROUPS = OC.load_groups()
NOW = datetime(2026, 12, 20, 23, 30)


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def db(tmp_path):
    from sinoptik.db import CaseDB
    return CaseDB(tmp_path / "server" / "sinoptik.db")


@pytest.fixture
def strong():
    old = workplace.current_role()
    workplace.set_current(workplace.STRONG, host="JAKI-PC")
    yield
    workplace.set_current(old)


def _clusters(spec: dict, seed: int = 0, spread: float = 0.8):
    rng = np.random.default_rng(seed)
    centre = {g: rng.normal(size=OC.EMBED_DIM) for g in spec}
    X, y, c = [], [], []
    for g, (n_cases, per) in spec.items():
        for i in range(n_cases):
            cc = centre[g] + rng.normal(scale=0.5, size=OC.EMBED_DIM)
            for _ in range(per):
                X.append(cc + rng.normal(scale=spread, size=OC.EMBED_DIM))
                y.append(g)
                c.append(f"{g}-{i}")
    return OC.l2norm(np.array(X)), y, c


def _payload(spec, when="2026-12-02T18:00:00", auto=False):
    X, y, c = _clusters(spec)
    model, results = OC.evaluate(X, y, c, GROUPS)
    return OC.payload_of(model, results, {"created_at": when, "photos": len(y), "auto": auto}), results


def _role(db, role):
    workplace.create(db.conn)
    with db.conn:
        db.conn.execute("INSERT OR REPLACE INTO workplaces (host, role) VALUES (?, ?)", ("JAKI-PC", role))


# ---------------------------------------------------------------- backup and group changes
def test_new_classifier_keeps_the_old_one_as_a_one_step_backup(db):
    first, _ = _payload({"dojka": (60, 3), "kolon": (60, 3), OC.OTHER: (30, 2)})
    assert OC.previous(db) is None
    OC.replace_classifier(db, first)
    assert OC.previous(db) is None                              # nothing before the first one
    second, _ = _payload({"dojka": (60, 3), "kolon": (20, 3), OC.OTHER: (30, 2)}, when="2026-12-16T23:30:00")
    OC.replace_classifier(db, second)
    assert OC.current(db) == second and OC.previous(db) == first
    back = OC.restore_previous(db)                               # „Vrati prethodni klasifikator”
    assert back == first and OC.current(db) == first and OC.previous(db) == second   # and the same step back again
    OC.previous_path(db).write_text("{}", encoding="utf-8")      # a damaged backup is never put in place
    with pytest.raises(OC.OrganCheckError):
        OC.restore_previous(db)
    assert OC.current(db) == first


def test_group_changes_name_groups_switched_on_and_off():
    a = {"enabled": ["dojka", "kolon"]}
    b = {"enabled": ["dojka", "jetra"]}
    ch = OC.group_changes(a, b, GROUPS)
    assert ch == {"on": ["jetra"], "off": ["debelo crevo i rektum"]}
    assert OC.changes_text(ch) == "uključene: jetra; isključene (više ne prolaze proveru): debelo crevo i rektum"
    assert OC.changes_text(OC.group_changes(a, a, GROUPS)) == "nijedna grupa nije promenila stanje"
    assert OC.group_changes(None, a, GROUPS)["on"] == ["dojka", "debelo crevo i rektum"]


def test_a_group_that_no_longer_passes_is_switched_off_by_retraining(db):
    """The same gates as the Administrator's window: with too few cases left, 'kolon' is off in the new file."""
    first, _ = _payload({"dojka": (60, 3), "kolon": (60, 3), OC.OTHER: (30, 2)})
    OC.replace_classifier(db, first)
    second, results = _payload({"dojka": (60, 3), "kolon": (20, 3), OC.OTHER: (30, 2)})
    by = {r.key: r for r in results}
    assert not by["kolon"].enabled and by["kolon"].why == OC.WHY_FEW and by["dojka"].enabled
    assert OC.group_changes(first, second, GROUPS) == {"on": [], "off": ["debelo crevo i rektum"]}


# ---------------------------------------------------------------- when a scheduled run trains
def test_interval_due_request_and_overdue(db):
    c = db.conn
    assert OT.interval_days(c) == 14 and OT.due(c, NOW)          # never trained: due
    with c:
        c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (OT.S_LAST, "2026-12-10T23:31:00"))
    assert not OT.due(c, NOW) and OT.overdue_warning(c, NOW) is None
    assert OT.due(c, NOW + timedelta(days=4))                      # 14 days (less two hours) after the last one
    assert "kasni" in OT.overdue_warning(c, NOW + timedelta(days=7))
    OT.request(c, "admin")
    assert OT.due(c, NOW) and OT.requested(c).endswith("|admin")
    with c:
        c.execute("DELETE FROM settings WHERE key = ?", (OT.S_REQUEST,))
    OT.set_interval(c, 0)                                          # „samo ručno”: never on its own, never late
    assert not OT.due(c, NOW + timedelta(days=60)) and OT.overdue_warning(c, NOW + timedelta(days=60)) is None
    with pytest.raises(ValueError):
        OT.set_interval(c, 3)


def test_lock_keeps_a_second_run_out_and_a_stale_lock_is_taken(db):
    c = db.conn
    assert OT.acquire_lock(c, "JAKI-PC", NOW) is None
    assert OT.acquire_lock(c, "DRUGI-PC", NOW + timedelta(hours=1)).startswith("JAKI-PC|")
    assert OT.acquire_lock(c, "DRUGI-PC", NOW + timedelta(hours=13)) is None
    OT.release_lock(c, "JAKI-PC")                                  # not its lock any more: left alone
    assert db.setting(OT.S_LOCK).startswith("DRUGI-PC|")
    OT.release_lock(c, "DRUGI-PC")
    assert db.setting(OT.S_LOCK) is None


class _Out:
    def __init__(self, payload, changes, results):
        self.payload, self.changes, self.results = payload, changes, results
        self.photos, self.embedded, self.seconds = 330, 12, 90.0


def test_scheduled_run_trains_when_due_and_logs_the_changes(db, strong):
    _role(db, workplace.STRONG)
    first, _ = _payload({"dojka": (60, 3), "kolon": (60, 3), OC.OTHER: (30, 2)})
    OC.replace_classifier(db, first)
    second, results = _payload({"dojka": (60, 3), "kolon": (20, 3), OC.OTHER: (30, 2)}, auto=True)
    calls, lines = [], []

    def trainer(d, **kw):
        calls.append(kw)
        assert db.setting(OT.S_LOCK).startswith("JAKI-PC|")           # holds the lock while it trains
        changes = OC.group_changes(OC.current(d), second, GROUPS)
        OC.replace_classifier(d, {**second, "changes": changes})
        return _Out(second, changes, results)
    OT.request(db.conn, "admin")
    assert OT.run(db, if_due=True, trainer=trainer, host="JAKI-PC", now=NOW, log=lines.append) == 0
    assert len(calls) == 1 and calls[0]["user"] is None
    assert OT.requested(db.conn) is None and db.setting(OT.S_LAST) == NOW.isoformat(timespec="seconds")
    assert db.setting(OT.S_LOCK) is None
    text = "\n".join(lines)
    assert "zatražio admin" in text and "isključene (više ne prolaze proveru): debelo crevo i rektum" in text
    assert "debelo crevo i rektum: slučajeva" in text and "premalo podataka" in text
    assert OC.previous(db) == first                                  # the Administrator can go back
    # the next evening: not due, nothing trained
    lines.clear()
    assert OT.run(db, if_due=True, trainer=trainer, host="JAKI-PC", now=NOW + timedelta(days=1),
                  log=lines.append) == 0
    assert len(calls) == 1 and "nije na redu" in lines[0]


def test_failed_training_keeps_the_classifier_and_the_request(db, strong):
    _role(db, workplace.STRONG)
    first, _ = _payload({"dojka": (60, 3), "kolon": (60, 3), OC.OTHER: (30, 2)})
    OC.replace_classifier(db, first)
    OT.request(db.conn, "admin")
    lines = []

    def trainer(d, **kw):
        raise OC.OrganCheckError("Obuka je prekinuta.")
    assert OT.run(db, if_due=True, trainer=trainer, host="JAKI-PC", now=NOW, log=lines.append) == 1
    assert OC.current(db) == first and OT.requested(db.conn) and db.setting(OT.S_LAST) is None
    assert db.setting(OT.S_LOCK) is None and "ostaje kakav je bio" in lines[-1]


def test_runs_only_on_the_strong_pc_and_with_the_model(db, monkeypatch):
    _role(db, workplace.GROSSING)
    lines = []
    called = []
    assert OT.run(db, trainer=lambda d, **kw: called.append(1), host="JAKI-PC", now=NOW, log=lines.append) == 0
    assert not called and "samo na Jakom računaru" in lines[-1]
    _role(db, workplace.STRONG)
    monkeypatch.setattr(OC, "model_ready", lambda *a, **k: (False, "Nema modela za proveru organa (x)."))
    assert OT.run(db, host="JAKI-PC", now=NOW, log=lines.append) == 0 and "Nema modela" in lines[-1]
    workplace.set_current(None)


def test_dry_run_trains_nothing(db, strong):
    _role(db, workplace.STRONG)
    first, _ = _payload({"dojka": (60, 3), "kolon": (60, 3), OC.OTHER: (30, 2)})
    OC.replace_classifier(db, first)
    lines = []
    assert OT.run(db, dry=True, trainer=lambda d, **kw: 1 / 0, host="JAKI-PC", now=NOW, log=lines.append) == 0
    assert "Suvo" in lines[-1] and "dojka" in lines[-1] and db.setting(OT.S_LAST) is None
    workplace.set_current(None)


def test_training_records_changes_and_backup(db, tmp_path):
    """organ_check.train itself: the file it writes names the changes, and the one before is the backup."""
    first, _ = _payload({"dojka": (60, 3), "kolon": (60, 3), OC.OTHER: (30, 2)})
    first["enabled"] = ["dojka"]
    OC.replace_classifier(db, first)
    X, y, c = _clusters({"dojka": (60, 3), "kolon": (60, 3), OC.OTHER: (30, 2)})
    from sinoptik import organ_check as M

    def fake_collect(conn, folders, groups, decisions=None):
        col = M.Collected()
        col.samples = [M.Sample(f"k{i}", f"p{i}.jpg", 1, 1.0, c[i], y[i]) for i in range(len(y))]
        return col

    class Cache:
        def get(self, key, size, mtime):
            return X[int(key[1:])]

        def put_many(self, rows):
            pass

        def close(self):
            pass
    import sinoptik.organ_check as mod
    orig = mod.collect
    mod.collect = fake_collect
    try:
        out = OC.train(db, cache=Cache(), folders=[], now=datetime(2026, 12, 16, 23, 30))
    finally:
        mod.collect = orig
    assert out.changes == {"on": ["debelo crevo i rektum"], "off": []}
    assert OC.current(db)["changes"] == out.changes and OC.current(db)["auto"] is True
    assert OC.previous(db) == first


# ---------------------------------------------------------------- the window and the files
def test_window_interval_request_and_going_back(qapp, db):
    from sinoptik.ui.organ_check import OrganCheckDialog
    admin = db.users.create("admin", "Admin", "admin", "lozinka-1234", must_change=False)
    first, _ = _payload({"dojka": (60, 3), "kolon": (60, 3), OC.OTHER: (30, 2)})
    OC.replace_classifier(db, first)
    second, _ = _payload({"dojka": (60, 3), "kolon": (20, 3), OC.OTHER: (30, 2)}, when="2026-12-16T23:30:00",
                         auto=True)
    second["changes"] = OC.group_changes(first, second, GROUPS)
    OC.replace_classifier(db, second)
    dlg = OrganCheckDialog(db, admin)
    assert dlg.interval.currentData() == 14 and dlg.interval.count() == 4
    assert "(automatska)" in dlg.last.text() and "isključene (više ne prolaze proveru)" in dlg.last.text()
    dlg.interval.setCurrentIndex(dlg.interval.findData(30))
    assert OT.interval_days(db.conn) == 30
    assert dlg.request_btn.isEnabled()
    dlg.ask_training()
    assert OT.requested(db.conn).endswith("|admin") and not dlg.request_btn.isEnabled()
    assert "23:30" in dlg.auto_note.text()
    assert dlg.back_btn.isEnabled()
    dlg.go_back()
    assert OC.current(db) == first and "prethodni" in dlg.state.text()
    dlg.close()


def test_schedule_bat_and_main_flag(tmp_path):
    bat = ROOT / "tools" / "portable" / OT.SCHEDULE_BAT
    raw = bat.read_bytes()
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")      # CRLF, as every .bat of the zip
    text = raw.decode("ascii")
    assert '--obuka-organa --ako-treba' in text and "/ST 23:30" in text and OT.TASK_NAME in text
    names = (ROOT / "tools" / "portable" / "build_portable.py").read_text(encoding="utf-8")
    assert OT.SCHEDULE_BAT in names
    main = (ROOT / "main.py").read_text(encoding="utf-8")
    assert '"--obuka-organa" in sys.argv' in main and "organ_train.main" in main
