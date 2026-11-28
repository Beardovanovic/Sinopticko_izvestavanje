"""'Fotografije/Sken' window: how much of the photo folder and the slide scanner folder Sinoptik has indexed,
when it last went through all folders, and buttons to index again now (v0.31)."""
from __future__ import annotations

import os
from datetime import datetime

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit,
                               QPushButton, QTabWidget, QVBoxLayout, QWidget)

from .. import photos as P
from .. import slides as S
from . import theme

PHOTOS, SLIDES = 0, 1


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
    def __init__(self, root: str, rebuild: bool, sig: _Signals):
        super().__init__()
        self.root, self.rebuild, self.sig = root, rebuild, sig

    def run(self):
        try:
            idx = P.FolderIndex.for_root(self.root)
            if self.rebuild or not idx.built:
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
                 index_slides, db=None, tab: int = PHOTOS, parent=None, can_reread: bool = True):
        super().__init__(parent)
        self.setWindowTitle("Fotografije/Sken – indeksiranje")
        self.resize(720, 520)
        self.photo_root, self.slide_root, self.index, self.index_slides, self.db = (
            photo_root, slide_root, index, index_slides, db)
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
        self.tabs.setCurrentIndex(tab)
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
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Close).setText("Zatvori")
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.refresh_photos(rebuild=False)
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
            path, _ = QFileDialog.getOpenFileName(self, "Kopija indeksa", "", "Indeks Sinoptika (*.db)")
        if not path:
            return None
        import sqlite3
        try:
            con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            con.close()
        except sqlite3.Error:
            tables = set()
        try:
            if "photo_file" in tables:
                n = localindex.import_copy(path, localindex.PHOTOS, ("photo_file",))
                self.refresh_photos(rebuild=True)
                what = "fotografija"
            elif "slide_index" in tables:
                n = localindex.import_copy(path, localindex.SLIDES, ("slide_index",))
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

    # ------------------------------------------------------------ photos
    def _photo_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.p_info = QLabel()
        self.p_info.setWordWrap(True)
        lay.addWidget(self.p_info)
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
            self.p_info.setText("Folder fotografija nije podešen (Podešavanja → Folder makroskopskih fotografija…).")
            self.p_btn.setEnabled(False)
            return
        self.p_btn.setEnabled(False)
        self.p_info.setText(f"Folder: <b>{self.photo_root}</b><br>Prolazim kroz foldere…")
        self._pool.start(_PhotoJob(self.photo_root, rebuild, self._sig))

    def _photos_progress(self, n: int):
        if not self.p_btn.isEnabled():
            self.p_info.setText(f"Folder: <b>{self.photo_root}</b><br>Prolazim kroz sve podfoldere… ({n} foldera)")

    def _photos_done(self, st):
        self.p_btn.setEnabled(True)
        if isinstance(st, str):
            self.p_info.setText(f"Folder: <b>{self.photo_root}</b><br>Greška: {st}")
            return
        gone = f", nema ih više u folderu: {st['missing']}" if st.get("missing") else ""
        year = P.year_folder(self.photo_root)
        warn = (f"<span style='color:{theme.hex('alarm')}'>Ovo je folder jedne godine: indeksira se samo ta godina. Za sve "
                f"godine izaberite folder iznad: <b>{year}</b>.</span><br>") if year else ""
        bad = st.get("unreadable") or []
        unreadable = (f"<span style='color:{theme.hex('alarm')}'>Foldera koji nisu mogli da se pročitaju (preskočeni): "
                      f"<b>{len(bad)}</b></span><br>") if bad else ""
        self.p_info.setText(
            f"Folder: <b>{self.photo_root}</b> – svi podfolderi do dna, bilo kako da se zovu<br>{warn}"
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
        self.s_info = QLabel()
        self.s_info.setWordWrap(True)
        lay.addWidget(self.s_info)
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

    def refresh_slides(self):
        if not self.slide_root or self.index is None:
            self.s_info.setText("Folder skeniranih preparata nije podešen (Podešavanja → Folder skeniranih preparata…).")
            self.s_now.setEnabled(False)
            self.s_again.setEnabled(False)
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
            f"Preparata u folderu: <b>{len(found)}</b> (pronađeno za {res['seconds']:.1f} s)<br>"
            f"Indeksirano: <b>{done}</b> ({_pct(done, len(found))}), preostalo: <b>{waiting}</b>"
            f"{' (čita se u pozadini, najnoviji prvi)' if waiting else ' – ništa nije preskočeno'}<br>"
            + (f"Nalepnica nije mogla da se pročita (pokušava se ponovo): {st['failed']}<br>" if st["failed"] else "")
            + ("<i>Neki podfolderi nisu mogli da se pročitaju.</i><br>" if not res.get("complete", True) else "")
            + f"Broj slučaja pročitan sa nalepnice: {c['ocr']} ({_pct(c['ocr'], c['indexed'])})<br>"
            f"Dodeljeno ručno: {c['manual']}<br>"
            f"Nepročitano (Nerazvrstani): <b>{c['unread']}</b> ({_pct(c['unread'], c['indexed'])})<br>"
            f"Od toga dva čitanja različita: {u['case']} · kalup nesiguran („?”): {u['code']}<br><br>"
            f"Čitanje nalepnica: {ocr.status()}"
            + (f"<br>U spisku, a nema ih više u folderu: {gone}" if gone else ""))


    def _slides_now(self):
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
        n = self.index.forget_ocr()
        self.index_slides()
        self.s_info.setText(f"Folder: <b>{self.slide_root}</b><br>{n} nalepnica će biti pročitano ponovo u pozadini.")
