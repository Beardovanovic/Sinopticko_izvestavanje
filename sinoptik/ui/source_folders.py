"""„Folderi fotografija” and „Folderi preparata” (v0.66, Administrator): the source folders of grossing photos and
of scanned slides (sources.py). Each folder has a name, a path and the one computer that indexes it; one photo
folder is the main one (the grossing station saves new photos there)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import sources
from . import theme

HELP = {
    sources.PHOTOS: ("Folderi u kojima su makroskopske fotografije. Indeksiraju se svi podfolderi do dna, a slika "
                     "pripada slučaju po broju u svom imenu ili imenu foldera. <b>Glavni</b> folder je onaj u koji "
                     "aparat za makroskopiju snima nove fotografije: samo za njega važe aktivan slučaj, nizovi "
                     "snimaka i sat kamere. Program samo čita fotografije."),
    sources.SLIDES: ("Folderi u kojima skener čuva skenirane preparate (.mrxs i DICOM), sa svim podfolderima. "
                     "Program samo čita preparate."),
}
PLACEHOLDER = {sources.PHOTOS: r"\\SERVER\Makroskopija", sources.SLIDES: r"\\SKLADISTE\Skener"}


def known_hosts(conn) -> list[str]:
    """Computers the department database knows (Radna mesta računara), this one first."""
    from ..indexshare import hostname
    me = hostname()
    out = [me]
    try:
        from .. import workplace
        for r in workplace.pcs(conn):
            h = r.get("host")
            if h and h.lower() not in {x.lower() for x in out}:
                out.append(h)
    except Exception:
        pass
    return out


class _ReachSignals(QObject):
    done = Signal(object)                 # {folder id: True/False}


class _ReachJob(QRunnable):
    def __init__(self, items, sig):
        super().__init__()
        self.items, self.sig = items, sig

    def run(self):
        out = {}
        for f in self.items:
            try:
                out[f.id] = sources.reachable(f)
            except Exception:
                out[f.id] = False
        self.sig.done.emit(out)


class FolderEditDialog(QDialog):
    """A new folder: name, path and the computer that indexes it (all three are required)."""

    def __init__(self, kind: str, hosts: list[str], parent=None, name: str = "", path: str = ""):
        super().__init__(parent)
        self.kind = kind
        self.setWindowTitle("Novi folder " + ("fotografija" if kind == sources.PHOTOS else "preparata"))
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(name)
        self.name.setPlaceholderText("npr. Makroskopija 1" if kind == sources.PHOTOS else "npr. Skener sala 2")
        self.path = QLineEdit(path)
        self.path.setPlaceholderText(PLACEHOLDER[kind])
        browse = QPushButton("Izaberi…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.path, 1)
        row.addWidget(browse)
        self.host = QComboBox()
        self.host.setEditable(True)
        self.host.addItems(hosts)
        self.host.setCurrentIndex(-1)
        self.host.setToolTip("Računar na kome je folder (ili koji ga najbrže čita): samo on prolazi kroz folder i "
                             "objavljuje indeks; ostali računari ga preuzimaju.")
        form.addRow("Naziv:", self.name)
        form.addRow("Folder:", row)
        form.addRow("Indeksira ga računar:", self.host)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Dodaj")
        bb.button(QDialogButtonBox.Cancel).setText("Otkaži")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, self.windowTitle(), self.path.text() or "")
        if d:
            self.path.setText(str(Path(d)))

    def values(self) -> tuple[str, str, str]:
        return self.name.text().strip(), self.path.text().strip(), self.host.currentText().strip()

    def _ok(self):
        name, path, host = self.values()
        if not name or not path or not host:
            QMessageBox.warning(self, self.windowTitle(), "Upišite naziv, folder i računar koji ga indeksira.")
            return
        if self.kind == sources.PHOTOS:
            from .. import photos as P
            year = P.year_folder(path)
            if year is not None:
                ans = QMessageBox.question(
                    self, self.windowTitle(),
                    f"{path} je folder jedne godine: indeksirala bi se samo ta godina.\n"
                    f"Izabrati folder iznad ({year}) da bi se indeksirale sve godine?",
                    QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
                if ans == QMessageBox.Cancel:
                    return
                if ans == QMessageBox.Yes:
                    self.path.setText(str(year))
                    path = str(year)
        from .. import photos as P
        err = P.check_root(path)
        if err and QMessageBox.question(self, self.windowTitle(),
                                        f"{err}\nDodati ipak (npr. računar trenutno nije uključen)?") != QMessageBox.Yes:
            return
        if len(path) > 1 and path[1] == ":" and QMessageBox.question(
                self, self.windowTitle(),
                f"{path} je lokalni ili mapirani disk. Ostali računari ga možda ne vide pod istim slovom.\n"
                f"Bolje je pun mrežni naziv ({PLACEHOLDER[self.kind]}). Dodati ipak?") != QMessageBox.Yes:
            return
        self.accept()


class SourceFoldersDialog(QDialog):
    """The list of one kind. Only the Administrator opens it (main window, permission 'folders')."""

    COLS = ("Naziv", "Folder", "Indeksira", "Glavni", "Stanje")

    def __init__(self, db, kind: str, user=None, parent=None, sharing=None):
        super().__init__(parent)
        self.db, self.kind, self.user, self.sharing = db, kind, user, sharing
        self.setWindowTitle(sources.TITLE[kind])
        self.resize(860, 380)
        self.reach: dict[int, bool] = {}
        self._pool = QThreadPool(self)
        self._sig = _ReachSignals()
        self._sig.done.connect(self._reached)
        lay = QVBoxLayout(self)
        info = QLabel(HELP[kind] + " Folderi koji se preklapaju (jedan u drugom, ili isti deljeni folder pod "
                                   "dva naziva) ne mogu da se dodaju.")
        info.setWordWrap(True)
        lay.addWidget(info)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setColumnHidden(3, kind != sources.PHOTOS)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.b_add = QPushButton("Dodaj…")
        self.b_rename = QPushButton("Preimenuj…")
        self.b_host = QPushButton("Računar…")
        self.b_host.setToolTip("Koji računar indeksira ovaj folder (npr. kada je dosadašnji isključen duže vreme)")
        self.b_main = QPushButton("Glavni folder")
        self.b_main.setToolTip("Aparat za makroskopiju snima nove fotografije u ovaj folder")
        self.b_main.setVisible(kind == sources.PHOTOS)
        self.b_up, self.b_down = QPushButton("Gore"), QPushButton("Dole")
        self.b_up.setToolTip("Isti fajl u dva foldera prikazuje se iz onog koji je više u spisku")
        self.b_remove = QPushButton("Ukloni…")
        self.b_add.clicked.connect(self.add)
        self.b_rename.clicked.connect(self.rename)
        self.b_host.clicked.connect(self.change_host)
        self.b_main.clicked.connect(self.make_main)
        self.b_up.clicked.connect(lambda: self.move(-1))
        self.b_down.clicked.connect(lambda: self.move(1))
        self.b_remove.clicked.connect(self.remove)
        for b in (self.b_add, self.b_rename, self.b_host, self.b_main, self.b_up, self.b_down):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.b_remove)
        lay.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Close).setText("Zatvori")
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.changed = False
        self.reload()

    # ------------------------------------------------------------ the list
    def folders(self) -> list:
        return sources.folders(self.db.conn, self.kind)

    def reload(self, check: bool = True) -> None:
        items = self.folders()
        sel = self.selected()
        self.table.setRowCount(len(items))
        for r, f in enumerate(items):
            state = self._state(f)
            cells = (f.name, f.path, f.indexer or "–", "da" if f.main else "", state[0])
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setData(Qt.UserRole, f.id)
                if c == 4 and state[1]:
                    theme.set_item_tone(it, state[1])
                self.table.setItem(r, c, it)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        if sel is not None:
            for r, f in enumerate(items):
                if f.id == sel.id:
                    self.table.selectRow(r)
        self._update_buttons()
        if check and items:
            self._pool.start(_ReachJob(items, self._sig))

    def _state(self, f) -> tuple[str, str | None]:
        """(text, theme colour) of the Stanje column."""
        if f.id in self.reach and not self.reach[f.id]:
            return sources.UNREACHABLE, "alarm"
        from .. import indexshare as X
        try:
            late = X.late(self.db, f)
        except Exception:
            late = None
        if late:
            return late, "warn"
        if f.id not in self.reach:
            return "proverava se…", None
        return "dostupan", "ok"

    def _reached(self, got: dict) -> None:
        self.reach.update(got)
        self.reload(check=False)

    def selected(self):
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        fid = self.table.item(rows[0].row(), 0).data(Qt.UserRole)
        return sources.get(self.db.conn, fid)

    def _update_buttons(self) -> None:
        f = self.selected()
        for b in (self.b_rename, self.b_host, self.b_up, self.b_down, self.b_remove):
            b.setEnabled(f is not None)
        self.b_main.setEnabled(f is not None and not f.main)

    def _done_change(self) -> None:
        self.changed = True
        try:
            sources.load(self.db.conn, getattr(self.parent(), "settings", None))
        except Exception:
            pass
        if self.sharing is not None:
            try:
                self.sharing.tick()
            except Exception:
                pass
        self.reload()

    # ------------------------------------------------------------ changes
    def add(self, values: tuple | None = None) -> bool:
        if values is None:
            legacy = ""
            if not self.folders():                    # v0.65's folder of this computer, offered once
                try:
                    legacy = self.parent().settings.value(sources.LEGACY_KEY[self.kind], "") or ""
                except Exception:
                    legacy = ""
            dlg = FolderEditDialog(self.kind, known_hosts(self.db.conn), self, path=legacy)
            if dlg.exec() != QDialog.Accepted:
                return False
            values = dlg.values()
        name, path, host = values
        try:
            sources.add(self.db.conn, self.kind, name, path, host, getattr(self.user, "username", None))
        except sources.FolderError as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
            return False
        self._done_change()
        return True

    def rename(self, name: str | None = None) -> None:
        f = self.selected()
        if f is None:
            return
        if name is None:
            name, ok = QInputDialog.getText(self, self.windowTitle(), "Novi naziv:", text=f.name)
            if not ok:
                return
        try:
            sources.rename(self.db.conn, f.id, name)
        except sources.FolderError as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
            return
        self._done_change()

    def change_host(self, host: str | None = None) -> None:
        f = self.selected()
        if f is None:
            return
        if host is None:
            hosts = known_hosts(self.db.conn)
            cur = hosts.index(f.indexer) if f.indexer in hosts else 0
            host, ok = QInputDialog.getItem(self, self.windowTitle(), f"Računar koji indeksira „{f.name}”:", hosts,
                                            cur, True)
            if not ok:
                return
        try:
            sources.set_indexer(self.db.conn, f.id, host)
        except sources.FolderError as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
            return
        self._done_change()

    def make_main(self) -> None:
        f = self.selected()
        if f is not None:
            sources.set_main(self.db.conn, f.id)
            self._done_change()

    def move(self, step: int) -> None:
        f = self.selected()
        if f is not None:
            sources.move(self.db.conn, f.id, step)
            self._done_change()

    def remove(self, ask: bool = True) -> None:
        f = self.selected()
        if f is None:
            return
        what = "fotografije" if self.kind == sources.PHOTOS else "preparati"
        if ask and QMessageBox.question(
                self, self.windowTitle(),
                f"Ukloniti folder „{f.name}” ({f.path}) iz spiska?\n\nNjegovi {what} se više neće prikazivati i "
                "niko ga neće indeksirati. Ništa se ne briše: ako se isti folder doda ponovo, vraća se sa svojim "
                "indeksom i svim odlukama.") != QMessageBox.Yes:
            return
        sources.remove(self.db.conn, f.id)
        self._done_change()
