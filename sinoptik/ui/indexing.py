"""'Fotografije/Sken' window: how much of the photo folder and the slide scanner folder Sinoptik has indexed,
when it last went through all folders, and buttons to index again now (v0.31)."""
from __future__ import annotations

import os
import time
from datetime import datetime

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget)

from .. import photos as P
from .. import slides as S
from . import theme
from . import dbguard

PHOTOS, SLIDES, SUGGEST = 0, 1, 2                # SUGGEST: the „Predlozi” tab (v0.63), only with a database


AWAY_NOTE = "Indeks: baza trenutno nije dostupna; prikazuje se indeks ovog računara"
FAILED_LINK = "neuspeli"                  # C53: the link of the failed slides in the slide tab


def _program_log(line: str) -> None:
    """A line in this PC's program log (C58: why the fragment counter cannot count)."""
    from .. import opening
    opening.log(line)


def _when(ts) -> str:
    if not ts:
        return "još nije"
    t = datetime.fromtimestamp(ts) if isinstance(ts, (int, float)) else ts
    return t.strftime("%d.%m.%Y. u %H:%M")


def _pct(part: int, whole: int) -> str:
    return f"{100.0 * part / whole:.1f} %" if whole else "–"


class _Signals(QObject):
    photos = Signal(object)          # stats dict or error text
    photo_progress = Signal(int)     # folders gone through so far
    slides = Signal(object)


class _PhotoJob(QRunnable):
    def __init__(self, root: str, rebuild: bool, sig: _Signals, source=None):
        super().__init__()
        self.root, self.rebuild, self.sig, self.source = root, rebuild, sig, source

    def run(self):
        try:
            idx = P.FolderIndex.for_folder(self.source) if self.source is not None else P.FolderIndex.for_root(self.root)
            if self.rebuild or (not idx.built and not idx.passive):   # v0.53: a copied index is never walked
                idx.build(progress=self.sig.photo_progress.emit)
            self.sig.photos.emit(idx.stats())
        except Exception as e:                       # a share that went away: say so, never crash
            self.sig.photos.emit(str(e))


class _SlideCountJob(QRunnable):
    """Walks the scanner folder (names and times only) to count every slide and what is still to be read;
    `known` is SlideIndex.known() taken in the main thread."""

    def __init__(self, root: str, sig: _Signals, known: dict | None = None):
        super().__init__()
        self.root, self.sig, self.known = root, sig, known or {}

    def run(self):
        import time
        t = time.time()
        try:
            listing, complete = S.list_slides(self.root)
            todo, _, missing = S.plan(self.known, listing, self.root)
            self.sig.slides.emit({"keys": {S.slide_key(self.root, p) for p, _ in listing},
                                  "seconds": time.time() - t, "todo": len(todo),
                                  "complete": complete, "missing": len(missing)})
        except Exception as e:
            self.sig.slides.emit(str(e))


class IndexingDialog(QDialog):
    """Two tabs: Fotografije and Sken. `index_slides()` is the main window's call that reads new labels."""

    def __init__(self, photo_root: str | None, slide_root: str | None, index: S.SlideIndex | None,
                 index_slides, db=None, tab: int = PHOTOS, parent=None, can_reread: bool = True,
                 sharing: "IndexSharing | None" = None, can_admin: bool = False, user=None):
        super().__init__(parent)
        self.user = user
        self.sharing, self.can_admin = sharing, can_admin   # v0.53: indexing once, for every computer
        self.setWindowTitle("Fotografije/Sken – indeksiranje")
        self.resize(720, 520)
        self.photo_root, self.slide_root, self.index, self.index_slides, self.db = (
            photo_root, slide_root, index, index_slides, db)
        # v0.66: the source folders of each kind (sources.py); the tabs show one folder at a time
        from .. import sources
        self.index_all = index
        self.folders = {k: sources.current(k) for k in sources.KINDS}
        self.chosen = {k: (v[0] if v else None) for k, v in self.folders.items()}
        self._use_folder("photos")
        self._use_folder("slides")
        self.can_reread = can_reread                 # re-reading every label: administrator only
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._sig = _Signals()                       # no parent: a late job result must not hit a deleted object
        self._sig.photos.connect(self._photos_done)
        self._sig.photo_progress.connect(self._photos_progress)
        self._sig.slides.connect(self._slides_done)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._photo_tab(), "Fotografije")
        self.tabs.addTab(self._slide_tab(), "Sken")
        self.suggestions = None                      # v0.63: made when the tab is first shown
        if db is not None:
            self.tabs.addTab(QWidget(), "Predlozi")
            self.tabs.setTabToolTip(SUGGEST, "Fotografije makroskopije kojima je slučaj samo predložen (vreme, aktivan "
                                             "slučaj, niz) ili čiji se izvori ne slažu: potvrđuje ih osoba")
        self.tabs.currentChanged.connect(self._tab_shown)
        self.tabs.setCurrentIndex(tab if tab < self.tabs.count() else PHOTOS)
        self._tab_shown(self.tabs.currentIndex())
        lay = QVBoxLayout(self)
        lay.addWidget(self.tabs, 1)
        from .. import localindex
        row = QHBoxLayout()
        self.index_where = QLabel(f"Indeks na ovom računaru: {localindex.index_dir()}")
        self.index_where.setWordWrap(True)
        self.index_where.setToolTip("Najpotpuniji indeks može da se kopira na drugi računar i tamo uveze")
        open_btn = QPushButton("Otvori folder indeksa")
        open_btn.clicked.connect(localindex.open_folder)
        self.import_btn = QPushButton("Uvezi kopiju indeksa…")
        self.import_btn.setToolTip("fotografije.db ili preparati.db sa drugog računara: dodaje ono što ovde "
                                   "nedostaje, pa proverava sve prema folderu")
        self.import_btn.clicked.connect(self._import_copy)
        row.addWidget(self.index_where, 1)
        row.addWidget(open_btn)
        row.addWidget(self.import_btn)
        lay.addLayout(row)
        lay.addLayout(self._headless_row())
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Close).setText("Zatvori")
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.refresh_photos(rebuild=False)
        self.refresh_slides()

    # ------------------------------------------------------------ one source folder at a time (v0.66)
    def _use_folder(self, key: str) -> None:
        f = self.chosen.get(key)
        if f is None:
            return
        if key == "photos":
            self.photo_root = f.where
        else:
            self.slide_root = f.where
            part = self.index_all.index_of(f.id) if hasattr(self.index_all, "index_of") else None
            self.index = part if part is not None else self.index_all

    def _slot(self, key: str) -> str:
        f = self.chosen.get(key)
        return key if f is None else f"{key}-{f.id}"

    def _folder_row(self, key: str):
        """A choice of folder above the tab when there are several (one folder: its name only)."""
        items = self.folders.get(key) or []
        if not items:
            return None
        row = QHBoxLayout()
        row.addWidget(QLabel("Folder:"))
        combo = QComboBox()
        for f in items:
            combo.addItem(f"{f.name} – {f.path}", f.id)
        combo.setEnabled(len(items) > 1)
        combo.activated.connect(lambda i, k=key, c=combo: self._choose_folder(k, c.itemData(i)))
        row.addWidget(combo, 1)
        self.__dict__.setdefault("_combos", {})[key] = combo
        return row

    def _choose_folder(self, key: str, fid) -> None:
        for f in self.folders.get(key) or []:
            if f.id == fid:
                self.chosen[key] = f
        self._use_folder(key)
        self._refresh_share(key)
        if key == "photos":
            self.refresh_photos(rebuild=False)
        else:
            self.refresh_slides()

    def done(self, r):
        for s in (self._sig.photos, self._sig.slides):
            try:
                s.disconnect()
            except (RuntimeError, TypeError):
                pass
        super().done(r)

    def _import_copy(self, path: str | None = None):
        """Merges a copied index file (what this computer has wins), then runs the normal pass."""
        from PySide6.QtWidgets import QFileDialog
        from .. import localindex
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Kopija indeksa", "", "Indeks BRPIS-a (*.db)")
        if not path:
            return None
        import sqlite3
        from .. import storage
        try:                                         # C1: a copy on \\SERVER\Folder or with # in its name opens too
            con = sqlite3.connect(storage.sqlite_uri(path), uri=True)
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            con.close()
        except storage.Errors:
            tables = set()
        from .. import sources
        pf, sf = self.chosen.get("photos"), self.chosen.get("slides")
        try:
            if "photo_file" in tables:
                n = localindex.import_copy(path, localindex.file_name(sources.PHOTOS, pf.id if pf else None),
                                           ("photo_file",))
                self.refresh_photos(rebuild=True)
                what = "fotografija"
            elif "slide_index" in tables:
                n = localindex.import_copy(path, localindex.file_name(sources.SLIDES, sf.id if sf else None),
                                           ("slide_index",))
                if self.index_slides:
                    self.index_slides()
                self.refresh_slides()
                what = "preparata"
            else:
                raise ValueError("U fajlu nema indeksa fotografija ni preparata.")
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
            return None
        QMessageBox.information(self, self.windowTitle(),
                                f"Uvezeno {n} {what} kojih ovde nije bilo. Sada se sve proverava prema folderu "
                                "(veličina i vreme svakog fajla), u pozadini.")
        return n

    # ------------------------------------------------------------ Predlozi (v0.63)
    def _tab_shown(self, i: int) -> None:
        if i != SUGGEST or self.db is None:
            return
        if self.suggestions is None:
            from .photo_suggestions import SuggestionsWidget
            self.suggestions = SuggestionsWidget(self.photo_root, self.db, self.user, self)
            self.tabs.blockSignals(True)
            self.tabs.removeTab(SUGGEST)
            self.tabs.insertTab(SUGGEST, self.suggestions, "Predlozi")
            self.tabs.setCurrentIndex(SUGGEST)
            self.tabs.blockSignals(False)
        else:
            self.suggestions.reload()
        n = len(self.suggestions.rows)
        self.tabs.setTabText(SUGGEST, f"Predlozi ({n})" if n else "Predlozi")

    # ------------------------------------------------------------ photos
    def _photo_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        row = self._folder_row("photos")
        if row is not None:
            lay.addLayout(row)
        self.p_info = QLabel()
        self.p_info.setWordWrap(True)
        lay.addWidget(self.p_info)
        lay.addWidget(self._share_box("photos"))
        self.p_bad = QPlainTextEdit(readOnly=True)
        self.p_bad.setPlaceholderText("Folderi sa fotografijama koje ne pripadaju nijednom slučaju.")
        lay.addWidget(self.p_bad, 1)
        row = QHBoxLayout()
        self.p_btn = QPushButton("Indeksiraj ponovo sada")
        self.p_btn.setToolTip("Prolazi kroz sve foldere fotografija; obrađuje samo nove i izmenjene slike")
        self.p_btn.clicked.connect(lambda: self.refresh_photos(rebuild=True))
        row.addStretch(1)
        row.addWidget(self.p_btn)
        lay.addLayout(row)
        return w

    def refresh_photos(self, rebuild: bool):
        if not self.photo_root:
            self.p_info.setText("Folder fotografija nije podešen (Podešavanja → Folderi fotografija…, "
                                "Administrator).")
            self.p_btn.setEnabled(False)
            return
        self.p_btn.setEnabled(False)
        if rebuild and self._mode("photos") == "follow" and self.sharing.ask_pass("photos", self._slot("photos")):
            rebuild = False                          # v0.53: the indexing computer does it and publishes
            self._share_msg("photos", "Zatraženo je novo indeksiranje od računara koji indeksira.")
        self._rebuilt = rebuild
        self.p_info.setText(f"Folder: <b>{self.photo_root}</b><br>"
                            + ("Prolazim kroz foldere…" if rebuild or self._mode("photos") == "own" else "Čitam indeks…"))
        self._pool.start(_PhotoJob(self.photo_root, rebuild, self._sig, self.chosen.get("photos")))

    def _photos_progress(self, n: int):
        if not self.p_btn.isEnabled():
            self.p_info.setText(f"Folder: <b>{self.photo_root}</b><br>Prolazim kroz sve podfoldere… ({n} foldera)")

    def _photos_done(self, st):
        self.p_btn.setEnabled(True)
        if getattr(self, "_rebuilt", False) and self._mode("photos") == "publish":
            self.sharing._publish(self._slot("photos"), {})   # what was just found goes to the other computers too
        self._refresh_share("photos")
        if isinstance(st, str):
            self.p_info.setText(f"Folder: <b>{self.photo_root}</b><br>Greška: {st}")
            return
        gone = f", nema ih više u folderu: {st['missing']}" if st.get("missing") else ""
        year = P.year_folder(self.photo_root)
        warn = (f"<span style='color:{theme.hex('alarm')}'>Ovo je folder jedne godine: indeksira se samo ta godina. Za sve "
                f"godine izaberite folder iznad: <b>{year}</b>.</span><br>") if year else ""
        away = (f"<span style='color:{theme.hex('alarm')}'>Folder je sada <b>nedostupan</b> sa ovog računara: "
                "preskače se, a indeks ostaje kakav je (prikazuje se ranije nađeno).</span><br>"
                if st.get("unreachable") else "")
        bad = st.get("unreadable") or []
        unreadable = (f"<span style='color:{theme.hex('alarm')}'>Foldera koji nisu mogli da se pročitaju (preskočeni): "
                      f"<b>{len(bad)}</b></span><br>") if bad else ""
        self.p_info.setText(
            f"Folder: <b>{self.photo_root}</b> – svi podfolderi do dna, bilo kako da se zovu<br>{warn}"
            f"{away}"
            f"Poslednji prolaz kroz sve foldere: <b>{_when(st['built'])}</b> "
            f"({st['dirs']} foldera, {st['seconds']:.1f} s; novih ili izmenjenih slika: {st['worked']}; "
            f"sam se ponavlja na 10 min)<br><br>"
            f"Slučajeva sa fotografijama: <b>{st['cases']}</b><br>"
            f"Folderi slučajeva: {st['case_folders']}<br>"
            f"{unreadable}"
            f"Slika pronađeno u svim folderima: <b>{st['found']}</b><br>"
            f"Slike u indeksu: <b>{st['indexed']}</b>, preostalo: <b>{st['pending']}</b>"
            f"{' (nastavlja se u sledećem prolazu)' if st['pending'] else ' – ništa nije preskočeno'}"
            f"{gone}<br>"
            f"Slike dodeljene slučaju (po imenu ili folderu): {st['photos']}<br>"
            f"… od toga godina iz datuma slike (broj bez /yy): {st['year_guess']}<br>"
            f"Slike bez broja slučaja (u indeksu, nisu dodeljene; folderi su ispod): <b>{st['unmatched']}</b><br>"
            f"Prepoznato: <b>{st['percent']:.1f} %</b>")
        lines = [f"{n:5d}  {d}" for d, n in st["unmatched_dirs"][:200]]
        if bad:
            lines += ["", "Nisu mogli da se pročitaju:"] + [f"       {os.path.join(self.photo_root, *r.split('/'))}"
                                                              for r in bad[:200]]
        self.p_bad.setPlainText("\n".join(lines))

    # ------------------------------------------------------------ slides
    def _slide_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        row = self._folder_row("slides")
        if row is not None:
            lay.addLayout(row)
        self.s_info = QLabel()
        self.s_info.setWordWrap(True)
        self.s_info.linkActivated.connect(self._slide_link)        # C53: „Prikaži” the slides that failed
        lay.addWidget(self.s_info)
        lay.addWidget(self._share_box("slides"))
        lay.addWidget(self._third_box())
        lay.addStretch(1)
        row = QHBoxLayout()
        self.s_now = QPushButton("Indeksiraj nove sada")
        self.s_now.setToolTip("Odmah čita nalepnice preparata koji još nisu u spisku")
        self.s_now.clicked.connect(self._slides_now)
        self.s_again = QPushButton("Pročitaj ponovo sve nalepnice…")
        self.s_again.setToolTip("Zaboravlja sve što je OCR pročitao i čita ponovo; ručno dodeljeni preparati ostaju")
        self.s_again.clicked.connect(self._slides_again)
        self.s_again.setVisible(self.can_reread)          # v0.45: not shown to who may not use it
        row.addStretch(1)
        row.addWidget(self.s_again)
        row.addWidget(self.s_now)
        lay.addLayout(row)
        return w

    # ------------------------------------------------------------ the third reading (v0.60, GLM-OCR)
    def _third_box(self) -> QWidget:
        from PySide6.QtWidgets import QComboBox, QGroupBox
        box = QGroupBox("Treće čitanje nalepnica (GLM-OCR)")
        lay = QVBoxLayout(box)
        self.t_info = QLabel()
        self.t_info.setWordWrap(True)
        lay.addWidget(self.t_info)
        row = QHBoxLayout()
        self.t_label = QLabel("Ovaj računar čita nalepnice modelom:")
        self.t_choice = QComboBox()
        self.t_choice.addItem("prema radnom mestu (Skladište i Jak računar: da)", None)
        self.t_choice.addItem("da", True)
        self.t_choice.addItem("ne", False)
        self.t_choice.setToolTip("Model mora da bude u folderu modeli\\ocr (Preuzmi model za nalepnice.bat). Na "
                                 "grafičkoj kartici čita oko 1 s po nalepnici, na procesoru 10–20 s.")
        self.t_choice.activated.connect(self._third_choice)
        row.addWidget(self.t_label)
        row.addWidget(self.t_choice, 1)
        lay.addLayout(row)
        for w in (self.t_label, self.t_choice):           # Administrator only
            w.setVisible(self.can_admin and self.db is not None)
        self.refresh_third()
        return box

    def _third_choice(self, i: int) -> None:
        from .. import ocr3
        if not self.can_admin or self.db is None:
            return
        ocr3.set_enabled(self.db.conn, ocr3.hostname(), self.t_choice.itemData(i))
        if self.sharing is not None:
            self.sharing.tick()
        self.refresh_third()

    def refresh_third(self) -> None:
        from .. import ocr3
        if not hasattr(self, "t_info"):
            return
        if self.db is None or self.index_all is None or not hasattr(self.index_all, "third_counts"):
            self.t_info.setText("Nema zajedničke baze: treće čitanje nije dostupno.")
            return
        conn = self.db.conn
        here = ocr3.hostname()
        choice = ocr3.chosen_pcs(conn).get(here.lower())
        self.t_choice.blockSignals(True)
        self.t_choice.setCurrentIndex({None: 0, True: 1, False: 2}[choice])
        self.t_choice.blockSignals(False)
        t = self.index_all.third_counts()
        q = ocr3.counts(conn)
        busy = ocr3.workers(conn)
        ok, why = ocr3.installed()
        lines = [f"Čeka treće čitanje: <b>{max(t['waiting'], q['waiting'])}</b> nalepnica"
                 + (f" (sada se čita: {q['reading']})" if q["reading"] else "")
                 + f" · pročitano: {t['done']} · za proveru: <b>{t['check']}</b>"
                 + (f" · nalepnica nije orijentisana ili je nečitljiva: <b>{t['unoriented']}</b> (Nerazvrstani)"
                    if t.get("unoriented") else "")]
        if busy:
            lines.append("Čita: " + ", ".join(f"<b>{w.get('host')}</b> ({w.get('device')}, {w.get('done', 0)} "
                                               "od pokretanja)" for w in busy))
        elif t["waiting"] or q["waiting"]:
            lines.append("<span style='color:\x00alarm\x00'><b>Nijedan računar sada ne čita nalepnice modelom "
                         "GLM-OCR.</b> Preparati se do tada razvrstavaju samo po čitanjima programa RapidOCR i "
                         "Tesseract (original i crno-belo), kada se oba slože; "
                         "ostali čekaju u Nerazvrstanim. Model se preuzima jednom (Preuzmi model za "
                         "nalepnice.bat) na Skladištu ili Jakom računaru.</span>")
        on = ocr3.enabled_here(conn)
        state = getattr(getattr(self.sharing, "third", None), "state", "") if self.sharing is not None else ""
        if on and not ok:
            lines.append(f"<span style='color:\x00alarm\x00'>Ovaj računar ({here}) treba da čita, ali model nije "
                         f"instaliran: {why}</span>")
        elif state:
            lines.append(state)
        elif ok:
            lines.append(f"Model na ovom računaru: {why}" + ("" if on else " – ovaj računar nije uključen za čitanje"))
        text = "<br>".join(lines)
        theme.bind_html(self.t_info, lambda tk, text=text: text.replace("\x00alarm\x00", tk["alarm"]))

    def refresh_slides(self):
        if not self.slide_root or self.index is None:
            self.s_info.setText("Folder skeniranih preparata nije podešen (Podešavanja → Folderi preparata…, "
                                "Administrator).")
            self.s_now.setEnabled(False)
            self.s_again.setEnabled(False)
            return
        if self._mode("slides") == "follow":          # v0.53: never walk the scanner folder from here
            known = self.index.known()
            self._slides_done({"keys": {f for f, k in known.items() if k[1] != "missing"}, "seconds": 0.0,
                               "todo": 0, "complete": True, "missing": 0, "follow": True})
            return
        self.s_info.setText(f"Folder: <b>{self.slide_root}</b><br>Brojim preparate u svim podfolderima…")
        self._pool.start(_SlideCountJob(self.slide_root, self._sig, self.index.known()))

    def _slides_done(self, res):
        if isinstance(res, str):
            self.s_info.setText(f"Folder: <b>{self.slide_root}</b><br>Greška: {res}")
            return
        from .. import ocr
        c = self.index.counts()
        u = self.index.unsure_counts()
        found = res["keys"]
        waiting = res.get("todo", 0)
        done = len(found) - waiting
        st = self.index.status() if hasattr(self.index, "status") else {"failed": 0, "missing": 0}
        gone = st["missing"] + res.get("missing", 0)
        last = self.db.setting(S.DONE_KEY) if self.db is not None else None
        try:
            last_txt = _when(datetime.fromisoformat(last)) if last else "još nije"
        except ValueError:
            last_txt = last
        self.s_info.setText(
            f"Folder: <b>{self.slide_root}</b><br>"
            f"Poslednji put kada su svi preparati bili indeksirani: <b>{last_txt}</b> "
            f"(novi se traže na 2 min)<br><br>"
            + (f"Preparata u preuzetom indeksu: <b>{len(found)}</b><br>" if res.get("follow") else
               f"Preparata u folderu: <b>{len(found)}</b> (pronađeno za {res['seconds']:.1f} s)<br>") +
            f"Indeksirano: <b>{done}</b> ({_pct(done, len(found))}), preostalo: <b>{waiting}</b>"
            f"{' (čita se u pozadini, najnoviji prvi)' if waiting else ' – ništa nije preskočeno'}<br>"
            + (f"Nalepnica nije mogla da se pročita (pokušava se ponovo): {st['failed']} "
               f"<a href='{FAILED_LINK}'>Prikaži</a><br>" if st["failed"] else "")
            + ("<i>Neki podfolderi nisu mogli da se pročitaju.</i><br>" if not res.get("complete", True) else "")
            + f"Broj slučaja pročitan sa nalepnice: {c['ocr']} ({_pct(c['ocr'], c['indexed'])})<br>"
            f"Dodeljeno ručno: {c['manual']}<br>"
            f"Nepročitano (Nerazvrstani): <b>{c['unread']}</b> ({_pct(c['unread'], c['indexed'])})<br>"
            f"Od toga dva čitanja različita: {u['case']} · kalup nesiguran („?”): {u['code']}<br><br>"
            f"Čitanje nalepnica: {ocr.status()}"
            + (f"<br>U spisku, a nema ih više u folderu: {gone}" if gone else ""))
        self.refresh_third()


    def _slide_link(self, link: str) -> None:
        if link == FAILED_LINK:
            self.show_failed_slides()

    def show_failed_slides(self) -> QDialog | None:
        """C53 (v0.153.0): the slides whose label could not be read, each with its reason (damaged or unfinished
        file, unreadable label), newest first. They are tried again at every pass."""
        rows = self.index.failed_list() if hasattr(self.index, "failed_list") else []
        d = QDialog(self)
        d.setWindowTitle("Preparati čija nalepnica nije pročitana")
        lay = QVBoxLayout(d)
        lay.addWidget(QLabel(f"Preparata: <b>{len(rows)}</b>{' (prikazano prvih 500)' if len(rows) >= 500 else ''}"
                             " – svaki se pokušava ponovo pri svakom prolazu. Oštećen ili nedovršen fajl ne "
                             "zaustavlja ostale preparate."))
        text = QPlainTextEdit(readOnly=True)
        text.setPlainText("\n".join(f"{key}\t{why or 'razlog nije zabeležen'}" for key, why in rows)
                          or "Nema takvih preparata.")
        lay.addWidget(text)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(d.reject)
        lay.addWidget(bb)
        d.resize(720, 420)
        d.setModal(False)
        d.show()
        return d

    def _slides_now(self):
        if self._mode("slides") == "follow" and self.sharing.ask_pass("slides", self._slot("slides")):
            self._share_msg("slides", "Zatraženo je čitanje novih preparata od računara koji indeksira.")
            return
        self.index_slides()
        self.s_info.setText(self.s_info.text() + "<br><br><i>Čitanje je pokrenuto u pozadini.</i>")

    def _slides_again(self):
        if not self.can_reread:                     # administrator only, also if the button were reached
            return
        if QMessageBox.question(
                self, self.windowTitle(),
                "Sve nalepnice koje je OCR pročitao biće pročitane ponovo (ručno dodeljeni preparati ostaju).\n"
                "To traje oko 1 s po preparatu i ide u pozadini. Nastaviti?") != QMessageBox.Yes:
            return
        if self._mode("slides") == "follow" and self.sharing.ask_reread(self._slot("slides")):
            self._share_msg("slides", "Zatraženo je ponovno čitanje svih nalepnica od računara koji indeksira.")
            return
        n = self.index.forget_ocr()
        self.index_slides()
        self.s_info.setText(f"Folder: <b>{self.slide_root}</b><br>{n} nalepnica će biti pročitano ponovo u pozadini.")

    # ------------------------------------------------------------ indexing once, for every computer (v0.53)
    def _mode(self, key: str) -> str:
        return self.sharing.modes.get(self._slot(key), "own") if self.sharing is not None else "own"

    def _share_box(self, key: str) -> QWidget:
        from PySide6.QtWidgets import QCheckBox, QGroupBox
        from .. import indexshare as X
        kind = X.KINDS[key]
        box = QGroupBox("Indeksiranje za sve računare")
        lay = QVBoxLayout(box)
        info = QLabel()
        info.setWordWrap(True)
        lay.addWidget(info)
        row = QHBoxLayout()
        here = QCheckBox(f"Ovaj računar indeksira {kind.label} za sve računare")
        here.setToolTip("Računar na kome je folder: indeksira ga sa svog diska i objavljuje indeks u deljenom "
                        "folderu baze; ostali računari samo preuzimaju indeks.")
        here.setVisible(self.can_admin and self.sharing is not None)
        row.addWidget(here)
        row.addStretch(1)
        lay.addLayout(row)
        self.__dict__.setdefault("_share", {})[key] = (info, here)
        here.toggled.connect(lambda on, k=key: self._set_here(k, on))
        self._refresh_share(key)
        return box

    def _refresh_share(self, key: str) -> None:
        from .. import indexshare as X
        widgets = getattr(self, "_share", {}).get(key)
        if widgets is None:
            return
        info, here = widgets
        slot = self._slot(key)
        kind = X.KINDS[key]
        if self.sharing is None or self.db is None:
            info.setText("Ovaj računar sam indeksira svoj folder.")
            return
        st = self.sharing
        kind = st.kinds.get(slot) or kind
        if kind.src is not None:                        # v0.66: the Administrator chose the folder's computer
            self._refresh_folder_share(key, slot, kind, info, (here,))
            return
        settings = st.win.settings
        here.blockSignals(True)
        here.setChecked(X._truthy(settings.value(kind.local_key, False)))
        here.blockSignals(False)
        named = X.named_indexer(self.db, kind)           # v0.52 roles: the Grossing / Storage PC decides
        here.setEnabled(named is None)
        here.setToolTip(f"Određeno radnim mestom: {kind.label} indeksira računar {named} (Radna mesta računara…)"
                        if named else here.toolTip())
        here.setVisible(self.can_admin)
        t = X.takeover(self.db, kind)                    # one left from v0.65 until it runs out (v0.66: no new ones)
        m = st.modes.get(slot, X.OWN)
        stamp = st.stamps.get(slot) or X.read_stamp(st.folder, kind)
        lines = []
        if m == X.PUBLISH:
            holder = st.locks[slot].holder()
            lines.append(f"<b>Ovaj računar ({X.hostname()}) indeksira {kind.label} za sve računare</b> sa svog diska "
                         f"(<b>{self.photo_root if key == 'photos' else self.slide_root}</b>) i objavljuje indeks u "
                         f"<b>{st.folder}</b>.")
            if holder:
                lines.append("Indeksira ga BRPIS bez prozora na ovom računaru (pokrenut sa Windowsom).")
        elif m == X.FOLLOW:
            lines.append(f"Ovaj računar ne prolazi kroz folder: preuzima indeks koji objavljuje računar "
                         f"<b>{(stamp or {}).get('host', '?')}</b>.")
        else:
            lines.append("Nijedan računar još ne objavljuje indeks ovog foldera: ovaj računar indeksira sam, kao do "
                         "sada.")
        if t is not None:
            lines.append(f"<span style='color:\x00warn\x00'>Privremeno indeksira računar <b>{t[0]}</b> do "
                         f"{_when(t[1])}.</span>")
        if stamp:
            note, late = stamp_note(stamp, mine=m == X.PUBLISH)
            pinfo = stamp.get("info") or {}
            extra = f" Poslednji prolaz trajao {pinfo['seconds']:.1f} s." if pinfo.get("seconds") is not None else ""
            ver = f" (BRPIS {stamp.get('app')}, pravila {stamp.get('rules')})"
            lines.append((f"<span style='color:\x00alarm\x00'>{note}</span>" if late else note) + ver + "." + extra)
        if st.errors.get(slot):
            lines.append(f"<span style='color:\x00alarm\x00'>{st.errors[slot]}</span>")
        msg = getattr(self, "_msgs", {}).get(key)
        if msg:
            lines.append(f"<i>{msg}</i>")
        text = "<br>".join(lines)    # colours are put in from the theme now and again after a switch of look
        theme.bind_html(info, lambda t, text=text: text.replace("\x00warn\x00", t["warn"])
                        .replace("\x00alarm\x00", t["alarm"]))

    def _refresh_folder_share(self, key: str, slot: str, kind, info, buttons) -> None:
        """One source folder (v0.66): who indexes it, its published index, and for the Administrator a folder
        whose computer has not indexed it for days."""
        from .. import indexshare as X
        from .. import sources
        for w in buttons:
            w.setVisible(False)
        st = self.sharing
        f = self.chosen.get(key)
        m = st.modes.get(slot, X.OWN)
        stamp = st.stamps.get(slot) or X.read_stamp(st.folder, kind)
        menu = "Folderi fotografija" if key == "photos" else "Folderi preparata"
        who = (f.indexer if f is not None else None) or "?"
        lines = []
        if m == X.PUBLISH:
            lines.append(f"<b>Ovaj računar ({X.hostname()}) indeksira folder „{kind.name}” za sve računare</b> "
                         f"(<b>{f.where if f else ''}</b>) i objavljuje indeks u <b>{st.folder}</b>.")
            if st.locks[slot].holder():
                lines.append("Indeksira ga BRPIS bez prozora na ovom računaru (pokrenut sa Windowsom).")
        else:
            lines.append(f"Folder „{kind.name}” indeksira računar <b>{who}</b>; ovaj računar ne prolazi kroz folder, "
                         "samo preuzima objavljeni indeks.")
        lines.append(f"<i>Računar koji indeksira bira Administrator (Podešavanja → {menu}…).</i>")
        if stamp:
            note, late = stamp_note(stamp, mine=m == X.PUBLISH)
            pinfo = stamp.get("info") or {}
            extra = f" Poslednji prolaz trajao {pinfo['seconds']:.1f} s." if pinfo.get("seconds") is not None else ""
            ver = f" (BRPIS {stamp.get('app')}, pravila {stamp.get('rules')})"
            lines.append((f"<span style='color:\x00alarm\x00'>{note}</span>" if late else note) + ver + "." + extra)
        if self.can_admin and f is not None:
            try:
                late_txt = X.late(self.db, f)
            except Exception:
                late_txt = None
            if late_txt:
                lines.append(f"<span style='color:\x00warn\x00'><b>{late_txt}</b>: računar {who} nije indeksirao "
                             f"ovaj folder {sources.LATE_DAYS} dana. Ako je isključen, izaberite drugi računar "
                             f"(Podešavanja → {menu}… → Računar…).</span>")
        if st.errors.get(slot):
            lines.append(f"<span style='color:\x00alarm\x00'>{st.errors[slot]}</span>")
        msg = getattr(self, "_msgs", {}).get(key)
        if msg:
            lines.append(f"<i>{msg}</i>")
        text = "<br>".join(lines)
        theme.bind_html(info, lambda t, text=text: text.replace("\x00warn\x00", t["warn"])
                        .replace("\x00alarm\x00", t["alarm"]))

    def _share_msg(self, key: str, text: str) -> None:
        self.__dict__.setdefault("_msgs", {})[key] = text
        self._refresh_share(key)

    def _set_here(self, key: str, on: bool) -> None:
        from .. import indexshare as X
        if not self.can_admin or self.sharing is None:
            return
        X.set_this_pc_indexes(X.KINDS[key], self.sharing.win.settings, on)
        self.sharing.tick()
        self._refresh_share(key)
        self._refresh_headless()

    def _headless_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.h_info = QLabel()
        self.h_info.setWordWrap(True)
        self.h_btn = QPushButton()
        self.h_btn.clicked.connect(self._toggle_headless)
        row.addWidget(self.h_info, 1)
        row.addWidget(self.h_btn)
        self._refresh_headless()
        return row

    def _refresh_headless(self) -> None:
        from .. import indexshare as X
        if not hasattr(self, "h_btn"):
            return
        publishes = self.sharing is not None and "publish" in self.sharing.modes.values()
        on = X.startup_file().exists()
        self.h_btn.setText("Ne pokreći sa Windowsom" if on else "Indeksiraj i bez prijave (sa Windowsom)")
        self.h_btn.setToolTip("BRPIS bez prozora indeksira i kada niko nije prijavljen u program; pokreće se "
                              "kada se Windows pokrene (fascikla Startup).")
        self.h_btn.setVisible(self.can_admin and (publishes or on))
        self.h_info.setText("Indeksiranje bez prozora: <b>pokreće se sa Windowsom</b>" if on and self.can_admin
                            else "")

    def _toggle_headless(self) -> None:
        from .. import indexshare as X
        if not self.can_admin:
            return
        try:
            if X.startup_file().exists():
                X.remove_startup()
                X.stop_file().write_text("stop", encoding="utf-8")
            else:
                X.install_startup()
                X.start_headless()
        except OSError as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
        self._refresh_headless()


# ---------------------------------------------------------------- indexing once, for every computer (v0.53)
class _ShareSignals(QObject):
    fetched = Signal(str, object, object)     # slot, path of the checked copy, stamp
    published = Signal(str, object)           # slot, stamp (dict) or error text
    failed = Signal(str, str)                 # slot, message


class _FetchJob(QRunnable):
    def __init__(self, follower, stamp, sig):
        super().__init__()
        self.follower, self.stamp, self.sig = follower, stamp, sig

    def run(self):
        try:
            self.sig.fetched.emit(self.follower.kind.slot, self.follower.fetch(self.stamp), self.stamp)
        except Exception as e:                       # a share that went away: try again at the next look
            self.sig.failed.emit(self.follower.kind.slot, str(e))


class _PublishJob(QRunnable):
    """A photo pass (photos only) and publishing, in a worker: nothing here touches the main window."""

    def __init__(self, kind, root, share_root, folder, sig, info=None, photo_pass=False, publish=True, source=None,
                 force=False, hold=False):
        super().__init__()
        self.kind, self.root, self.share_root, self.folder, self.sig = kind, root, share_root, folder, sig
        self.info, self.photo_pass, self.publish, self.source = info or {}, photo_pass, publish, source
        self.force, self.hold = force, hold         # v0.122.4: indexshare.publish

    def run(self):
        from .. import indexshare as X
        try:
            info = dict(self.info)
            if self.photo_pass:
                idx = P.FolderIndex.for_folder(self.source) if self.source is not None else \
                    P.FolderIndex.for_root(self.root)
                idx.build()
                st = idx.stats()
                info.update(seconds=round(st["seconds"], 2), folders=st["dirs"], photos=st["found"],
                            cases=st["cases"], pending=st["pending"], unreadable=len(st["unreadable"]))
                if st.get("unreachable"):
                    info["unreachable"] = True
            if not self.publish:                      # another computer publishes: only this one's own index
                self.sig.published.emit(self.kind.slot, {"changed": True, "local": True, "info": info})
                return
            stamp = X.publish(None, self.kind, self.share_root, info, folder=self.folder, bump=False,
                              force=self.force, hold=self.hold)
            self.sig.published.emit(self.kind.slot, stamp)
        except Exception as e:
            self.sig.published.emit(self.kind.slot, f"{type(e).__name__}: {e}")


def stamp_note(stamp: dict | None, mine: bool = False) -> tuple[str, bool]:
    """('Indeks: GROSSING-PC, objavljen 27.11.2026. u 10:42, proveren u 10:44', late?) for the panels."""
    if not stamp:
        return "", False
    try:
        pub = datetime.fromisoformat(stamp.get("published_at") or stamp.get("checked_at"))
        chk = datetime.fromisoformat(stamp.get("checked_at") or stamp.get("published_at"))
    except (TypeError, ValueError):
        return "", False
    from .. import indexshare as X
    late = (datetime.now() - chk).total_seconds() > X.QUIET_SECONDS
    who = "ovaj računar" if mine else stamp.get("host", "?")
    text = f"Indeks: {who}, promenjen {_when(pub)}"
    if chk.date() == pub.date() and chk >= pub:
        text += f", proveren u {chk:%H:%M}"
    elif chk >= pub:
        text += f", proveren {_when(chk)}"
    if late and not mine:
        text += f" – računar {stamp.get('host', '?')} se ne javlja; prikazuje se poslednji indeks"
    return text, late


class IndexSharing(QObject):
    """The open program's part of indexing once (indexshare.py). Every 15 seconds, per slot – one per source
    folder in the Administrator's lists (v0.66, sources.py: 'photos-3', 'slides-5'), or 'photos' / 'slides' for
    the one folder of v0.53 – v0.65 while there are no lists:
    PUBLISH – this computer indexes the folder for all (the Administrator chose it): photo passes every 2 minutes,
              slide labels by the main window's own pass, each followed by publishing; when the program without a
              window (--indeksiranje) already indexes on this computer, only shows what it writes; a folder this
              computer cannot reach is skipped („nedostupan”) and its index stays;
    FOLLOW  – looks at the published stamp and takes a new copy when there is one; never walks the folder;
    OWN     – as before v0.53 (old single folder only).
    `win` is the main window: _photo_root(), _slide_root(), slide_index, slide_panel, photo_panel,
    refresh_photos(), index_slides(), db, settings."""

    changed = Signal(str)                        # kind key ('photos' / 'slides'): an index file changed

    def __init__(self, win, interval_ms: int = 15_000, start: bool = True):
        super().__init__(win)
        from .. import indexshare as X
        self.X, self.win = X, win
        self.folder = X.publish_dir(win.db)
        self._away = False                      # UI1: the shared database is unreachable (the live refresh says so)
        self.locks: dict[str, object] = {}
        self.followers: dict[str, object] = {}
        self.modes: dict[str, str] = {}
        self.last_pass: dict[str, float] = {}
        self.stamps: dict[str, dict | None] = {}
        self.errors: dict[str, str] = {}
        self.kinds: dict[str, object] = {}          # slot -> indexshare.Kind
        self.sources: dict[str, object] = {}        # slot -> sources.Folder (None: the old single folder)
        self._busy: set[str] = set()
        self._asked: set[str] = set()               # v0.122.4: slide passes asked for: published at once
        self._pending: dict[str, tuple] = {}        # slot -> (copy, stamp) waiting to be put in place
        self._local_mtime: dict[str, float] = {}
        self._signature = None
        self._stopped = False
        self._slots()
        # v0.60: the third reading of slide labels (GLM-OCR) when this computer is switched on for it
        self.third = X.ThirdReader(win.db, "program", log=lambda text: None,
                                   root=lambda: X.local_path(self.root("slides")))
        from .. import fragments                    # I2: pieces of tissue on the slides this computer indexes
        self.fragments = fragments.Counter(self.third._connect, X.hostname(), log=_program_log)   # C58: errors logged
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._sig = _ShareSignals()
        self._sig.fetched.connect(self._fetched)
        self._sig.failed.connect(self._failed)
        self._sig.published.connect(self._published)
        from PySide6.QtCore import QTimer
        live = self._live(win.db)                    # v0.52: one live refresh for the whole program
        if live is not None:
            live.changed.connect(self._live_changed)
            interval_ms = max(interval_ms, 60_000)   # then the timer only paces passes of the indexing PC
        self.timer = QTimer(self, interval=interval_ms)
        self.timer.timeout.connect(self.tick)
        if start:
            self.timer.start()
            QTimer.singleShot(1500, self, self.tick)

    @staticmethod
    def _live(db):
        try:
            from . import live                       # v0.52 (built side by side); absent before it is merged
            return live.shared(db)
        except Exception:
            return None

    def _live_changed(self, areas) -> None:
        if not areas or {"photos", "slides", "workplace"} & set(areas):   # also a folder added or given away
            self.tick()

    # ------------------------------------------------------------ slots
    def _slots(self) -> list[str]:
        """The slots now (from the folder lists in memory, sources.current); state for new ones is made here."""
        from .. import sources
        X = self.X
        out = []
        for key in ("photos", "slides"):
            got = sources.current(key)
            pairs = [(X.for_folder(f), f) for f in got] if got else [(X.KINDS[key], None)]
            for kind, f in pairs:
                slot = kind.slot
                out.append(slot)
                self.kinds[slot], self.sources[slot] = kind, f
                if slot not in self.locks:
                    self.locks[slot] = X.IndexLock(kind, "program")
                    self.followers[slot] = X.Follower(kind, self.folder)
                    self.modes[slot] = X.OWN
                    self.last_pass[slot] = 0.0
                    self.stamps[slot] = None
                elif self.followers[slot].kind != kind:          # renamed: same files, new name in messages
                    self.followers[slot].kind = kind
        for slot in list(self.locks):
            if slot not in out:                                  # a folder taken out of the lists
                self.locks.pop(slot).release()
                for d in (self.followers, self.modes, self.last_pass, self.stamps, self.errors, self.kinds,
                          self.sources, self._pending):
                    d.pop(slot, None)
        return out

    def slots_of(self, key: str) -> list[str]:
        return [s for s, k in self.kinds.items() if k.key == key]

    def _photo_index(self, slot: str):
        f = self.sources.get(slot)
        if f is not None:
            return P.FolderIndex.for_folder(f)
        root = self.root(slot)
        return P.FolderIndex.for_root(root) if root else None

    # ------------------------------------------------------------ what the main window asks
    def root(self, slot: str) -> str | None:
        f = self.sources.get(slot)
        if f is not None:
            return f.where
        key = self.kinds[slot].key if slot in self.kinds else slot
        return self.win._photo_root() if key == "photos" else self.win._slide_root()

    def may_index_slides(self, slot: str = "slides") -> bool:
        """The main window's own slide pass of one folder runs only when this computer indexes it for itself
        (old single folder) or for everybody and the program without a window is not doing it."""
        m = self.modes.get(slot, self.X.OWN)
        if m == self.X.PUBLISH:
            f = self.sources.get(slot)
            if f is not None:
                from .. import sources
                if not sources.reachable(f):
                    self.errors[slot] = f"folder „{f.name}” je {sources.UNREACHABLE}"
                    return False
            return self.locks[slot].acquire()
        return m == self.X.OWN and slot in self.locks and self.sources.get(slot) is None

    def slide_pass_done(self, n: int, src: int | None = None) -> None:
        slot = self.X.SLIDES.slot if src is None else f"slides-{src}"
        if self.modes.get(slot) == self.X.PUBLISH and self.locks[slot].held:
            index = self.win.slide_index
            part = index.index_of(src) if src is not None and hasattr(index, "index_of") else index
            if part is None:
                return
            try:
                part.sync_manual()                          # assignments made on other computers go along
                part.sync_third()                           # v0.60: GLM-OCR's readings in, new labels out
                part.sync_orders(self.root(slot))           # v0.62: orders for the Skener workplace
            except Exception:
                pass
            c = part.counts()
            asked = slot in self._asked
            self._asked.discard(slot)
            self._publish(slot, {"read": n, "slides": c["indexed"], "ocr": c["ocr"], "manual": c["manual"],
                                 "unread": c["unread"]}, hold=bool(n) and not asked)   # n: a scan batch comes in

    def ask_pass(self, key: str, slot: str | None = None) -> bool:
        """'Index again now' on a computer that does not index: asks the indexing computer of the folder (`slot`)
        or of every folder of `key` that this computer follows. True when anything was asked."""
        asked = False
        for slot in ([slot] if slot else self.slots_of(key)):
            if self.modes.get(slot) == self.X.FOLLOW:
                self.X.request(self.win.db, self.X.REQUEST_KEY.format(slot))
                asked = True
        return asked

    def ask_reread(self, slot: str | None = None) -> bool:
        asked = False
        for slot in ([slot] if slot else self.slots_of("slides")):
            if self.modes.get(slot) == self.X.FOLLOW:
                src = self.kinds[slot].src
                self.X.request(self.win.db, self.X.REREAD_KEY if src is None else f"{self.X.REREAD_KEY}_{src}")
                asked = True
        return asked

    # ------------------------------------------------------------ the 15 second look
    def _reload_sources(self) -> None:
        from .. import sources
        try:
            sources.load(self.win.db.conn, self.win.settings)
        except Exception:
            return
        sig = tuple((f.id, f.kind, f.name, f.path, f.indexer, f.main, f.position, f.local)
                    for k in sources.KINDS for f in sources.current(k))
        if self._signature is not None and sig != self._signature and hasattr(self.win, "_sources_changed"):
            self._signature = sig
            try:
                self.win._sources_changed()
            except Exception:
                pass
        self._signature = sig

    def tick(self) -> None:
        """The 15 second look. UI1: while the shared database is unreachable (the live refresh found the server
        away, its folder holds the published indexes too) nothing here touches the share or the database, so the
        window is not held again at every look; a database error of one look is logged, never a box."""
        if self._stopped:
            return
        from . import live as live_ui
        if live_ui.away():
            self._away = True
            self.update_notes()
            return
        self._away = False
        try:
            self._tick()
        except dbguard.errors() as e:
            dbguard._log(e, "baza nije dostupna (indeksi – provera na 15 s)")
            self.update_notes()

    def _tick(self) -> None:
        X, db = self.X, self.win.db
        self._reload_sources()
        from .. import sources
        counted = []                                    # I2: (folder id, root) of the slide folders indexed here
        for slot in self._slots():
            kind, f = self.kinds[slot], self.sources[slot]
            root = self.root(slot)
            try:
                m = X.mode(db, kind, self.win.settings, root)
            except Exception:
                m = self.modes[slot]
            if m != self.modes[slot] and m != X.PUBLISH:
                self.locks[slot].release()
            self.modes[slot] = m
            if kind.photos and root:
                idx = self._photo_index(slot)
                if idx is not None:
                    idx.passive = m != X.OWN
            if m == X.FOLLOW:
                if self.errors.get(slot, "").endswith("indeks ostaje kakav je"):
                    self.errors.pop(slot, None)
                fol = self.followers[slot]
                self.stamps[slot] = fol.stamp or X.read_stamp(self.folder, kind)
                if slot in self._pending:
                    self._install(slot, *self._pending.pop(slot))
                    continue
                stamp = fol.check()
                if stamp is not None and slot not in self._busy:
                    self._busy.add(slot)
                    self._pool.start(_FetchJob(fol, stamp, self._sig))
                elif fol.stamp:
                    self.stamps[slot] = fol.stamp
            elif m == X.PUBLISH:
                self.stamps[slot] = X.read_stamp(self.folder, kind)
                if not self.locks[slot].acquire():
                    self._watch_local(slot)                    # the program without a window indexes here
                    continue
                if f is not None and not sources.reachable(f):
                    self.errors[slot] = f"folder „{f.name}” je {sources.UNREACHABLE}; indeks ostaje kakav je"
                    continue
                if self.errors.get(slot, "").endswith("indeks ostaje kakav je"):
                    self.errors.pop(slot, None)
                again = X.take_request(db, self.win.settings, X.REPUBLISH_KEY.format(slot))   # v0.122.4
                if not kind.photos:
                    counted.append((kind.src, X.local_path(root)))
                    reread = X.REREAD_KEY if kind.src is None else f"{X.REREAD_KEY}_{kind.src}"
                    if again:                              # another computer found the published file broken
                        self._publish(slot, {}, force=True)
                    if X.take_request(db, self.win.settings, reread):
                        part = self._slide_part(kind.src)
                        if part is not None:
                            part.forget_ocr()
                        self._asked.add(slot)
                        self.win.index_slides()
                    elif X.take_request(db, self.win.settings, X.REQUEST_KEY.format(slot)):
                        self._asked.add(slot)
                        self.win.index_slides()
                    elif not again and (not self.stamps[slot]
                                        or not X.same_host(self.stamps[slot].get("host"), X.hostname())):
                        self._publish(slot, {})            # first publishing from this computer
                    continue
                asked = X.take_request(db, self.win.settings, X.REQUEST_KEY.format(slot))
                if (asked or again or time.time() - self.last_pass[slot] >= X.PASS_SECONDS) \
                        and slot not in self._busy:
                    self.last_pass[slot] = time.time()
                    self._publish(slot, {}, photo_pass=True, force=again)
        try:
            self.third.tick()
        except Exception as e:                          # never in the way of indexing
            self.third.state = f"Treće čitanje nalepnica: {e}"
        try:
            self.fragments.tick(counted)
        except Exception:                               # never in the way of indexing
            pass
        self.update_notes()

    def _slide_part(self, src):
        index = self.win.slide_index
        if src is not None and hasattr(index, "index_of"):
            return index.index_of(src)
        return index if src is None else None

    def _share_root(self, slot: str) -> str | None:
        f = self.sources.get(slot)
        return f.path if f is not None else self.X.shared_root(self.win.db, self.kinds[slot])

    def _publish(self, slot: str, info: dict, photo_pass: bool = False, force: bool = False,
                 hold: bool = False) -> None:
        X = self.X
        if slot in self._busy:
            return
        kind = self.kinds[slot]
        if kind.src is not None:                    # v0.66: the folder's computer is the only one; no other check
            other = None
        else:
            other = None if X.takeover(self.win.db, kind) else X.another_publisher(self.folder, kind)
        if other and not photo_pass:
            self.errors[slot] = f"I računar {other} objavljuje ovaj indeks; ovaj računar ne objavljuje"
            return
        self._busy.add(slot)
        self._pool.start(_PublishJob(kind, self.root(slot), self._share_root(slot), self.folder, self._sig, info,
                                     photo_pass, publish=not other, source=self.sources.get(slot),
                                     force=force, hold=hold))

    def _watch_local(self, slot: str) -> None:
        """This computer's index file changed (written by the program without a window): show it."""
        from .. import localindex
        try:
            mt = os.stat(localindex.index_path(self.kinds[slot].file)).st_mtime
        except OSError:
            return
        if self._local_mtime.get(slot) == mt:
            return
        first = slot not in self._local_mtime
        self._local_mtime[slot] = mt
        if not first:
            self._reload(slot)

    def _reload(self, slot: str) -> None:
        kind = self.kinds.get(slot)
        if kind is None:
            return
        if kind.photos:
            idx = self._photo_index(slot)
            if idx is not None:
                idx.reload()
            self.win.refresh_photos()
        else:
            self.win.slide_panel.reload()
        self.changed.emit(kind.key)

    # ------------------------------------------------------------ results of the workers
    def _fetched(self, slot: str, path, stamp) -> None:
        self._busy.discard(slot)
        if self._stopped:                       # the window is closing: a late result changes nothing
            return
        if self.modes.get(slot) == self.X.FOLLOW:
            self._install(slot, path, stamp)

    def _install(self, slot: str, path, stamp) -> None:
        from .. import localindex
        fol, kind = self.followers[slot], self.kinds[slot]
        try:
            if kind.photos:
                root = self.root(slot)
                idx = self._photo_index(slot) if root else None
                if idx is not None and not idx._build_lock.acquire(blocking=False):
                    self._pending[slot] = (path, stamp)        # a lookup is reading it: next time
                    return
                try:
                    fol.install(path, stamp, root=root)
                finally:
                    if idx is not None:
                        idx._build_lock.release()
            else:
                index = self.win.slide_index
                part = self._slide_part(kind.src)
                if part is None:
                    fol.install(path, stamp)
                else:
                    part.conn.close()
                    try:
                        fol.install(path, stamp)
                    finally:
                        conn = localindex.connect(kind.file)
                        if kind.src is not None and hasattr(index, "reopen") and index is not part:
                            index.reopen(kind.src, conn)
                        else:
                            part.reopen(conn)
        except OSError as e:
            self._pending[slot] = (path, stamp)
            self.errors[slot] = f"Novi indeks još nije stavljen na mesto ({e})"
            return
        except Exception as e:                  # UI1: any other error is tried again at the next look, the index
            from .. import errorhook             # is opened again there (it never stays closed until a restart)
            errorhook.log_exception(e, f"indeks {slot} – stavljanje na mesto")
            self._pending[slot] = (path, stamp)
            self.errors[slot] = f"Novi indeks još nije stavljen na mesto ({type(e).__name__}); pokušava ponovo"
            return
        self.errors.pop(slot, None)
        self.stamps[slot] = stamp
        self._reload(slot)
        self.update_notes()

    def _failed(self, slot: str, msg: str) -> None:
        self._busy.discard(slot)
        if self._stopped:                       # the window is closing: a late result changes nothing
            return
        self.errors[slot] = msg
        fol = self.followers.get(slot)
        if fol is not None and fol.broken():    # v0.122.4: the published file itself is broken: publish it again
            try:
                fol.ask_republish(self.win.db)
            except Exception:                   # the database is away: asked again after the next two checks
                pass

    def _published(self, slot: str, stamp) -> None:
        self._busy.discard(slot)
        if self._stopped:                       # the window is closing: a late result changes nothing
            return
        kind = self.kinds.get(slot)
        if kind is None:
            return
        if isinstance(stamp, str):
            self.errors[slot] = stamp
        elif stamp.get("local"):
            other = self.X.another_publisher(self.folder, kind)
            self.errors[slot] = f"I računar {other} objavljuje ovaj indeks; ovaj računar ne objavljuje"
            if kind.photos:
                self._reload(slot)
        else:
            self.errors.pop(slot, None)
            if (stamp.get("info") or {}).get("unreachable") and self.sources.get(slot) is not None:
                from .. import sources
                self.errors[slot] = (f"folder „{self.sources[slot].name}” je {sources.UNREACHABLE}; "
                                     "indeks ostaje kakav je")
            self.stamps[slot] = stamp
            if stamp.get("changed"):
                self.X.bump(self.win.db, kind)
            if kind.photos:
                self._reload(slot)
        self.update_notes()

    # ------------------------------------------------------------ the line under the panels
    def note_of(self, slot: str) -> tuple[str, bool]:
        """The note of one slot (one folder)."""
        m = self.modes.get(slot, self.X.OWN)
        if self._away and m != self.X.OWN:      # UI1: nothing is read from the database while it is away
            return AWAY_NOTE, True
        if m == self.X.OWN:
            return (self.errors[slot], True) if self.errors.get(slot) else ("", False)
        text, late = stamp_note(self.stamps.get(slot), mine=m == self.X.PUBLISH)
        kind = self.kinds[slot]
        if m == self.X.PUBLISH and not text:
            text = "Indeks: ovaj računar indeksira za sve računare"
        elif m == self.X.FOLLOW and not text:
            if kind.src is not None:
                who = self.X.folder_indexer(self.win.db, kind) or "?"
            else:
                t = self.X.takeover(self.win.db, kind)
                who = t[0] if t else self.X.named_indexer(self.win.db, kind) or "?"
            text = f"Indeks: čeka se prvi indeks sa računara {who}; do tada se prikazuje indeks ovog računara"
        if self.errors.get(slot):
            return (text + " · " if text else "") + self.errors[slot], True
        return text, late

    def note(self, key: str) -> tuple[str, bool]:
        """The line under the photos or slides: one folder as before; several, each with its name."""
        slots = self.slots_of(key)
        parts, warn = [], False
        for slot in slots:
            text, late = self.note_of(slot)
            if not text:
                continue
            f = self.sources.get(slot)
            parts.append(f"{f.name}: {text}" if f is not None and len(slots) > 1 else text)
            warn = warn or late
        text = " · ".join(parts)
        if key == "slides":
            third = self.third_notice()
            if third:
                return (text + " · " if text else "") + third, True
        return text, warn

    def third_notice(self) -> str:
        """v0.60, for the Administrator: labels wait for GLM-OCR and no computer reads them (model missing)."""
        shows = getattr(self.win, "shows", None)
        if shows is None or not shows("folders"):
            return ""
        try:
            from .. import ocr3
            waiting = ocr3.counts(self.win.db.conn)["waiting"]
            if not waiting or ocr3.workers(self.win.db.conn):
                return ""
        except Exception:
            return ""
        return (f"{waiting} nalepnica čeka treće čitanje (GLM-OCR), a nijedan računar ga ne radi – model nije "
                "instaliran (Fotografije/Sken → Sken)")

    def update_notes(self) -> None:
        for key, panel in (("photos", getattr(self.win, "photo_panel", None)),
                           ("slides", getattr(self.win, "slide_panel", None))):
            if panel is not None and hasattr(panel, "set_index_note"):
                panel.set_index_note(*self.note(key))

    def stop(self) -> None:
        self._stopped = True
        self.timer.stop()
        self.third.stop()
        self.fragments.stop()
        for lock in self.locks.values():
            lock.release()
