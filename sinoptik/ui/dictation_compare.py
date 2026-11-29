"""Podešavanja → Poređenje modela za diktiranje (v0.29).

1. „Novi uzorak”: upišete (ili nalepite) tačan tekst makroskopskog opisa, snimite ga, sačuvate. 5–10 uzoraka
   od 30–60 s je dovoljno; najbolje stvarni opisi, sa brojevima i merama.
2. „Uporedi”: svaki preuzeti model, jedan po jedan, prepiše sve uzorke; tabela pokazuje greške, ponderisane
   greške (brojevi, mere i stručne reči ×3), pogrešne brojeve i brzinu. Ispod je prepis sa označenim greškama.
3. „Koristi izabrani model”: upisuje se u sinoptik.ini; važi posle ponovnog pokretanja programa.
4. „Paketni test iz foldera…” (v0.38.3): Description1.txt… i Audio1… (wav, mp3, m4a), po jedan podfolder za
   svakog čitača (Reader1…); rezultat je Excel u tom folderu (sinoptik/dictation_batch.py).
"""
from __future__ import annotations

import threading
from html import escape

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
                               QHeaderView, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
                               QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout)

from .. import dictation
from .. import dictation_batch as db
from .. import dictation_compare as dc
from . import theme


class _Bridge(QObject):
    progress = Signal(str)
    done = Signal(object)


class SampleDialog(QDialog):
    """Novi uzorak: tačan tekst + snimak."""

    def __init__(self, parent=None, recorder_factory=None):
        super().__init__(parent)
        self.setWindowTitle("Novi uzorak za poređenje")
        self.resize(640, 420)
        self.audio = None
        self._recorder = (recorder_factory or dictation.Recorder)()
        self._recording = False
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("1. Upišite ili nalepite <b>tačan tekst</b> opisa (npr. iz potpisanog izveštaja):"))
        self.text = QPlainTextEdit()
        lay.addWidget(self.text, 1)
        lay.addWidget(QLabel("2. Snimite: kliknite „Snimaj”, pročitajte tekst normalnim tempom, kliknite „Zaustavi”."))
        row = QHBoxLayout()
        self.rec = QPushButton("🎤 Snimaj")
        self.rec.clicked.connect(self.toggle)
        self.info = QLabel("")
        row.addWidget(self.rec)
        row.addWidget(self.info, 1)
        lay.addLayout(row)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self._update()

    def toggle(self):
        if not self._recording:
            try:
                self._recorder.start()
            except Exception as e:                           # noqa: BLE001
                QMessageBox.warning(self, "Snimanje", f"Mikrofon nije dostupan: {e}")
                return
            self._recording = True
            self.info.setText("Snima se…")
        else:
            self.audio = self._recorder.stop()
            self._recording = False
            self.info.setText(f"Snimljeno {len(self.audio) / dictation.SAMPLE_RATE:.0f} s. "
                              "Možete snimiti ponovo (prethodni snimak se zamenjuje).")
        self._update()

    def _update(self):
        self.rec.setText("■ Zaustavi" if self._recording else "🎤 Snimaj")
        self.buttons.button(QDialogButtonBox.Save).setEnabled(not self._recording)

    def save(self):
        if not self.text.toPlainText().strip():
            QMessageBox.information(self, "Uzorak", "Upišite tačan tekst opisa.")
            return
        if self.audio is None or len(self.audio) < dictation.SAMPLE_RATE:
            QMessageBox.information(self, "Uzorak", "Snimak nedostaje ili je kraći od 1 s.")
            return
        self.accept()

    def reject(self):
        if self._recording:
            self._recorder.stop()
            self._recording = False
        super().reject()


class CompareDialog(QDialog):
    def __init__(self, parent=None, folder=None, root=None, loader=None, recorder_factory=None):
        super().__init__(parent)
        self.setWindowTitle("Poređenje modela za diktiranje")
        self.resize(980, 680)
        self.folder = folder or dc.samples_dir()
        self.root = root
        self.loader = loader or (lambda name: dc.whisper_engine(name, self.root))
        self.recorder_factory = recorder_factory
        self.results: list[dc.EngineResult] = []
        self._cancel = threading.Event()
        self._thread = None
        self.bridge = _Bridge()
        self.bridge.progress.connect(self._on_progress)
        self.bridge.done.connect(self._on_done)

        lay = QVBoxLayout(self)
        intro = QLabel("Snimite nekoliko pravih makroskopskih opisa sa tačnim tekstom; svaki preuzeti model ih "
                       "prepiše (jedan po jedan) i vidi se koji najmanje greši. Ponderisano: brojevi, mere, kasete, "
                       f"negacije i strana vrede {dc.CRITICAL_WEIGHT}×, stručne reči {dc.IMPORTANT_WEIGHT}×, "
                       f"male reči (i, u, na…) {dc.num(dc.FUNCTION_WEIGHT)}×. Uzorci: {self.folder}")
        intro.setWordWrap(True)
        lay.addWidget(intro)

        top = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel("<b>Uzorci</b>"))
        self.samples = QListWidget()
        left.addWidget(self.samples, 1)
        srow = QHBoxLayout()
        b_add = QPushButton("Novi uzorak…")
        b_add.clicked.connect(self.add_sample)
        self.b_del = QPushButton("Ukloni")
        self.b_del.clicked.connect(self.remove_sample)
        srow.addWidget(b_add)
        srow.addWidget(self.b_del)
        left.addLayout(srow)
        top.addLayout(left, 1)

        mid = QVBoxLayout()
        mid.addWidget(QLabel("<b>Modeli</b> (štiklirani se porede)"))
        self.engines = QListWidget()
        mid.addWidget(self.engines, 1)
        self.missing = QLabel()
        self.missing.setWordWrap(True)
        mid.addWidget(self.missing)
        top.addLayout(mid, 1)
        lay.addLayout(top, 2)

        run = QHBoxLayout()
        self.b_run = QPushButton("Uporedi")
        self.b_run.clicked.connect(self.run)
        self.b_stop = QPushButton("Prekini")
        self.b_stop.clicked.connect(self._cancel.set)
        self.b_stop.setEnabled(False)
        self.b_batch = QPushButton("Paketni test iz foldera…")
        self.b_batch.setToolTip("Folder sa Description1.txt… i Audio1… (wav, mp3, m4a); po jedan podfolder za "
                                "svakog čitača (Reader1, Reader2…). Rezultat: Excel u tom folderu. "
                                "Prekinut test se nastavlja gde je stao.")
        self.b_batch.clicked.connect(lambda: self.run_batch())
        self.status = QLabel("")
        self.status.setWordWrap(True)
        run.addWidget(self.b_run)
        run.addWidget(self.b_batch)
        run.addWidget(self.b_stop)
        run.addWidget(self.status, 1)
        lay.addLayout(run)

        split = QSplitter(Qt.Vertical)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(["Model", "Greške (reči)", "Po slovu", "Ponderisane", "Kritične",
                                              "Pogrešni brojevi/mere", "Vreme (× trajanja)", "Uređaj"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._show_detail)
        split.addWidget(self.table)
        self.detail = QTextBrowser()
        split.addWidget(self.detail)
        lay.addWidget(split, 3)

        bottom = QHBoxLayout()
        self.chosen = QLabel()
        bottom.addWidget(self.chosen, 1)
        self.b_use = QPushButton("Koristi izabrani model")
        self.b_use.clicked.connect(self.use_selected)
        self.b_use.setEnabled(False)
        bottom.addWidget(self.b_use)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.reject)
        bottom.addWidget(close)
        lay.addLayout(bottom)
        self.refresh()

    # ------------------------------------------------------------ lists
    def refresh(self):
        self.samples.clear()
        for s in dc.list_samples(self.folder):
            ref = s.reference.replace("\n", " ")
            it = QListWidgetItem(f"{s.name}  ({s.seconds:.0f} s)  {ref[:60]}{'…' if len(ref) > 60 else ''}")
            it.setData(Qt.UserRole, s.name)
            it.setToolTip(s.reference)
            self.samples.addItem(it)
        self.b_del.setEnabled(self.samples.count() > 0)
        have = dictation.installed(self.root)
        self.engines.clear()
        current = dictation.selected_model()
        for name in have:
            desc = dictation.CANDIDATES.get(name, ("", "drugi Whisper model iz foldera modeli"))[1]
            it = QListWidgetItem(f"{name} – {desc}" + ("   [trenutno]" if name == current else ""))
            it.setData(Qt.UserRole, name)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked)
            self.engines.addItem(it)
        absent = [n for n in dictation.CANDIDATES if n not in have]
        self.missing.setText(
            ("Nisu preuzeti: " + ", ".join(absent) + ". Preuzimanje (~3 GB svaki, potreban internet): "
             "python\\python.exe preuzmi_model.py --kandidati") if absent else "")
        self.chosen.setText(f"Trenutni model za konačni prepis: {current}")
        self.b_run.setEnabled(bool(have) and self.samples.count() > 0 and self._thread is None)
        self.b_batch.setEnabled(bool(have) and self._thread is None)

    def add_sample(self):
        d = SampleDialog(self, self.recorder_factory)
        if d.exec() == QDialog.Accepted:
            dc.add_sample(d.audio, d.text.toPlainText(), self.folder)
            self.refresh()

    def remove_sample(self):
        it = self.samples.currentItem()
        if not it:
            return
        name = it.data(Qt.UserRole)
        if QMessageBox.question(self, "Ukloni uzorak", f"Ukloniti uzorak {name} (snimak i tekst)?") \
                != QMessageBox.Yes:
            return
        for ext in (".wav", ".txt"):
            (self.folder / f"{name}{ext}").unlink(missing_ok=True)
        self.refresh()

    # ------------------------------------------------------------ comparison
    def checked_engines(self) -> list[str]:
        return [self.engines.item(i).data(Qt.UserRole) for i in range(self.engines.count())
                if self.engines.item(i).checkState() == Qt.Checked]

    def run(self, wait: bool = False):
        names, samples = self.checked_engines(), dc.list_samples(self.folder)
        samples = [s for s in samples if s.reference]
        if not names or not samples:
            self.status.setText("Potreban je bar jedan model i jedan uzorak sa tekstom.")
            return
        self._cancel.clear()
        self.b_run.setEnabled(False)
        self.b_stop.setEnabled(True)
        self.table.setRowCount(0)
        self.detail.clear()

        def work():
            try:
                res = dc.compare(names, samples, loader=self.loader, progress=self.bridge.progress.emit,
                                 cancelled=self._cancel.is_set)
            except Exception as e:                           # noqa: BLE001
                res = e
            self.bridge.done.emit(res)

        self._thread = threading.Thread(target=work, name="dictation-compare", daemon=True)
        self._thread.start()
        if wait:
            self._thread.join()

    def run_batch(self, folder=None, wait: bool = False):
        """Paketni test: svi snimci iz foldera, svi štiklirani modeli, rezultat u Excel."""
        names = self.checked_engines()
        if not names:
            self.status.setText("Štiklirajte bar jedan model.")
            return
        if folder is None:
            folder = QFileDialog.getExistingDirectory(self, "Folder paketnog testa (Description1.txt, Audio1…)")
            if not folder:
                return
        from pathlib import Path
        folder = Path(folder)
        sc = db.scan(folder)
        if not sc.clips:
            QMessageBox.information(self, "Paketni test", "U folderu nema parova DescriptionN.txt + AudioN.\n"
                                    + "\n".join(sc.warnings[:10]))
            return
        self._cancel.clear()
        self.b_run.setEnabled(False)
        self.b_batch.setEnabled(False)
        self.b_stop.setEnabled(True)
        self.table.setRowCount(0)
        self.detail.clear()
        self.status.setText(f"{len(sc.clips)} snimaka, {len(sc.readers)} čitača, {len(names)} modela…")

        def work():
            try:
                scan, res = db.run(folder, names, loader=self.loader, progress=self.bridge.progress.emit,
                                   cancelled=self._cancel.is_set)
                out = db.save_excel(scan, res, db.default_output(folder))
                res = (res, out, scan.warnings)
            except Exception as e:                           # noqa: BLE001
                res = e
            self.bridge.done.emit(res)

        self._thread = threading.Thread(target=work, name="dictation-batch", daemon=True)
        self._thread.start()
        if wait:
            self._thread.join()

    def _on_progress(self, msg: str):
        self.status.setText(msg)

    def _on_done(self, res):
        self._thread = None
        self.b_stop.setEnabled(False)
        if isinstance(res, Exception):
            self.status.setText(f"Greška: {res}")
            self.refresh()
            return
        if isinstance(res, tuple):                          # paketni test: (rezultati, excel, upozorenja)
            res, out, warnings = res
            self.status.setText(f"Gotovo. Rezultati: {out}" + (f" ({len(warnings)} upozorenja, list "
                                                               "Upozorenja)" if warnings else ""))
        else:
            try:
                saved = dc.save_report(res, self.folder)
                self.status.setText(f"Gotovo. Izveštaj: {saved}")
            except OSError as e:
                self.status.setText(f"Gotovo (izveštaj nije sačuvan: {e}).")
        self.results = res
        win = dc.best(res)
        self.table.setRowCount(len(res))
        for row, r in enumerate(res):
            t = r.total
            cells = [r.name + ("  ★ najbolji" if r is win else ""),
                     dc.pct(t.wer) if r.samples else "–", dc.pct(t.cer) if r.samples else "–",
                     dc.pct(t.weighted) if r.samples else "–", str(t.critical) if r.samples else "–",
                     f"{t.number_errors} / {t.numbers}" if r.samples else "–",
                     dc.num(r.speed) if r.samples else "–", r.device or ("greška" if r.error else "")]
            for col, val in enumerate(cells):
                it = QTableWidgetItem(val)
                if r.error:
                    it.setToolTip(r.error)
                self.table.setItem(row, col, it)
        if win:
            self.table.selectRow(res.index(win))
        self.refresh()

    def selected_result(self) -> dc.EngineResult | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return self.results[rows[0].row()] if rows and rows[0].row() < len(self.results) else None

    def _show_detail(self):
        r = self.selected_result()
        self.b_use.setEnabled(bool(r and r.samples and not r.error))
        if not r:
            self.detail.clear()
            return
        t = theme.tokens()                                   # v0.55: the colours of the look shown
        wrong = f"background:{t['diff_wrong_bg']};color:{t['diff_wrong_text']}"
        html = [f"<h3>{escape(r.name)}</h3>"]
        if r.error:
            html.append(f"<p style='color:{t['alarm']}'>{escape(r.error)}</p>")
        html.append(f"<p><span style='{wrong}'><b>pogrešno</b></span> "
                    f"<span style='color:{t['diff_right_text']}'>(tačno)</span> · "
                    f"<span style='color:{t['diff_missing_text']};text-decoration:line-through'>izostavljeno</span> · "
                    f"<span style='background:{t['diff_extra_bg']};color:{t['diff_extra_text']}'>višak</span></p>")
        for sr in r.samples:
            crit = dc.critical_errors(sr.ops)
            html.append(f"<p><b>{escape(sr.sample.name)}</b> – greške {dc.pct(sr.score.wer)}, "
                        f"po slovu {dc.pct(sr.score.cer)}, ponderisane {dc.pct(sr.score.weighted)}, "
                        f"{dc.num(sr.seconds)} s<br>"
                        + (f"<span style='color:{t['alarm']}'><b>Kritične:</b> {escape('; '.join(crit))}</span><br>"
                           if crit else "") +
                        f"<i>Prepis:</i> {escape(sr.text)}<br><i>Greške:</i> {dc.diff_html(sr.ops, t)}</p>")
        self.detail.setHtml("".join(html))

    def use_selected(self):
        r = self.selected_result()
        if not r:
            return
        try:
            path = dictation.select_model(r.name)
        except Exception as e:                               # noqa: BLE001
            QMessageBox.warning(self, "Model", f"Izbor nije sačuvan: {e}")
            return
        QMessageBox.information(self, "Model za diktiranje",
                                f"Izabran je {r.name} (upisano u {path}).\nVaži posle ponovnog pokretanja programa.")
        self.refresh()

    def reject(self):
        self._cancel.set()
        super().reject()
