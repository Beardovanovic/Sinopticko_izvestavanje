"""„Predlog…” next to Makroskopski opis and Mikroskopski opis, and the administrator's settings (v0.50).

The dialog proposes a text for the field from the signed texts of the chosen style (Moj stil / Odeljenje) and
period (6, 12, 24 months), shows the most used sentences with their counts, and – where the local model is set up –
offers „Prepiši mojim stilom”. Nothing goes into the report until the user clicks „Zameni tekst” or „Dodaj na
kraj”; then it is ordinary text in the field. The logic is in sinoptik/wording.py and sinoptik/wording_model.py.
The tab „Fraze” (Biblioteka fraza, ui/phrases.py) offers the saved phrases; one goes in at the field's cursor.
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)

from .. import gross, wording
from ..auth import AuthError, ui_visible
from .. import wording_model as wm


class _Bridge(QObject):
    done = Signal(str)
    failed = Signal(str)


def _date(iso: str | None) -> str:
    if not iso:
        return ""
    y, m, d = iso[:10].split("-")
    return f"{int(d)}.{int(m)}.{y}."


class SuggestDialog(QDialog):
    """Proposal for one field of the open case."""

    def __init__(self, db, protocol, answers: dict, fld: str, user, assigned_to: str | None,
                 current: str = "", parent=None, model_cfg: dict | None = None, selected: str = ""):
        super().__init__(parent)
        self.db, self.protocol, self.answers, self.fld, self.user = db, protocol, answers, fld, user
        self.owner = wording.style_owner(user, assigned_to)
        self.current = current or ""
        self.items: list[wording.Draft] = []
        self.pos = 0
        self.source = "stats"
        self.result_text = ""
        self.mode = "replace"
        self.phrase_id: int | None = None          # mode "cursor": the phrase put in at the field's cursor
        self.model_cfg = model_cfg if model_cfg is not None else wm.config(db)
        self.setWindowTitle(f"Predlog teksta – {wording.FIELD_LABELS[fld]}")
        self.resize(820, 620)
        lay = QVBoxLayout(self)

        top = QHBoxLayout()
        top.addWidget(QLabel("Stil:"))
        self.f_style = QComboBox()
        if self.owner:
            u = db.users.get(self.owner) if getattr(db, "users", None) else None
            name = u.display if u else self.owner
            mine = user is not None and self.owner == user.username
            self.f_style.addItem("Moj stil" if mine else f"Stil patologa: {name}", self.owner)
        self.f_style.addItem("Odeljenje", None)
        top.addWidget(self.f_style)
        top.addSpacing(16)
        top.addWidget(QLabel("Period:"))
        self.f_period = QComboBox()
        for m in wording.PERIODS:
            self.f_period.addItem(f"poslednjih {wording.since_label(m)}", m)
        self.f_period.setCurrentIndex(1)
        top.addWidget(self.f_period)
        top.addStretch()
        lay.addLayout(top)

        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        # -- the proposal
        page = QWidget()
        pl = QVBoxLayout(page)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setObjectName("hint")
        pl.addWidget(self.info)
        self.text = QPlainTextEdit()
        pl.addWidget(self.text, 1)
        self.warn = QLabel()
        self.warn.setObjectName("checkWarning")
        self.warn.setWordWrap(True)
        self.warn.hide()
        pl.addWidget(self.warn)
        nav = QHBoxLayout()
        self.b_prev = QPushButton("◀ Prethodni")
        self.b_next = QPushButton("Sledeći ▶")
        self.b_prev.clicked.connect(lambda: self._step(-1))
        self.b_next.clicked.connect(lambda: self._step(1))
        nav.addWidget(self.b_prev)
        nav.addWidget(self.b_next)
        nav.addStretch()
        ok, why = wm.available(self.model_cfg)
        self.b_model = QPushButton("✨ Prepiši mojim stilom")
        self.b_model.setToolTip("Lokalni jezički model (bez interneta) prepisuje predlog stilom izabranih tekstova. "
                                "Brojke i mere upisuje program iz protokola.")
        self.b_model.setVisible(ok and ui_visible(user, "wording_model"))
        self.b_model.clicked.connect(self._rewrite)
        nav.addWidget(self.b_model)
        pl.addLayout(nav)
        self.tabs.addTab(page, "Predlog")
        # -- the most used sentences
        page2 = QWidget()
        p2 = QVBoxLayout(page2)
        h = QLabel("Rečenice iz potpisanih tekstova (brojke su izostavljene i popunjavaju se iz ovog slučaja). "
                   "Dvoklik dodaje rečenicu na kraj predloga.")
        h.setWordWrap(True)
        h.setObjectName("hint")
        p2.addWidget(h)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Formulacija", "6 m", "12 m", "24 m", "Poslednji put"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for c in range(1, 5):
            self.table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setWordWrap(True)
        self.table.cellDoubleClicked.connect(self._add_phrase)
        p2.addWidget(self.table, 1)
        self.tabs.addTab(page2, "Najčešće formulacije")
        # -- Biblioteka fraza: own and shared phrases
        self.phrases = None
        if ui_visible(user, "phrases"):
            from .phrases import PhrasesTab
            self.phrases = PhrasesTab(db, user, protocol, fld, selected, self)
            self.phrases.insertRequested.connect(self._insert_phrase)
            self.tabs.addTab(self.phrases, "Fraze")

        bb = QDialogButtonBox()
        self.b_replace = bb.addButton("Zameni tekst", QDialogButtonBox.AcceptRole)
        self.b_append = bb.addButton("Dodaj na kraj", QDialogButtonBox.AcceptRole)
        bb.addButton("Otkaži", QDialogButtonBox.RejectRole)
        self.b_replace.clicked.connect(lambda: self._accept("replace"))
        self.b_append.clicked.connect(lambda: self._accept("append"))
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.b_replace.setToolTip("Tekst u polju se zamenjuje predlogom" if self.current.strip()
                                  else "Predlog se upisuje u polje")
        self.b_append.setEnabled(bool(self.current.strip()))

        self.bridge = _Bridge()
        self.bridge.done.connect(self._model_done)
        self.bridge.failed.connect(self._model_failed)
        self.f_style.currentIndexChanged.connect(self.refresh)
        self.f_period.currentIndexChanged.connect(self.refresh)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.refresh()
        if self.phrases is not None and not self.items and self.phrases.count():
            self.tabs.setCurrentWidget(self.phrases)      # nothing signed yet to propose, but phrases exist

    # ------------------------------------------------------------ data
    @property
    def style(self) -> str | None:
        return self.f_style.currentData()

    @property
    def months(self) -> int:
        return self.f_period.currentData()

    def refresh(self, *_):
        self.items = wording.drafts(self.db.conn, self.fld, self.protocol, self.answers, signer=self.style,
                                    months=self.months)
        self.pos = 0
        self.source = "stats"
        self._show()
        rows = wording.phrases(self.db.conn, self.fld, self.protocol.id, signer=self.style, sort_months=self.months)
        self.table.setRowCount(len(rows))
        for i, p in enumerate(rows):
            cell = QTableWidgetItem(wording.fill_sentence(p.text, self.protocol, self.answers))
            cell.setData(Qt.UserRole, p.text)
            self.table.setItem(i, 0, cell)
            for c, m in enumerate(wording.PERIODS, start=1):
                n = QTableWidgetItem(str(p.counts.get(m, 0)))
                n.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, c, n)
            self.table.setItem(i, 4, QTableWidgetItem(_date(p.last)))
        self.table.resizeRowsToContents()

    def _show(self):
        who = self.f_style.currentText()
        if not self.items:
            self.text.setPlainText("")
            self.info.setText(f"Još nema potpisanih tekstova za „{self.protocol.title}” (stil: {who}, poslednjih "
                              f"{wording.since_label(self.months)}). Predlozi se pojavljuju kako se izveštaji "
                              "potpisuju; probajte „Odeljenje” ili duži period.")
            for b in (self.b_prev, self.b_next, self.b_model, self.b_replace, self.b_append):
                b.setEnabled(False)
            self.warn.hide()
            return
        d = self.items[self.pos]
        self.text.setPlainText(d.text)
        alike = "isti nalaz" if d.similarity >= 0.999 else ("sličan nalaz" if d.similarity > 0 else "isti protokol")
        blanks = f" Nepopunjeno: {d.unfilled} (označeno sa [___ …] – upišite pre potpisivanja)." if d.unfilled else ""
        self.info.setText(f"Predlog {self.pos + 1} od {len(self.items)} · stil: {who} · {alike} · upoređeno "
                          f"{d.basis} potpisanih tekstova · ovaj tekst potpisan {_date(d.signed_at)}.{blanks}")
        self.b_prev.setEnabled(self.pos > 0)
        self.b_next.setEnabled(self.pos < len(self.items) - 1)
        self.b_model.setEnabled(True)
        self.b_replace.setEnabled(True)
        self.b_append.setEnabled(bool(self.current.strip()))
        self._check(d.text)

    def _check(self, text: str):
        msgs = [m for m in (wording.side_warning(text, self.answers),) if m]
        ije = wm.ijekavian_words(text) if self.source == "model" else []
        if ije:
            msgs.append("Proverite ekavicu: " + ", ".join(ije[:6]))
        self.warn.setText("⚠ " + "  ".join(msgs) if msgs else "")
        self.warn.setVisible(bool(msgs))

    def _step(self, d: int):
        self.pos = max(0, min(len(self.items) - 1, self.pos + d))
        self.source = "stats"
        self._show()

    def _add_phrase(self, row: int, _col: int):
        cell = self.table.item(row, 0)
        if cell is None:
            return
        t = self.text.toPlainText().rstrip()
        self.text.setPlainText((t + " " if t else "") + cell.text().rstrip(".") + ".")
        for b in (self.b_replace,):
            b.setEnabled(True)
        self.b_append.setEnabled(bool(self.current.strip()))
        self.tabs.setCurrentIndex(0)

    # ------------------------------------------------------------ the model
    def _rewrite(self):
        if not self.items:
            return
        d = self.items[self.pos]
        examples = [x.masked for i, x in enumerate(self.items) if i != self.pos][:wm.MAX_EXAMPLES]
        terms = wording.glossary(self.db.conn, self.protocol, self.answers, self.fld)
        self.b_model.setEnabled(False)
        self.b_model.setText("✨ Model piše…")
        cfg = dict(self.model_cfg)

        def work():
            try:
                self.bridge.done.emit(wm.rewrite(cfg, self.fld, d.masked, examples, terms))
            except wm.ModelError as e:
                self.bridge.failed.emit(str(e))
            except Exception as e:      # noqa: BLE001 – the dialog must survive whatever the model does
                self.bridge.failed.emit(f"Greška modela: {e}")
        threading.Thread(target=work, daemon=True).start()

    def _model_done(self, masked: str):
        self.b_model.setText("✨ Prepiši mojim stilom")
        self.b_model.setEnabled(True)
        text, missing = wording.fill(masked, self.protocol, self.answers)
        self.text.setPlainText(text)
        self.source = "model"
        self.info.setText(self.info.text().split(" · ")[0] + " · prepisao lokalni model – pročitajte pažljivo."
                          + (f" Nepopunjeno: {missing}." if missing else ""))
        self._check(text)

    def _model_failed(self, why: str):
        self.b_model.setText("✨ Prepiši mojim stilom")
        self.b_model.setEnabled(True)
        QMessageBox.information(self, "Prepiši mojim stilom", why)

    def _tab_changed(self, _i: int):
        """„Zameni tekst” / „Dodaj na kraj” belong to the proposal; a phrase goes in at the cursor."""
        on_phrases = self.phrases is not None and self.tabs.currentWidget() is self.phrases
        self.b_replace.setVisible(not on_phrases)
        self.b_append.setVisible(not on_phrases)

    def _insert_phrase(self, pid: int, text: str):
        self.mode = "cursor"
        self.phrase_id = pid
        self.result_text = text
        self.accept()

    # ------------------------------------------------------------ result
    def _accept(self, mode: str):
        t = self.text.toPlainText().strip()
        if not t:
            return
        self.mode = mode
        self.result_text = t
        self.accept()


# ---------------------------------------------------------------- the main window's side
def open_for(win, item_id: str) -> None:
    """„Predlog…” clicked next to a field of the open case (MainWindow)."""
    base, pos = gross.split_box_key(item_id)          # a range: "gross_description#3" = the 3rd number's box
    fld = wording.ITEM_FIELD.get(base)
    w = win.form.widget_for(item_id) if win.form is not None else None
    if fld is None or w is None or getattr(w, "edit", None) is None:
        return
    current = w.edit.toPlainText()
    sel = w.edit.textCursor().selectedText().replace("\u2029", "\n")
    dlg = SuggestDialog(win.db, win.protocol, gross.box_view(win.answers, pos), fld, win.user,
                        win.f_assign.currentData(), current, win, selected=sel)
    if dlg.exec() != QDialog.Accepted or not dlg.result_text:
        return
    if dlg.mode == "cursor":                          # Biblioteka fraza: at the cursor, nothing overwritten
        from .. import phrases
        from .phrases import insert_into
        insert_into(w.edit, dlg.result_text)
        if dlg.phrase_id is not None:
            phrases.note_use(win.db.conn, dlg.phrase_id)
        win.statusBar().showMessage("Fraza je umetnuta na mesto kursora.", 5000)
        return
    text = dlg.result_text if dlg.mode == "replace" or not current.strip() else \
        current.rstrip() + ("\n" if "\n" in current else " ") + dlg.result_text
    w.edit.setPlainText(text)
    entry = (wording.box_field(fld, pos), win.protocol.id, win.user.username if win.user else None, dlg.style, dlg.months, dlg.source,
             dlg.result_text)
    if win.case_id is not None:
        wording.log_draft(win.db.conn, win.case_id, *entry)
    else:
        win.__dict__.setdefault("_wording_pending", []).append(entry)
    win.statusBar().showMessage("Predlog je upisan – pročitajte ga i ispravite pre potpisivanja.", 6000)


def after_save(win, status: str) -> None:
    """After a successful save: drafts inserted into a new case are logged under its id; a signed case is learned
    again so that they get its signed text."""
    pending = win.__dict__.pop("_wording_pending", None)
    if not pending or win.case_id is None:
        return
    for entry in pending:
        wording.log_draft(win.db.conn, win.case_id, *entry)
    if status == "final":
        with win.db.conn:
            wording.learn_case(win.db.conn, win.db.protocols, win.case_id)


def signing_blocked(win) -> bool:
    """A „[___ …]” mark of a proposal is still in the text: say where and do not sign."""
    fields = wording.unfilled_fields(win.protocol, win.answers)
    if not fields:
        return False
    QMessageBox.warning(win, "Nepopunjen predlog",
                        f"U polju „{', '.join(fields)}” je ostala oznaka [___ …] iz predloga teksta.\n"
                        "Upišite podatak ili obrišite oznaku, pa potpišite.")
    return True


# ---------------------------------------------------------------- settings (administrator)
class SettingsDialog(QDialog):
    def __init__(self, db, parent=None, user=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Predlog teksta – podešavanja")
        self.resize(620, 420)
        lay = QVBoxLayout(self)
        s = wording.stats(db.conn)
        self.stats = QLabel()
        self.stats.setWordWrap(True)
        lay.addWidget(self.stats)
        self._show_stats(s)
        row = QHBoxLayout()
        b = QPushButton("Obnovi učenje iz potpisanih izveštaja")
        b.clicked.connect(self._rebuild)
        row.addWidget(b)
        b2 = QPushButton("Uvezi MKB-10 listu (srpski)…")
        b2.setToolTip("CSV sa šiframa i nazivima (npr. sa data.gov.rs, preuzet na računaru sa internetom). "
                      "Nazivi ulaze u rečnik stručnih termina modela.")
        b2.clicked.connect(self._import_terms)
        row.addWidget(b2)
        row.addStretch()
        lay.addLayout(row)

        lay.addWidget(QLabel("<b>Lokalni jezički model („Prepiši mojim stilom”)</b> – bez interneta"))
        cfg = wm.config(db)
        self.group = QButtonGroup(self)
        self.radios = {}
        for key, label in wm.MODES.items():
            rb = QRadioButton(label)
            self.group.addButton(rb)
            self.radios[key] = rb
            lay.addWidget(rb)
        self.radios.get(cfg["mode"], self.radios["off"]).setChecked(True)
        urow = QHBoxLayout()
        urow.addWidget(QLabel("Adresa računara u bolnici:"))
        self.f_url = QLineEdit(cfg.get("url", ""))
        self.f_url.setPlaceholderText("http://192.168.1.50:8080")
        urow.addWidget(self.f_url, 1)
        lay.addLayout(urow)
        hint = QLabel(f"Na ovom računaru: program {wm.SERVER_EXE} i jedan model .gguf u folderu {wm.model_root()}. "
                      "Na računaru u bolnici: llama-server pokrenut sa --host 0.0.0.0 (vidi docs/PREDLOG_TEKSTA.md). "
                      "Prihvata se samo adresa u bolničkoj mreži.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        lay.addWidget(hint)
        t = QPushButton("Proveri vezu sa modelom")
        t.clicked.connect(self._test)
        lay.addWidget(t, 0, Qt.AlignLeft)
        lay.addStretch()
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _show_stats(self, s):
        self.stats.setText(
            f"Naučeno iz potpisanih izveštaja: {s['texts']} tekstova, {s['pathologists']} patologa"
            + (f", od {_date(s['first'])} do {_date(s['last'])}" if s["first"] else "")
            + f". Zabeleženo prihvaćenih predloga: {s['drafts']}.")

    def _cfg(self) -> dict:
        mode = next(k for k, rb in self.radios.items() if rb.isChecked())
        return {"mode": mode, "url": self.f_url.text().strip()}

    def _rebuild(self):
        try:
            n = wording.rebuild(self.db.conn, self.db.protocols, user=self.user)
        except AuthError as e:
            QMessageBox.warning(self, "Predlog teksta", str(e))
            return
        self._show_stats(wording.stats(self.db.conn))
        QMessageBox.information(self, "Predlog teksta", f"Ponovo naučeno: {n} tekstova.")

    def _import_terms(self):
        path, _ = QFileDialog.getOpenFileName(self, "MKB-10 lista", "", "CSV / tekst (*.csv *.txt);;Sve (*)")
        if not path:
            return
        try:
            n = wording.import_terms(self.db.conn, path, user=self.user)
        except (OSError, ValueError, AuthError) as e:
            QMessageBox.warning(self, "MKB-10", f"Datoteka nije učitana: {e}")
            return
        QMessageBox.information(self, "MKB-10", f"Učitano naziva: {n}.")

    def _test(self):
        cfg = self._cfg()
        ok, why = wm.available(cfg)
        if not ok:
            QMessageBox.information(self, "Model", why)
            return
        try:
            QMessageBox.information(self, "Model", wm.check_connection(cfg))
        except wm.ModelError as e:
            QMessageBox.warning(self, "Model", str(e))

    def _save(self):
        try:
            wm.save_config(self.db, self._cfg(), user=self.user)
        except (ValueError, AuthError) as e:
            QMessageBox.warning(self, "Predlog teksta", str(e))
            return
        self.accept()


def show_settings(win) -> None:
    """Podešavanja → Predlog teksta… (administrator)."""
    if not ui_visible(win.user, "wording_settings"):
        QMessageBox.information(win, "Predlog teksta", wording.ADMIN_ONLY)
        return
    SettingsDialog(win.db, win, user=win.user).exec()
