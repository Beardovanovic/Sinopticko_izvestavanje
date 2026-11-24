"""'Preparati' panel: scanned slides (3DHISTECH, DICOM) of the open case (v0.31).

Which slide belongs to which case comes from the slide index in the shared database (slides.py): the printed
number on the label is read in the background (ocr.py), unread slides are assigned by hand in
"Nerazvrstani preparati". The thumbnail is the label image itself, so the number on the glass is visible and
a wrong match is easy to spot. Double click opens the slide in 3DHISTECH SlideViewer. Nothing is written to the
scanner folder; thumbnails are kept only on this computer.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from PySide6.QtCore import (QObject, QProcess, QRunnable, QSize, QStandardPaths, Qt, QThreadPool, QUrl,
                            Signal)
from PySide6.QtGui import QDesktopServices, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QListView, QListWidget, QListWidgetItem, QMenu, QMessageBox,
                               QPushButton, QSpinBox, QStyle, QVBoxLayout, QWidget)

from .. import ocr
from .. import slides as S
from .photos import PhotoFolderDialog

THUMB_W, THUMB_H = 200, 150         # labels are 4:3


def default_cache_dir() -> Path:
    base = QStandardPaths.writableLocation(QStandardPaths.CacheLocation) or str(Path.home() / ".sinoptik")
    return Path(base) / "preparati"


def label_thumbnail(slide_dir: Path, cache: Path | None) -> QImage:
    """Label image scaled to THUMB_W × THUMB_H, cached on this computer (key: folder name, never changes)."""
    cached = cache / (hashlib.sha1(slide_dir.name.encode("utf-8")).hexdigest() + ".jpg") if cache else None
    if cached is not None and cached.is_file():
        img = QImage(str(cached))
        if not img.isNull():
            return img
    try:
        data = S.read_image(slide_dir, "LABEL")
    except (OSError, S.SlideFormatError):
        data = None
    img = QImage.fromData(data, "JPG") if data else QImage()
    if img.isNull():
        return img
    img = img.scaled(THUMB_W, THUMB_H, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    if cached is not None:
        try:
            cached.parent.mkdir(parents=True, exist_ok=True)
            img.save(str(cached), "JPG", 90)
        except OSError:
            pass
    return img


class _ThumbSignals(QObject):
    thumb = Signal(int, int, QImage)          # token, index, image


class _ThumbJob(QRunnable):
    def __init__(self, token, dirs, cache, sig):
        super().__init__()
        self.token, self.dirs, self.cache, self.sig = token, dirs, cache, sig

    def run(self):
        for i, d in enumerate(self.dirs):
            if d is None:
                continue
            img = label_thumbnail(d, self.cache)
            if not img.isNull():
                self.sig.thumb.emit(self.token, i, img)


def open_in_viewer(parent, slide_dir: Path, configured: str | None) -> bool:
    """Opens the slide folder in SlideViewer; without SlideViewer, in Windows Explorer."""
    exe = S.find_slideviewer(configured)
    if exe is not None:
        ok = QProcess.startDetached(str(exe), [str(slide_dir)])
        if (ok[0] if isinstance(ok, tuple) else ok):
            return True
    if QDesktopServices.openUrl(QUrl.fromLocalFile(str(slide_dir))):
        return True
    QMessageBox.warning(parent, "Preparati", "SlideViewer nije pronađen.\n"
                        "Podešavanja → Program za preparate (SlideViewer)…")
    return False


class _ThumbList(QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setViewMode(QListView.IconMode)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setIconSize(QSize(THUMB_W, THUMB_H))
        self.setGridSize(QSize(THUMB_W + 16, THUMB_H + 44))
        self.setWordWrap(True)
        self.setSpacing(4)


class SlidePanel(QWidget):
    """Slides of one case from the index. `count_changed(n)` updates the title; `unassigned()` opens the list
    of slides without a case; `changed()` is emitted after a slide was re-assigned here."""
    count_changed = Signal(int)
    change_folder = Signal()
    show_unassigned = Signal()
    reassign = Signal(str)                    # folder name

    def __init__(self, parent=None, cache_dir: Path | None = None):
        super().__init__(parent)
        self.index: S.SlideIndex | None = None
        self.root: str | None = None
        self.viewer: str | None = None
        self.case_number = ""
        self.cache_dir = cache_dir if cache_dir is not None else default_cache_dir()
        self._token = 0
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._sig = _ThumbSignals(self)
        self._sig.thumb.connect(self._on_thumb)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.head = QLabel()
        self.head.setWordWrap(True)
        self.unassigned_btn = QPushButton("Nerazvrstani…")
        self.unassigned_btn.setToolTip("Preparati čiji broj nije pročitan sa nalepnice – dodela slučaju")
        self.unassigned_btn.clicked.connect(self.show_unassigned.emit)
        self.reload_btn = QPushButton("Osveži")
        self.reload_btn.clicked.connect(self.reload)
        self.folder_btn = QPushButton("Folder…")
        self.folder_btn.setToolTip("Folder skenera sa preparatima")
        self.folder_btn.clicked.connect(self.change_folder.emit)
        top = QHBoxLayout()
        top.addWidget(self.head, 1)
        top.addWidget(self.unassigned_btn)
        top.addWidget(self.reload_btn)
        top.addWidget(self.folder_btn)
        lay.addLayout(top)
        self.view = _ThumbList()
        self.view.itemActivated.connect(self._open_item)
        self.view.itemDoubleClicked.connect(self._open_item)
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu)
        lay.addWidget(self.view, 1)
        self._placeholder = self.style().standardIcon(QStyle.SP_FileIcon)
        self.reload()

    def set_source(self, index: S.SlideIndex | None, root: str | None):
        self.index, self.root = index, root or None
        self.reload()

    def set_case(self, case_number: str):
        case_number = (case_number or "").strip()
        if case_number != self.case_number:
            self.case_number = case_number
            self.reload()

    def reload(self):
        self._token += 1
        self.view.clear()
        if not self.root:
            self._state("Folder skeniranih preparata nije podešen (Podešavanja → Folder skeniranih preparata…).")
            return
        if self.index is None:
            self._state("")
            return
        if not self.case_number:
            self._state("Unesite broj slučaja.")
            return
        if S.normalise_case(self.case_number) is None:
            self._state(f"Broj slučaja „{self.case_number}” nije u obliku 1234/26.")
            return
        slides = S.attach_paths(self.index.for_case(self.case_number), self.root)
        for sl in slides:
            li = QListWidgetItem(self._placeholder, sl.caption)
            li.setData(Qt.UserRole, sl.folder)
            how = "dodeljen ručno" if sl.source == "manual" else "broj pročitan sa nalepnice"
            li.setToolTip(f"{sl.folder}\n{how}\nDvoklik: otvara u SlideViewer-u · desni klik: drugi slučaj")
            self.view.addItem(li)
        self._state(f"{len(slides)} za slučaj {S.normalise_case(self.case_number)}" if slides else
                    "Nema skeniranih preparata za ovaj slučaj (još nisu skenirani ili su među nerazvrstanim).",
                    len(slides))
        if slides:
            self._pool.start(_ThumbJob(self._token, [s.path for s in slides], self.cache_dir, self._sig))

    def _state(self, text, n=0):
        self.head.setText(text)
        self.count_changed.emit(n)

    def _on_thumb(self, token, i, img):
        if token == self._token and i < self.view.count():
            self.view.item(i).setIcon(QIcon(QPixmap.fromImage(img)))

    def _open_item(self, li):
        if self.root:
            open_in_viewer(self, Path(self.root) / li.data(Qt.UserRole), self.viewer)

    def _menu(self, pos):
        li = self.view.itemAt(pos)
        if li is None:
            return
        m = QMenu(self)
        m.addAction("Otvori u SlideViewer-u", lambda: self._open_item(li))
        m.addAction("Dodeli drugom slučaju…", lambda: self.reassign.emit(li.data(Qt.UserRole)))
        m.exec(self.view.viewport().mapToGlobal(pos))


class UnassignedDialog(QDialog):
    """Slides whose label could not be read. Select one or more neighbouring slides (one case usually comes
    out of the scanner in a row), type the case number and assign them."""

    def __init__(self, index: S.SlideIndex, root: str, viewer: str | None, user: str | None = None,
                 cache_dir: Path | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Nerazvrstani preparati")
        self.resize(900, 640)
        self.index, self.root, self.viewer, self.user = index, root, viewer, user
        self.cache_dir = cache_dir if cache_dir is not None else default_cache_dir()
        self._token = 0
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._sig = _ThumbSignals(self)
        self._sig.thumb.connect(self._on_thumb)
        lay = QVBoxLayout(self)
        self.info = QLabel()
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        self.view = _ThumbList()
        self.view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.view.itemDoubleClicked.connect(
            lambda li: open_in_viewer(self, Path(self.root) / li.data(Qt.UserRole), self.viewer))
        lay.addWidget(self.view, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("Broj slučaja:"))
        self.case = QLineEdit(placeholderText="npr. 10741/26")
        row.addWidget(self.case)
        row.addWidget(QLabel("Prva kaseta:"))
        self.cassette = QSpinBox()
        self.cassette.setRange(0, 999999)
        self.cassette.setSpecialValueText("–")
        self.cassette.setToolTip("Za više izabranih preparata kasete se broje redom (1, 2, 3 …); – = bez kasete")
        row.addWidget(self.cassette)
        self.assign_btn = QPushButton("Dodeli izabrane")
        self.assign_btn.clicked.connect(self.assign_selected)
        row.addWidget(self.assign_btn)
        lay.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.reload()

    def reload(self):
        self._token += 1
        self.view.clear()
        slides = S.attach_paths(self.index.unassigned(), self.root)
        slides.reverse()                                      # newest first
        for sl in slides:
            li = QListWidgetItem(self.style().standardIcon(QStyle.SP_FileIcon), sl.caption)
            li.setData(Qt.UserRole, sl.folder)
            li.setToolTip(sl.folder)
            self.view.addItem(li)
        self.info.setText(f"{len(slides)} preparata bez broja slučaja. Izaberite jedan ili više (Shift/Ctrl), "
                          "upišite broj slučaja i kliknite „Dodeli izabrane”. Dvoklik otvara preparat."
                          if slides else "Svi preparati su razvrstani.")
        if slides:
            self._pool.start(_ThumbJob(self._token, [s.path for s in slides], self.cache_dir, self._sig))

    def _on_thumb(self, token, i, img):
        if token == self._token and i < self.view.count():
            self.view.item(i).setIcon(QIcon(QPixmap.fromImage(img)))

    def assign_selected(self) -> int:
        items = sorted(self.view.selectedItems(), key=lambda li: li.data(Qt.UserRole))   # scan order
        if not items:
            QMessageBox.information(self, self.windowTitle(), "Izaberite bar jedan preparat.")
            return 0
        case = S.normalise_case(self.case.text())
        if case is None:
            QMessageBox.warning(self, self.windowTitle(), "Broj slučaja treba da bude u obliku 10741/26.")
            return 0
        first = self.cassette.value() or None
        for i, li in enumerate(items):
            self.index.assign(li.data(Qt.UserRole), case, first + i if first else None, self.user)
        self.reload()
        return len(items)


def ask_reassign(parent, index: S.SlideIndex, folder: str, user: str | None = None) -> bool:
    text, ok = QInputDialog.getText(parent, "Dodela preparata", f"{folder}\nBroj slučaja (prazno = nerazvrstan):")
    if not ok:
        return False
    text = text.strip()
    if text and S.normalise_case(text) is None:
        QMessageBox.warning(parent, "Dodela preparata", "Broj slučaja treba da bude u obliku 10741/26.")
        return False
    index.assign(folder, text or None, None, user)
    return True


class _IndexSignals(QObject):
    found = Signal(str, object, object, str)      # folder, case, cassette, ocr text
    done = Signal(int, str)                       # count, error ('' = ok)


class IndexJob(QRunnable):
    """Reads labels of slides not yet in the index; the main thread writes the results (one DB connection)."""

    def __init__(self, root: str, known: set[str], sig: _IndexSignals, limit: int = 200):
        super().__init__()
        self.root, self.known, self.sig, self.limit = root, known, sig, limit

    def run(self):
        try:
            todo = [p for p in reversed(S.list_slide_folders(self.root)) if p.name not in self.known]
        except OSError as e:
            self.sig.done.emit(0, str(e))
            return
        n = 0
        for p in todo[:self.limit]:
            try:
                label = S.read_image(p, "LABEL")
            except (OSError, S.SlideFormatError):
                label = None
            lines = ocr.read_lines(label) if label else []
            case, cassette = S.parse_label_text(lines)
            self.sig.found.emit(p.name, case, cassette, "\n".join(lines))
            n += 1
        self.sig.done.emit(n, "")


class SlideFolderDialog(PhotoFolderDialog):
    TITLE = "Folder skeniranih preparata"
    PLACEHOLDER = r"\\SKENER\DICOM\Root directory"
    LAYOUT = ("Folder skenera u kome je po jedan folder za svaki preparat "
              "(<code>slide-2026-11-04T07-06-34-R1-S1</code>). Program samo čita preparate.")
