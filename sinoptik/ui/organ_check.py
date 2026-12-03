"""„Provera organa na fotografijama” (v0.67.0, part 1 of 3): the Administrator's training window.

Podešavanja → Provera organa na fotografijama… (Administrator only, auth.UI_OPTIONS "organ_check"). It shows the
table of the last training on any PC (it is read from the classifier file next to the database) and trains on the
strong PC (workplace STRONG) when the DINOv2 model is there.
Part 2: the indexing PC warns about photos of the switched-on groups in „Predlozi” and on the case's photo tab;
the tick „Prikazuj upozorenja” (shared setting organ_check_enabled, on by default) turns that off everywhere.
Part 3: „Automatska obuka” (organ_train: manual only / 7 / 14 / 30 days, the task „Zakazi obuku provere
organa.bat” on the strong PC), „Zatraži obuku na Jakom računaru” from any PC, which groups the last training
switched on or off, and „Vrati prethodni klasifikator” (one step back).
"""
from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QMessageBox, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import organ_check as OC
from .. import organ_train as OT
from .. import workplace
from ..auth import ui_visible
from . import theme

TITLE = "Provera organa na fotografijama"
ADMIN_ONLY = "Proveru organa podešava i obučava samo administrator."
INTRO = ("Program uči kako izgledaju organi na fotografijama makroskopije iz vaše arhive: svaka fotografija "
         "dodeljena slučaju sa poznatim protokolom je primer, niko ništa ne označava ručno. Uči na 80 % slučajeva, a "
         "proverava na ostalih 20 % (celi slučajevi). Fotografije ne napuštaju bolničku mrežu.\n"
         "Posle svakog indeksiranja računar koji indeksira fotografije (treba mu i model) proverava fotografije "
         "iz poslednjih 45 dana za uključene grupe. Fotografija koja ne liči na organ svog slučaja dobija "
         "upozorenje „Ne liči na fotografiju …, proveriti” u Predlozima fotografija i na kartici Fotografije "
         "slučaja. Program samo upozorava: nijednu fotografiju ne premešta niti joj menja slučaj.")
WARN_TICK = "Prikazuj upozorenja „ne liči na organ” (Predlozi fotografija i kartica Fotografije)"
RULES = (f"Grupa se uključuje tek sa najmanje {OC.MIN_CASES} slučajeva i {OC.MIN_PHOTOS} fotografija, i samo ako bi na "
         f"slučajevima za proveru lažno upozorila na najviše {OC.MAX_FALSE_ALARM * 100:.0f} % svojih fotografija, a "
         f"prepoznala bar {OC.MIN_CATCH * 100:.0f} % tuđih fotografija dodeljenih njoj greškom. Grupe sa premalo "
         "podataka nisu greška: uključiće se same kada se skupi dovoljno fotografija.")
COLUMNS = ("Grupa organa", "Slučajeva", "Fotografija", "Tačnost", "Lažna upozorenja", "Prepoznaje pogrešne",
           "Uključena", "Napomena")
TIPS = (None, "Slučajeva sa bar jednom fotografijom (za uključivanje najmanje %d)" % OC.MIN_CASES,
        "Fotografija (za uključivanje najmanje %d)" % OC.MIN_PHOTOS,
        "Na slučajevima za proveru: koliko svojih fotografija grupa prepozna kao svoje",
        "Na slučajevima za proveru: koliko svojih fotografija bi dobilo upozorenje (dozvoljeno najviše %d %%)"
        % round(OC.MAX_FALSE_ALARM * 100),
        "Na slučajevima za proveru: koliko fotografija drugih grupa, dodeljenih ovoj greškom, bi dobilo upozorenje "
        "(potrebno bar %d %%)" % round(OC.MIN_CATCH * 100), None, None)


class _Bridge(QObject):
    progress = Signal(int, int, str)
    finished = Signal(object)
    failed = Signal(str)


class _DbView:
    """The department database for the training thread: its own connection (sqlite connections stay in the thread
    that opened them)."""

    def __init__(self, db):
        from .. import storage
        self.path, self.key = db.path, getattr(db, "key", None)
        self.conn = storage.connect(self.path, self.key)

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass


def can_train_here() -> tuple[bool, str]:
    """(can, why not) on this PC."""
    if not workplace.is_training_pc():
        return False, ("Obuka radi samo na Jakom računaru (Podešavanja → Radna mesta računara). Ovde se vide "
                       "rezultati poslednje obuke.")
    ok, why = OC.model_ready()
    return ok, ("" if ok else why)


class OrganCheckDialog(QDialog):
    def __init__(self, db, user, parent=None, trainer=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self._trainer = trainer or OC.train               # tests give their own
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.bridge = _Bridge(self)
        self.bridge.progress.connect(self._progress)
        self.bridge.finished.connect(self._finished)
        self.bridge.failed.connect(self._failed)
        self.setWindowTitle(TITLE)
        self.resize(1040, 760)
        lay = QVBoxLayout(self)
        intro = QLabel(INTRO)
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.last = QLabel()
        self.last.setWordWrap(True)
        self.last.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.last)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        for i, tip in enumerate(TIPS):
            if tip:
                self.table.horizontalHeaderItem(i).setToolTip(tip)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(len(COLUMNS) - 1, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        rules = QLabel(RULES)
        rules.setWordWrap(True)
        theme.set_tone(rules, "muted")
        lay.addWidget(rules)
        self.skipped = QLabel()
        self.skipped.setWordWrap(True)
        theme.set_tone(self.skipped, "muted")
        lay.addWidget(self.skipped)

        self.warn_box = QCheckBox(WARN_TICK)
        self.warn_box.setToolTip("Važi za sve računare. Isključeno: provera se ne radi i upozorenja se ne "
                                 "prikazuju; obuka i tabela ostaju.")
        try:
            self.warn_box.setChecked(OC.warnings_enabled(self.db.conn))
        except Exception:
            self.warn_box.setChecked(True)
        self.warn_box.toggled.connect(self._set_warnings)
        lay.addWidget(self.warn_box)
        auto = QHBoxLayout()
        auto.addWidget(QLabel("Automatska obuka na Jakom računaru:"))
        self.interval = QComboBox()
        for days, text in OT.INTERVALS.items():
            self.interval.addItem(text, days)
        try:
            self.interval.setCurrentIndex(self.interval.findData(OT.interval_days(self.db.conn)))
        except Exception:
            self.interval.setCurrentIndex(self.interval.findData(OT.DEFAULT_INTERVAL))
        self.interval.setToolTip(f"Zadatak „{OT.TASK_NAME}” (pravi ga „{OT.SCHEDULE_BAT}” na Jakom računaru) "
                                 "svako veče u 23:30 obučava kada je na redu")
        self.interval.currentIndexChanged.connect(self._set_interval)
        auto.addWidget(self.interval)
        auto.addStretch(1)
        lay.addLayout(auto)
        self.auto_note = QLabel()
        self.auto_note.setWordWrap(True)
        lay.addWidget(self.auto_note)
        self.here = QLabel()
        self.here.setWordWrap(True)
        lay.addWidget(self.here)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        lay.addWidget(self.bar)
        self.state = QLabel()
        lay.addWidget(self.state)

        row = QHBoxLayout()
        self.train_btn = QPushButton("Treniraj proveru organa")
        self.train_btn.clicked.connect(self.start)
        row.addWidget(self.train_btn)
        self.stop_btn = QPushButton("Prekini")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._stop.set)
        row.addWidget(self.stop_btn)
        self.request_btn = QPushButton("Zatraži obuku na Jakom računaru")
        self.request_btn.setToolTip("Jaki računar obučava pri sledećem zakazanom pokretanju (23:30)")
        self.request_btn.clicked.connect(self.ask_training)
        row.addWidget(self.request_btn)
        row.addStretch(1)
        self.back_btn = QPushButton("Vrati prethodni klasifikator")
        self.back_btn.setToolTip("Klasifikator pre poslednje obuke ili uvoza (jedan korak nazad; isto dugme vraća i "
                                 "ovaj korak)")
        self.back_btn.clicked.connect(self.go_back)
        row.addWidget(self.back_btn)
        self.import_btn = QPushButton("Uvezi klasifikator…")
        self.import_btn.setToolTip("Klasifikator donet na USB-u sa Jakog računara (organi.json)")
        self.import_btn.clicked.connect(self.import_)
        row.addWidget(self.import_btn)
        self.export_btn = QPushButton("Sačuvaj kopiju…")
        self.export_btn.setToolTip("Kopija klasifikatora za USB (proverava se pri uvozu)")
        self.export_btn.clicked.connect(self.export)
        row.addWidget(self.export_btn)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.close)
        row.addWidget(close)
        lay.addLayout(row)
        self.refresh()

    # ------------------------------------------------------------ showing
    def refresh(self, payload: dict | None = None, skipped: dict | None = None) -> None:
        payload = payload if payload is not None else OC.current(self.db)
        if payload:
            when = payload.get("created_at", "")
            try:
                when = datetime.fromisoformat(when).strftime("%d.%m.%Y. %H:%M")
            except ValueError:
                pass
            on = payload.get("enabled", [])
            how = "automatska" if payload.get("auto") else "ručna"
            changes = payload.get("changes")
            self.last.setText(f"Poslednja obuka: {when} ({how}), računar {payload.get('host') or '?'}, "
                              f"{payload.get('photos', 0)} fotografija; uključeno grupa: {len(on)} od "
                              f"{len([r for r in payload.get('results', []) if r.get('key') != OC.OTHER])}."
                              + (f" Promene u odnosu na prethodni: {OC.changes_text(changes)}." if changes else ""))
            skipped = skipped if skipped is not None else payload.get("skipped", {})
        else:
            self.last.setText("Obuka još nije rađena (nema klasifikatora pored baze).")
        self._fill(OC.results_of(payload) if payload else self._empty_rows())
        if skipped:
            bits = ", ".join(f"{why}: {n}" for why, n in sorted(skipped.items(), key=lambda kv: -kv[1]))
            self.skipped.setText(f"Fotografije koje nisu korišćene: {bits}.")
        else:
            self.skipped.setText("")
        self.export_btn.setEnabled(payload is not None)
        self.back_btn.setEnabled(OC.previous(self.db) is not None)
        self._auto_note()
        can, why = can_train_here()
        busy = self._thread is not None and self._thread.is_alive()
        self.train_btn.setEnabled(can and not busy)
        self.here.setText(why)
        theme.set_tone(self.here, "warn" if why else None)

    def _auto_note(self) -> None:
        conn = self.db.conn
        try:
            asked = OT.requested(conn)
            late = OT.overdue_warning(conn)
            last = OT.last_training(conn)
        except Exception:
            asked, late, last = None, None, None
        bits = []
        if asked:
            bits.append(f"Obuka je zatražena ({asked.partition('|')[2] or '?'}): Jaki računar je radi u 23:30.")
        if late:
            bits.append(late)
        elif last:
            bits.append(f"Poslednja obuka zakazanim zadatkom ili zahtevom: {last:%d.%m.%Y. %H:%M}.")
        self.auto_note.setText(" ".join(bits))
        theme.set_tone(self.auto_note, "warn" if late else None)
        self.request_btn.setEnabled(not asked)

    def _set_interval(self) -> None:
        try:
            OT.set_interval(self.db.conn, int(self.interval.currentData()))
        except Exception as e:
            QMessageBox.warning(self, TITLE, f"Podešavanje nije sačuvano: {e}")
        self._auto_note()

    def ask_training(self) -> None:
        try:
            OT.request(self.db.conn, getattr(self.user, "username", None))
        except Exception as e:
            QMessageBox.warning(self, TITLE, f"Zahtev nije sačuvan: {e}")
            return
        self._auto_note()

    def go_back(self) -> None:
        try:
            payload = OC.restore_previous(self.db)
        except (OSError, OC.OrganCheckError) as e:
            QMessageBox.warning(self, TITLE, str(e))
            return
        self.state.setText("Vraćen je prethodni klasifikator (važi posle sledećeg indeksiranja).")
        theme.set_tone(self.state, None)
        self.refresh(payload)

    def _set_warnings(self, on: bool) -> None:
        try:
            OC.set_warnings_enabled(self.db.conn, on)
        except Exception as e:
            QMessageBox.warning(self, TITLE, f"Podešavanje nije sačuvano: {e}")
            return
        self.state.setText("Upozorenja su uključena: pojaviće se posle sledećeg indeksiranja." if on else
                           "Upozorenja su isključena na svim računarima.")
        theme.set_tone(self.state, None)

    def _empty_rows(self) -> list:
        g = OC.load_groups()
        return [OC.GroupResult(k, g.label(k), why=OC.WHY_OTHER if k == OC.OTHER else "")
                for k in list(g.order) + [OC.OTHER]]

    def _fill(self, rows: list) -> None:
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            other = r.key == OC.OTHER
            cells = (r.label, str(r.cases), str(r.photos), OC.percent(r.accuracy),
                     "" if other else OC.percent(r.false_alarm), "" if other else OC.percent(r.catch),
                     "" if other else ("da" if r.enabled else "ne"), r.why)
            for j, text in enumerate(cells):
                it = QTableWidgetItem(text)
                if 0 < j < 7:
                    it.setTextAlignment(Qt.AlignCenter)
                if j == 6 and not other:
                    theme.set_item_tone(it, "ok" if r.enabled else "muted")
                if j == 7 and r.why and not r.enabled:
                    theme.set_item_tone(it, "muted")
                self.table.setItem(i, j, it)

    # ------------------------------------------------------------ training
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self.train_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.bar.setVisible(True)
        self.bar.setRange(0, 0)
        self.state.setText("Obuka je počela…")
        theme.set_tone(self.state, None)
        self._thread = threading.Thread(target=self._work, name="organ-check-train", daemon=True)
        self._thread.start()

    def _work(self) -> None:
        view = None
        try:
            view = _DbView(self.db)
            out = self._trainer(view, progress=self.bridge.progress.emit, stop=self._stop.is_set, user=self.user)
            self.bridge.finished.emit(out)
        except OC.OrganCheckError as e:
            self.bridge.failed.emit(str(e))
        except Exception as e:                       # the window must never be left in „u toku”
            self.bridge.failed.emit(f"Obuka nije uspela: {e}")
        finally:
            if view is not None:
                view.close()

    def _progress(self, done: int, total: int, text: str) -> None:
        if total:
            self.bar.setRange(0, total)
            self.bar.setValue(done)
        self.state.setText(text)

    def _end(self) -> None:
        self.stop_btn.setEnabled(False)
        self.bar.setVisible(False)

    def _finished(self, out) -> None:
        self._end()
        self._thread = None
        if out.payload is None:
            self.state.setText(f"Obuka je završena bez klasifikatora: {out.photos} fotografija, premalo za učenje "
                               "(potrebne su bar dve grupe).")
            self.refresh(None, out.collected.skipped)
            self._fill(out.results)
            return
        on = len(out.payload.get("enabled", []))
        self.state.setText(f"Obuka je završena za {out.seconds / 60:.1f} min: {out.photos} fotografija "
                           f"({out.embedded} novih), uključeno grupa: {on}. Promene: "
                           f"{OC.changes_text(out.changes)}. Klasifikator: {out.exported}")
        self.refresh(out.payload)

    def _failed(self, why: str) -> None:
        self._end()
        self._thread = None
        self.state.setText(why)
        theme.set_tone(self.state, "alarm")
        self.refresh()

    def closeEvent(self, e) -> None:
        self._stop.set()
        super().closeEvent(e)

    # ------------------------------------------------------------ the file
    def import_(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Uvezi klasifikator", "", "Klasifikator provere organa (*.json)")
        if not path:
            return
        try:
            payload = OC.import_classifier(self.db, Path(path))
        except (OSError, OC.OrganCheckError) as e:
            QMessageBox.warning(self, "Uvezi klasifikator", str(e))
            return
        QMessageBox.information(self, "Uvezi klasifikator", "Klasifikator je proveren i sačuvan pored baze.")
        self.refresh(payload)

    def export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Sačuvaj kopiju klasifikatora", OC.CLASSIFIER_FILE,
                                              "Klasifikator provere organa (*.json)")
        if not path:
            return
        try:
            OC.export_copy(self.db, Path(path))
        except (OSError, OC.OrganCheckError) as e:
            QMessageBox.warning(self, "Sačuvaj kopiju", str(e))
            return
        QMessageBox.information(self, "Sačuvaj kopiju", f"Sačuvano: {path}")


def show_settings(win) -> None:
    """Podešavanja → Provera organa na fotografijama… (administrator)."""
    if not ui_visible(getattr(win, "user", None), "organ_check"):
        QMessageBox.information(win, TITLE, ADMIN_ONLY)
        return
    OrganCheckDialog(win.db, win.user, win).exec()
