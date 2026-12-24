"""Učenje diktata in the windows (v0.51): keeping each dictation for the user's own model, „Treniraj naš model
(prekucaj tačan diktat)” and the Administrator's „Učenje diktata…” (Podešavanja).

The main window calls:
  on_login(win)              after the sign-in: the user's words and corrections, the user's own model from the
                             server folder (copied in the background), playback of saved clips, the admin warning
  on_captured(win, item, d)  a final dictation pass: stored in the background (FLAC, encrypted), linked in the DB
  after_save(win)            clips dictated before the first save get the case id
  open_training(win)         the window to type the exact dictation
  show_settings(win)         Administrator only (auth.UI_OPTIONS "dictation_learning")

v0.59: the final pass uses the model dictation_models.choose_for() picks – the user's personal model, the shared
department model („Model odeljenja”, a new user starts on it) or the base model; the Administrator switches the
department model on and off and sees the comparison per user in „Učenje diktata…”.
"""
from __future__ import annotations

import threading
from datetime import date

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from .. import dictation
from .. import dictation_learn as L
from .. import dictation_models as M
from ..auth import ui_visible
from . import dbguard, theme
from .dictation import DictationBar

CHOICE_TEXT = {M.PERSONAL: "lični", M.DEPT: "odeljenja", M.BASE: "osnovni"}
DEPT_NOTE = ("Ispravljeni diktati svih korisnika koriste se i za zajednički model odeljenja; lični model svakog "
             "korisnika i dalje uči samo iz njegovih diktata.")
STATUS_TEXT = {"adopted": "usvojen novi model", "kept": "zadržan stari (novi nije bolji)", "skipped": "preskočeno",
               "failed": "greška", "running": "u toku"}


class _Bridge(QObject):
    stored = Signal(object)
    synced = Signal(object)


def _user(win):
    return getattr(win, "user", None)


def _db(win):
    return getattr(win, "db", None)


def _bridge(win) -> _Bridge:
    b = getattr(win, "_dict_bridge", None)
    if b is None:
        b = win._dict_bridge = _Bridge(win)
        b.stored.connect(lambda r: _stored(win, r))
        b.synced.connect(lambda r: _synced(win, r))
    return b


def learning_on(win) -> bool:
    db, user = _db(win), _user(win)
    if db is None or user is None:
        return False
    try:
        return L.recording_enabled(db.conn)
    except Exception:                                    # noqa: BLE001 (older database)
        return False


# ---------------------------------------------------------------- sign-in
def on_login(win) -> None:
    db, user = _db(win), _user(win)
    win._dict_pending = []
    if db is None:
        return
    username = user.username if user else None
    dictation.set_user_context(L.user_context(db.conn, username))
    DictationBar.AUDIO_PROVIDER = lambda: case_audio(win)
    DictationBar.TRAIN_VISIBLE = learning_on(win) and ui_visible(user, "dictation_train")
    form = getattr(win, "form", None)
    if form is not None and hasattr(form, "set_training_visible"):
        form.set_training_visible(DictationBar.TRAIN_VISIBLE)
    if not username:
        return
    upkeep(db)                                           # SL3: in the background pool, not on this thread
    root = L.model_dir(db)
    models = dictation.shared_models()
    try:
        kind, _version = M.choose_for(db.conn, root, username)
    except Exception:                                    # noqa: BLE001 (share out of reach: what this PC has)
        kind = M.PERSONAL if M.local_model(username) else M.BASE
    owner = M.owner(kind, username)
    local = M.local_model(owner) if owner else None      # what this PC has already, at once
    models.use_user_model(local, M.label(kind) if local else "")
    bridge = _bridge(win)

    def work():
        try:
            path, msg = M.sync(root, owner)
        except Exception as e:                           # noqa: BLE001
            path, msg = M.local_model(owner), f"{M.label(kind)} nije proveren ({e})"
        bridge.synced.emit((username, path, msg, kind))
    if owner and (M.needs_copy(root, owner) or root.is_dir()):
        threading.Thread(target=work, name="dictation-model-sync", daemon=True).start()
    if user is not None and ui_visible(user, "dictation_learning"):
        QTimer.singleShot(1500, win, lambda: _admin_warning(win))


def _upkeep_with(own) -> tuple[int, int]:
    """Audio that waited on this PC goes to the server folder; DA1: recordings not used for training within 30
    days are deleted. Each part on its own: one that fails (share out of reach) is done at the next sign-in."""
    moved = gone = 0
    try:
        moved = L.flush_local(own)
    except Exception as e:                               # noqa: BLE001 - the next sign-in tries again
        _note(e, "učenje diktata – prenos snimaka")
    try:
        gone = L.expire_unused(own)
    except Exception as e:                               # noqa: BLE001 - the next sign-in tries again
        _note(e, "učenje diktata – brisanje starih snimaka")
    return moved, gone


def _note(e: BaseException, where: str) -> None:
    from .. import errorhook
    try:
        errorhook.log_exception(e, where)
    except Exception:                                    # noqa: BLE001 - only a log line
        pass


def upkeep(db) -> int | None:
    """SL3 (slow network share): the copies of the waiting audio to the server folder and the 30-day deletions
    used to run on the window's thread at every sign-in (each file a network copy). They run in the program's
    background pool now, with a database connection of their own (a connection belongs to its thread). Returns
    the job's token (tests: dbguard.wait()), or None when it ran here (a database without a file)."""
    from types import SimpleNamespace
    from .. import storage
    path = getattr(db, "path", None)
    if path is None:
        _upkeep_with(db)
        return None
    key = getattr(db, "key", None)

    def work():
        conn = storage.connect(path, key)
        try:
            return _upkeep_with(SimpleNamespace(conn=conn, path=path, key=key))
        finally:
            conn.close()
    return dbguard.run(work, lambda _r: None, where="učenje diktata – kopije snimaka")


def _synced(win, result) -> None:
    username, path, msg, kind = result
    user = _user(win)
    if not user or user.username != username:
        return
    dictation.shared_models().use_user_model(path, M.label(kind) if path else "")
    if msg and hasattr(win, "statusBar"):
        win.statusBar().showMessage(f"Diktiranje: {msg}.", 6000)


def _admin_warning(win) -> None:
    db = _db(win)
    if db is None:
        return
    try:
        text = L.overdue_warning(db.conn)
    except Exception:                                    # noqa: BLE001
        return
    if not text:
        return
    s = QSettings()
    today = date.today().isoformat()
    if s.value("dict_warning_shown", "") == today:
        win.statusBar().showMessage(text, 15000)
        return
    s.setValue("dict_warning_shown", today)
    QMessageBox.warning(win, "Učenje diktata", text)


# ---------------------------------------------------------------- capture
def on_captured(win, item_id: str, data: dict) -> None:
    db, user = _db(win), _user(win)
    if db is None or user is None or not learning_on(win) or not L.worth_keeping(data.get("audio")):
        return
    if L.notice_needed(db.conn, user.username):
        QMessageBox.information(win, "Diktati se čuvaju za učenje", L.NOTICE)
        L.acknowledge_notice(db.conn, user.username)
    key, folder = L.audio_key(db), L.audio_dir(db)
    token = L.new_token()
    audio = data["audio"]
    info = {"token": token, "username": user.username, "item": item_id, "seconds": len(audio) / L.SAMPLE_RATE,
            "raw": data.get("raw") or "", "shown": data.get("shown"), "segments": data.get("segments") or [],
            "model": data.get("model") or "", "case_id": getattr(win, "case_id", None)}
    bridge = _bridge(win)

    def work():
        try:
            info["state"], info["size"] = L.store_audio(key, folder, token, audio)
        except Exception as e:                           # noqa: BLE001
            info["error"] = str(e)
        bridge.stored.emit(info)
    threading.Thread(target=work, name="dictation-store", daemon=True).start()


def _stored(win, info: dict) -> None:
    db = _db(win)
    if db is None:
        return
    if info.get("error"):
        win.statusBar().showMessage(f"Diktat nije sačuvan za učenje: {info['error']}", 8000)
        return
    try:
        cid = L.insert_clip(db.conn, info["token"], info["state"], info["size"], info["username"], info["item"],
                            info["seconds"], info["raw"], info["shown"], info["segments"], info["model"],
                            info["case_id"])
    except Exception as e:                               # noqa: BLE001 (network: the file stays, without a row)
        win.statusBar().showMessage(f"Diktat nije upisan u bazu: {e}", 8000)
        return
    if info["case_id"] is None:
        win._dict_pending = [*getattr(win, "_dict_pending", []), cid]
    elif getattr(win, "case_id", None) != info["case_id"]:
        pass                                             # the user moved on to another case meanwhile: it stays linked


def after_save(win) -> None:
    db, ids = _db(win), getattr(win, "_dict_pending", [])
    if db is None or not ids or getattr(win, "case_id", None) is None:
        return
    try:
        L.attach(db.conn, ids, win.case_id)
        win._dict_pending = []
    except Exception:                                    # noqa: BLE001
        pass


def leave_case(win) -> None:
    """Another case is opened: dictations of a case that was never saved went nowhere, so their audio is deleted
    at once (nothing could ever label them); „Reprodukuj” forgets the last dictation. A form with a dictation still
    running is never reused (form.reusable): it goes away, and its bar stops the dictation then (C62, _release)."""
    db, ids = _db(win), getattr(win, "_dict_pending", [])
    win._dict_pending = []
    if db is not None and ids:
        try:
            L.discard(db, ids)
        except Exception:                                # noqa: BLE001
            pass
    for bar in (win.form.dictation_bars() if getattr(win, "form", None) is not None else []):
        bar.last_audio = None


def case_audio(win):
    """Audio of the newest own clip of the open case (for „Reprodukuj” after the case was opened again)."""
    db, user = _db(win), _user(win)
    cid = getattr(win, "case_id", None)
    if db is None or user is None or cid is None:
        return None
    row = db.conn.execute("SELECT id FROM dictation_clips WHERE case_id=? AND username=? AND audio IN ('ok','local')"
                          " ORDER BY id DESC LIMIT 1", (cid, user.username)).fetchone()
    if not row:
        return None
    return L.load_audio(db, L.clip(db.conn, row[0]))


# ---------------------------------------------------------------- „Treniraj naš model”
class TrainDialog(QDialog):
    """The user's own recordings: listen (Reprodukuj), type exactly what was said, save. First the clips of the
    user's test set, then the newest."""

    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Treniraj naš model (prekucaj tačan diktat)")
        self.resize(980, 600)
        lay = QVBoxLayout(self)
        hint = QLabel("Pustite snimak (Reprodukuj) i ispravite tekst tako da bude TAČNO ono što ste izgovorili – i reči "
                      "koje ste kasnije u izveštaju promenili. Takvi tekstovi najviše uče vaš model; deo ostaje kao "
                      "vaš stalni test. Brojeve pišite ciframa (250 × 60 × 40 mm).")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.stats = QLabel()
        self.stats.setObjectName("hint")
        lay.addWidget(self.stats)
        split = QSplitter(Qt.Horizontal)
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._show)
        split.addWidget(self.list)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.play_btn = QPushButton("▶ Reprodukuj")
        self.play_btn.clicked.connect(self.toggle_play)
        row.addWidget(self.play_btn)
        self.info = QLabel()
        row.addWidget(self.info, 1)
        rl.addLayout(row)
        self.whisper = QLabel()
        self.whisper.setWordWrap(True)
        self.whisper.setObjectName("hint")
        rl.addWidget(self.whisper)
        self.edit = QPlainTextEdit()
        rl.addWidget(self.edit, 1)
        brow = QHBoxLayout()
        self.save_btn = QPushButton("Sačuvaj tačan tekst")
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self.save)
        self.skip_btn = QPushButton("Preskoči")
        self.skip_btn.clicked.connect(self.skip)
        brow.addStretch()
        brow.addWidget(self.skip_btn)
        brow.addWidget(self.save_btn)
        rl.addLayout(brow)
        split.addWidget(right)
        split.setSizes([330, 650])
        lay.addWidget(split, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._timer = QTimer(self, interval=250, timeout=self._poll)
        self.clips: list[L.Clip] = []
        self.reload()

    def reload(self) -> None:
        self.clips = L.clips_to_type(self.db.conn, self.user.username)
        self.list.blockSignals(True)
        self.list.clear()
        for c in self.clips:
            mark = "🧪 " if c.role == "test" else ""
            first = " ".join((c.shown_text or c.raw_text).split()[:8])
            it = QListWidgetItem(f"{mark}{c.created_at[:16].replace('T', ' ')} · {c.seconds:.0f} s\n{first}…")
            it.setToolTip("Iz vašeg test skupa" if c.role == "test" else "")
            self.list.addItem(it)
        self.list.blockSignals(False)
        s = L.seconds_by_role(self.db.conn, self.user.username)
        self.stats.setText(f"Prekucano tačno: {s['exact'] / 3600:.1f} h · vaš test skup: {s['test'] / 3600:.1f} h od "
                           f"{L.TEST_MAX_SECONDS // 3600} h · snimaka za prekucavanje: {len(self.clips)}")
        if self.clips:
            self.list.setCurrentRow(0)
            self._show(0)
        else:
            self._show(-1)

    def current(self) -> L.Clip | None:
        i = self.list.currentRow()
        return self.clips[i] if 0 <= i < len(self.clips) else None

    def _show(self, _row: int) -> None:
        self.stop()
        c = self.current()
        for w in (self.play_btn, self.save_btn, self.skip_btn, self.edit):
            w.setEnabled(c is not None)
        if c is None:
            self.edit.setPlainText("")
            self.whisper.setText("Nema snimaka za prekucavanje.")
            self.info.setText("")
            return
        self.info.setText(f"{c.seconds:.0f} s" + (" · test skup" if c.role == "test" else ""))
        self.whisper.setText(f"Whisper je napisao: {c.raw_text}")
        self.edit.setPlainText(L.proposal(c))

    def toggle_play(self) -> None:
        if self._timer.isActive():
            self.stop()
            return
        c = self.current()
        if c is None:
            return
        try:
            audio = L.load_audio(self.db, c)
            dictation.play(audio)
        except FileNotFoundError:
            QMessageBox.warning(self, "Reprodukuj", "Snimak više ne postoji (obrisan posle obuke ili nedostupan).")
            return
        except Exception as e:                           # noqa: BLE001
            QMessageBox.warning(self, "Reprodukuj", f"Reprodukcija nije moguća: {e}")
            return
        self.play_btn.setText("⏹ Zaustavi")
        self._timer.start()

    def _poll(self) -> None:
        if not dictation.playing():
            self.stop()

    def stop(self) -> None:
        if self._timer.isActive():
            dictation.stop_playback()
        self._timer.stop()
        self.play_btn.setText("▶ Reprodukuj")

    def save(self) -> None:
        c = self.current()
        if c is None:
            return
        try:
            L.save_exact(self.db.conn, c.id, self.edit.toPlainText(), self.user.username)
        except (ValueError, PermissionError) as e:
            QMessageBox.warning(self, "Treniraj", str(e))
            return
        row = self.list.currentRow()
        self.reload()
        if self.clips:
            self.list.setCurrentRow(min(row, len(self.clips) - 1))

    def skip(self) -> None:
        row = self.list.currentRow()
        if row + 1 < self.list.count():
            self.list.setCurrentRow(row + 1)

    def done(self, r):
        self.stop()
        super().done(r)


def open_training(win) -> None:
    db, user = _db(win), _user(win)
    if db is None or user is None or not ui_visible(user, "dictation_train"):
        return
    TrainDialog(db, user, win).exec()


# ---------------------------------------------------------------- Administrator: „Učenje diktata…”
class SettingsDialog(QDialog):
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Učenje diktata")
        self.resize(1000, 860)
        lay = QVBoxLayout(self)
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        theme.set_tone(self.warning, "alarm")
        self.warning.setStyleSheet("font-weight: bold;")
        lay.addWidget(self.warning)

        box = QGroupBox("Snimanje i obuka")
        form = QFormLayout(box)
        self.record = QCheckBox("Čuvaj diktate za učenje (lični model uči samo iz diktata svog korisnika)")
        self.record.setChecked(L.recording_enabled(db.conn))
        form.addRow(self.record)
        self.interval = QComboBox()
        for days, label in L.INTERVALS.items():
            self.interval.addItem(label, days)
        self.interval.setCurrentIndex(self.interval.findData(L.interval_days(db.conn)))
        form.addRow("Obuka na računaru za obuku:", self.interval)
        self.audio_dir = QLineEdit(L._setting(db.conn, L.S_AUDIO_DIR) or "")
        self.audio_dir.setPlaceholderText(str(L.audio_dir(db)))
        form.addRow("Folder snimaka (šifrovano):", self.audio_dir)
        self.model_dir = QLineEdit(L._setting(db.conn, L.S_MODEL_DIR) or "")
        self.model_dir.setPlaceholderText(str(L.model_dir(db)))
        form.addRow("Folder modela:", self.model_dir)
        row = QHBoxLayout()
        self.train_btn = QPushButton("Obuči model diktata")
        self.train_btn.setToolTip("Računar za obuku počinje pri sledećoj proveri (zadatak „Obuka diktata”).")
        self.train_btn.clicked.connect(self.request)
        row.addWidget(self.train_btn)
        self.round_state = QLabel()
        self.round_state.setWordWrap(True)
        row.addWidget(self.round_state, 1)
        form.addRow(row)
        lay.addWidget(box)

        dbox = QGroupBox("Model odeljenja")
        dl_ = QVBoxLayout(dbox)
        self.dept_on = QCheckBox("Zajednički model odeljenja (obučava se na diktatima svih korisnika; novi korisnik "
                                 "diktira njime dok njegov lični model ne bude bolji)")
        self.dept_on.setChecked(L.department_enabled(db.conn))
        dl_.addWidget(self.dept_on)
        note = QLabel(DEPT_NOTE)
        note.setWordWrap(True)
        dl_.addWidget(note)
        self.dept_state = QLabel()
        self.dept_state.setWordWrap(True)
        dl_.addWidget(self.dept_state)
        self.compare = QTableWidget(0, 6)
        self.compare.setHorizontalHeaderLabels(["Korisnik", "Test (h)", "Osnovni", "Odeljenja", "Lični", "Koristi"])
        self.compare.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.compare.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.compare.horizontalHeader().setStretchLastSection(True)
        self.compare.setToolTip("Ponderisana greška na test skupu svakog korisnika posle poslednje obuke "
                                "(manje je bolje).")
        dl_.addWidget(self.compare)
        drow = QHBoxLayout()
        for text, slot in (("Vrati prethodni model odeljenja", self.rollback_dept),
                           ("Izvezi model odeljenja…", self.export_dept)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            drow.addWidget(b)
        drow.addStretch()
        dl_.addLayout(drow)
        lay.addWidget(dbox, 1)

        ubox = QGroupBox("Korisnici")
        ul = QVBoxLayout(ubox)
        self.users = QTableWidget(0, 9)
        self.users.setHorizontalHeaderLabels(["Korisnik", "Čeka (h)", "Spremno (h)", "Nepotpisano (h)", "Test (h)",
                                              "Prekucano (h)", "Na serveru (MB)", "Model", "Poslednja obuka"])
        self.users.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.users.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.users.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        ul.addWidget(self.users)
        brow = QHBoxLayout()
        for text, slot in (("Ispravke…", self.show_fixes), ("Vrati prethodni model", self.rollback),
                           ("Izvezi model…", self.export), ("Uvezi model na ovaj računar…", self.import_)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            brow.addWidget(b)
        brow.addStretch()
        ul.addLayout(brow)
        lay.addWidget(ubox, 1)

        rbox = QGroupBox("Dnevnik obuke")
        rl = QVBoxLayout(rbox)
        self.rounds = QTableWidget(0, 8)
        self.rounds.setHorizontalHeaderLabels(["Početak", "Korisnik", "Ishod", "Obuka (h)", "Test (h)",
                                               "Greška pre", "Greška posle", "Napomena"])
        self.rounds.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.rounds.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.rounds.horizontalHeader().setStretchLastSection(True)
        rl.addWidget(self.rounds)
        lay.addWidget(rbox, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Close)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.refresh()

    def refresh(self) -> None:
        conn = self.db.conn
        warn = L.overdue_warning(conn)
        self.warning.setText(warn or "")
        self.warning.setVisible(bool(warn))
        req, lock = L.requested(conn), L._setting(conn, L.S_LOCK)
        last = L._setting(conn, L.S_LAST)
        parts = []
        if lock:
            parts.append(f"obuka je u toku ({lock.replace('|', ', ')})")
        if req:
            parts.append(f"zatraženo {req.split('|')[0][:16].replace('T', ' ')}")
        parts.append(f"poslednja završena obuka: {last[:16].replace('T', ' ') if last else 'još nije bilo'}")
        self.round_state.setText("; ".join(parts))
        rows = L.waiting(conn)
        self.users.setRowCount(len(rows))
        for i, r in enumerate(rows):
            model = f"v{r['version']} ({r['wer'] * 100:.1f}%)" if r["version"] and r["wer"] is not None else \
                (f"v{r['version']}" if r["version"] else "osnovni")
            last = (r["last_round"] or "")[:10]
            if r["last_status"]:
                last += f" – {STATUS_TEXT.get(r['last_status'], r['last_status'])}"
            vals = [r["username"], f"{r['waiting_h']:.1f}", f"{r['ready_h']:.1f}", f"{r['unsigned_h']:.1f}",
                    f"{r['test_h']:.1f}", f"{r['exact_h']:.1f}", f"{r['stored_mb']:,.0f}", model, last]
            for j, v in enumerate(vals):
                self.users.setItem(i, j, QTableWidgetItem(v))
        self._refresh_dept()
        rr = conn.execute("SELECT started_at, username, status, train_seconds, test_seconds, wer_before, wer_after,"
                          " message FROM dictation_rounds ORDER BY id DESC LIMIT 100").fetchall()
        self.rounds.setRowCount(len(rr))
        pct = lambda v: f"{v * 100:.1f}%" if v is not None else ""    # noqa: E731
        hrs = lambda v: f"{v / 3600:.1f}" if v else ""                 # noqa: E731
        for i, (st, u, status, tr, te, wb, wa, msg) in enumerate(rr):
            u = "Model odeljenja" if u == M.DEPARTMENT else u
            vals = [(st or "")[:16].replace("T", " "), u or "", STATUS_TEXT.get(status, status), hrs(tr), hrs(te),
                    pct(wb), pct(wa), msg or ""]
            for j, v in enumerate(vals):
                self.rounds.setItem(i, j, QTableWidgetItem(v))

    def _refresh_dept(self) -> None:
        conn, root = self.db.conn, L.model_dir(self.db)
        cur = conn.execute("SELECT version, wer FROM dictation_models WHERE username=? AND status='current'",
                           (M.DEPARTMENT,)).fetchone()
        ev = L.dept_eval(conn)
        if not L.department_enabled(conn):
            state = "Isključen: ne obučava se i ne koristi; svako diktira ličnim ili osnovnim modelom."
        elif cur:
            state = f"Važi model odeljenja v{cur[0]}" + (f" (prosečna greška {cur[1] * 100:.1f}%)" if cur[1] is not None
                                                          else "")
        else:
            state = "Model odeljenja još ne postoji (nastaje pri sledećoj obuci, kad postoje test snimci)."
        if ev.get("at"):
            state += f". Poslednje poređenje: {ev['at'][:16].replace('T', ' ')}"
        self.dept_state.setText(state)
        users = ev.get("users") or {}
        dept_v = M.current(root, M.DEPARTMENT).get("version") if L.department_enabled(conn) else None
        pct = lambda v: f"{v * 100:.1f}%" if v is not None else "–"    # noqa: E731
        self.compare.setRowCount(len(users))
        for i, (u, r) in enumerate(sorted(users.items())):
            personal = M.current(root, u).get("version")
            choice = M.choose(personal, dept_v, L.department_enabled(conn), r)
            dept = pct(r.get("dept"))
            if r.get("dept_new") is not None:
                dept += f" (novi {pct(r['dept_new'])}, nije usvojen)"
            vals = [u, f"{r.get('test_h') or 0:.1f}", pct(r.get("stock")), dept, pct(r.get("personal")),
                    CHOICE_TEXT.get(choice, choice)]
            for j, v in enumerate(vals):
                self.compare.setItem(i, j, QTableWidgetItem(v))

    def rollback_dept(self) -> None:
        if not self._allowed() or QMessageBox.question(
                self, "Vrati prethodni model odeljenja", "Svi koji diktiraju modelom odeljenja vraćaju se na njegovu "
                "prethodnu verziju. Nastaviti?") != QMessageBox.Yes:
            return
        try:
            state = M.rollback(L.model_dir(self.db), M.DEPARTMENT)
        except (OSError, M.PackageError) as e:
            QMessageBox.warning(self, "Vrati prethodni model odeljenja", str(e))
            return
        M.record_rollback(self.db.conn, M.DEPARTMENT, state)
        self.refresh()
        QMessageBox.information(self, "Vrati prethodni model odeljenja", f"Važi model odeljenja v{state['version']} "
                                "(pri sledećoj prijavi korisnika).")

    def export_dept(self) -> None:
        self._export(M.DEPARTMENT, f"diktat-odeljenje{M.PACKAGE_EXT}")

    def selected_user(self) -> str | None:
        row = self.users.currentRow()
        it = self.users.item(row, 0) if row >= 0 else None
        if it is None:
            QMessageBox.information(self, "Učenje diktata", "Izaberite korisnika u tabeli.")
            return None
        return it.text()

    def _allowed(self) -> bool:
        return self.user is None or self.user.can("settings")

    def save(self) -> None:
        if not self._allowed():
            return
        L.set_recording(self.db.conn, self.record.isChecked())
        L.set_department(self.db.conn, self.dept_on.isChecked())
        L.set_interval(self.db.conn, int(self.interval.currentData()))
        L.set_folders(self.db, self.audio_dir.text(), self.model_dir.text())
        self.accept()

    def request(self) -> None:
        if not self._allowed():
            return
        L.request_round(self.db.conn, self.user.username if self.user else "admin")
        self.refresh()
        QMessageBox.information(self, "Obuči model diktata",
                                "Zahtev je upisan. Računar za obuku ga izvršava pri sledećoj proveri (zadatak „Obuka "
                                "diktata”, ili ručno „Obuka diktata.bat” na tom računaru). Rezultat je u dnevniku.")

    def show_fixes(self) -> None:
        u = self.selected_user()
        if u:
            FixesDialog(self.db, u, self).exec()

    def rollback(self) -> None:
        u = self.selected_user()
        if not u or QMessageBox.question(self, "Vrati prethodni model",
                                         f"Korisnik {u} se vraća na prethodnu verziju svog modela. Nastaviti?") \
                != QMessageBox.Yes:
            return
        try:
            state = M.rollback(L.model_dir(self.db), u)
        except (OSError, M.PackageError) as e:
            QMessageBox.warning(self, "Vrati prethodni model", str(e))
            return
        M.record_rollback(self.db.conn, u, state)
        self.refresh()
        QMessageBox.information(self, "Vrati prethodni model", f"Važi verzija v{state['version']} (pri sledećoj "
                                "prijavi korisnika).")

    def export(self) -> None:
        u = self.selected_user()
        if u:
            self._export(u, f"diktat-{M.safe_name(u)}{M.PACKAGE_EXT}")

    def _export(self, u: str, name: str) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Izvezi model diktata", name, f"Model diktata (*{M.PACKAGE_EXT})")
        if not path:
            return
        try:
            out = M.export_package(L.model_dir(self.db), u, path)
        except (OSError, M.PackageError) as e:
            QMessageBox.warning(self, "Izvezi model", str(e))
            return
        QMessageBox.information(self, "Izvezi model", f"Sačuvano: {out}\nNa drugom računaru: Podešavanja → Učenje "
                                "diktata → Uvezi model na ovaj računar.")

    def import_(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Uvezi model diktata", "", f"Model diktata (*{M.PACKAGE_EXT})")
        if not path:
            return
        try:
            m = M.import_package(path)
        except (OSError, M.PackageError, ValueError) as e:
            QMessageBox.warning(self, "Uvezi model", f"Paket nije ispravan: {e}")
            return
        if m["username"] == M.DEPARTMENT:
            QMessageBox.information(self, "Uvezi model", f"Model odeljenja v{m['version']} je proveren i važi na ovom "
                                    "računaru od sledeće prijave (za korisnike koji diktiraju modelom odeljenja).")
            return
        QMessageBox.information(self, "Uvezi model", f"Model v{m['version']} korisnika {m['username']} je proveren i "
                                "važi na ovom računaru od sledeće prijave tog korisnika.")


class FixesDialog(QDialog):
    """Corrections learned for one user (Whisper's word -> the signed word); the Administrator can switch one off."""

    def __init__(self, db, username: str, parent=None):
        super().__init__(parent)
        self.db, self.username = db, username
        self.setWindowTitle(f"Naučene ispravke – {username}")
        self.resize(560, 460)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Reč koju Whisper piše → reč koju korisnik potpisuje. Isključena ispravka se ne primenjuje."))
        self.fixes = L.fixes(db.conn, username, include_off=True)
        self.table = QTableWidget(len(self.fixes), 4)
        self.table.setHorizontalHeaderLabels(["Primenjuje se", "Whisper", "Ispravno", "Puta"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for i, f in enumerate(self.fixes):
            on = QTableWidgetItem()
            on.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            on.setCheckState(Qt.Checked if f["enabled"] else Qt.Unchecked)
            self.table.setItem(i, 0, on)
            for j, v in enumerate((f["wrong"], f["right"], f"{f['n']} od {f['seen']}"), 1):
                it = QTableWidgetItem(v)
                it.setFlags(Qt.ItemIsEnabled)
                self.table.setItem(i, j, it)
        lay.addWidget(self.table)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def save(self) -> None:
        for i, f in enumerate(self.fixes):
            on = self.table.item(i, 0).checkState() == Qt.Checked
            if on != f["enabled"]:
                L.set_fix_enabled(self.db.conn, self.username, f["wrong"], on)
        self.accept()


def show_settings(win) -> None:
    db, user = _db(win), _user(win)
    if db is None or (user is not None and not ui_visible(user, "dictation_learning")):
        return
    SettingsDialog(db, user, win).exec()
    on_login(win)                                        # the switch and the corrections apply at once
