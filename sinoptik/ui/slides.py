"""'Preparati' panel: scanned slides (3DHISTECH .mrxs) of the open case, read from the share (v0.31).

The thumbnail is the slide's label image (the case number written or printed on the glass) beside the macro
image of the tissue, so the number can be read even at thumbnail size. Listing and thumbnails run in a
background thread; thumbnails are kept on this computer, so a case opens at once the second time.
Double click opens the slide in 3DHISTECH SlideViewer. Nothing is written to the share.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import (QObject, QProcess, QRunnable, QSize, QStandardPaths, Qt, QThreadPool, QUrl,
                            Signal)
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem, QMessageBox,
                               QPushButton, QStyle, QVBoxLayout, QWidget)

from .. import slides as S
from .photos import PhotoFolderDialog

THUMB_H = 120          # label and macro side by side, scaled to this height
THUMB_W = 240


def default_cache_dir() -> Path:
    base = QStandardPaths.writableLocation(QStandardPaths.CacheLocation) or str(Path.home() / ".sinoptik")
    return Path(base) / "preparati"


def _scaled(img: QImage, h: int) -> QImage:
    return img.scaledToHeight(h, Qt.SmoothTransformation) if not img.isNull() else img


def make_thumbnail(slide: S.Slide) -> QImage:
    """Label (left) + macro (right) at THUMB_H; whichever exists. Null image when the slide has neither."""
    parts = []
    for which in (S.LABEL, S.MACRO):
        try:
            data = S.read_associated(slide.path, which)
        except (OSError, S.SlideFormatError, ValueError):
            data = None
        if data:
            img = QImage.fromData(data, "JPG")
            if not img.isNull():
                parts.append(_scaled(img, THUMB_H))
    if not parts:
        try:
            data = S.read_associated(slide.path, S.PREVIEW)
        except (OSError, S.SlideFormatError, ValueError):
            data = None
        img = QImage.fromData(data, "JPG") if data else QImage()
        return _scaled(img, THUMB_H)
    w = sum(p.width() for p in parts) + 3 * (len(parts) - 1)
    out = QImage(w, THUMB_H, QImage.Format_RGB32)
    out.fill(QColor("white"))
    pt = QPainter(out)
    x = 0
    for p in parts:
        pt.drawImage(x, 0, p)
        x += p.width() + 3
    pt.end()
    if out.width() > THUMB_W * 2:
        out = out.scaledToWidth(THUMB_W * 2, Qt.SmoothTransformation)
    return out


class _Signals(QObject):
    listed = Signal(int, object, object)      # token, folder, [Slide]
    thumb = Signal(int, int, QImage)          # token, index, image


class _Job(QRunnable):
    def __init__(self, token: int, root: str, case_number: str, cache: Path | None, sig: _Signals):
        super().__init__()
        self.token, self.root, self.case_number, self.cache, self.sig = token, root, case_number, cache, sig

    def run(self):
        folder, items = S.find_slides(self.root, self.case_number)
        self.sig.listed.emit(self.token, folder, items)
        for i, sl in enumerate(items):
            img = QImage()
            cached = self.cache / f"{S.cache_key(sl)}.png" if self.cache else None
            if cached is not None and cached.is_file():
                img = QImage(str(cached))
            if img.isNull():
                img = make_thumbnail(sl)
                if not img.isNull() and cached is not None:
                    try:
                        cached.parent.mkdir(parents=True, exist_ok=True)
                        img.save(str(cached), "PNG")
                    except OSError:
                        pass
            if not img.isNull():
                self.sig.thumb.emit(self.token, i, img)


class SlidePanel(QWidget):
    """Shows the scanned slides for one case number. `count_changed(n)` lets the window update the title."""
    count_changed = Signal(int)
    change_folder = Signal()

    def __init__(self, parent=None, cache_dir: Path | None = None):
        super().__init__(parent)
        self.root: str | None = None
        self.viewer: str | None = None          # configured SlideViewer.exe on this computer (or None = find it)
        self.case_number = ""
        self.folder: Path | None = None
        self.cache_dir = cache_dir if cache_dir is not None else default_cache_dir()
        self._token = 0
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._sig = _Signals(self)
        self._sig.listed.connect(self._on_listed)
        self._sig.thumb.connect(self._on_thumb)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.head = QLabel()
        self.head.setWordWrap(True)
        self.head.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.reload_btn = QPushButton("Osveži")
        self.reload_btn.clicked.connect(self.reload)
        self.folder_btn = QPushButton("Folder preparata…")
        self.folder_btn.setToolTip("Promena foldera odakle se čitaju skenirani preparati")
        self.folder_btn.clicked.connect(self.change_folder.emit)
        self.open_btn = QPushButton("Otvori folder")
        self.open_btn.setToolTip("Otvara folder slučaja u Windows Exploreru")
        self.open_btn.clicked.connect(self.open_folder)
        top = QHBoxLayout()
        top.addWidget(self.head, 1)
        top.addWidget(self.reload_btn)
        top.addWidget(self.folder_btn)
        top.addWidget(self.open_btn)
        lay.addLayout(top)
        self.view = QListWidget()
        self.view.setViewMode(QListView.IconMode)
        self.view.setResizeMode(QListView.Adjust)
        self.view.setMovement(QListView.Static)
        self.view.setIconSize(QSize(THUMB_W, THUMB_H))
        self.view.setGridSize(QSize(THUMB_W + 16, THUMB_H + 48))
        self.view.setWordWrap(True)
        self.view.setSpacing(4)
        self.view.itemActivated.connect(self._open_item)
        self.view.itemDoubleClicked.connect(self._open_item)
        lay.addWidget(self.view, 1)
        self._placeholder = self.style().standardIcon(QStyle.SP_FileIcon)
        self._show_state()

    # ---------------------------------------------------------------- public
    def set_root(self, root: str | None):
        self.root = root or None
        self.reload()

    def set_case(self, case_number: str):
        case_number = (case_number or "").strip()
        if case_number != self.case_number:
            self.case_number = case_number
            self.reload()

    def reload(self):
        self._token += 1
        self.view.clear()
        self.folder = None
        self.open_btn.setEnabled(False)
        if not self.root:
            self._show_state("Folder skeniranih preparata nije podešen "
                             "(Podešavanja → Folder skeniranih preparata…).")
            return
        if not self.case_number:
            self._show_state("Unesite broj slučaja.")
            return
        if S.parse_case_number(self.case_number) is None:
            self._show_state(f"Broj slučaja „{self.case_number}” nije u obliku 1234/26 – preparati se ne traže.")
            return
        self._show_state("Tražim preparate…")
        self._pool.start(_Job(self._token, self.root, self.case_number, self.cache_dir, self._sig))

    def open_folder(self):
        if self.folder is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder)))

    def open_slide(self, path: str) -> bool:
        """Opens the slide in SlideViewer; without it, in the program Windows has for .mrxs."""
        exe = S.find_slideviewer(self.viewer)
        if exe is not None:
            ok = QProcess.startDetached(str(exe), [str(Path(path))])
            ok = ok[0] if isinstance(ok, tuple) else ok
            if ok:
                return True
        if QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            return True
        QMessageBox.warning(self, "Preparati",
                            "SlideViewer nije pronađen, a Windows nema program za .mrxs.\n"
                            "Podešavanja → Program za preparate (SlideViewer)…")
        return False

    # ---------------------------------------------------------------- internals
    def _show_state(self, text: str = "", n: int = 0):
        self.head.setText(text)
        self.count_changed.emit(n)

    def _on_listed(self, token, folder, items):
        if token != self._token:
            return
        self.folder = folder
        self.open_btn.setEnabled(folder is not None)
        if folder is None:
            expected = S.candidate_folders(self.root, self.case_number)
            self._show_state(f"Nema skeniranih preparata – folder {expected[0] if expected else ''} ne postoji.")
            return
        for sl in items:
            li = QListWidgetItem(self._placeholder, sl.caption)
            li.setData(Qt.UserRole, str(sl.path))
            li.setToolTip(f"{sl.path.name}\nSkenirano: {sl.scanned}\nDvoklik: otvara u SlideViewer-u")
            self.view.addItem(li)
        more = " (prikazano prvih %d)" % S.MAX_FILES if len(items) >= S.MAX_FILES else ""
        self._show_state(f"{len(items)} u folderu {folder}{more}" if items else
                         f"U folderu {folder} nema .mrxs preparata.", len(items))

    def _on_thumb(self, token, i, img):
        if token == self._token and i < self.view.count():
            self.view.item(i).setIcon(QIcon(QPixmap.fromImage(img)))

    def _open_item(self, li):
        self.open_slide(li.data(Qt.UserRole))


class SlideFolderDialog(PhotoFolderDialog):
    TITLE = "Folder skeniranih preparata"
    PLACEHOLDER = r"\\SERVER\Preparati"
    LAYOUT = ("Raspored: <code>&lt;folder&gt;\\2026\\1234-26\\1234-26_A1_HE.mrxs</code> "
              "(uz folder 1234-26_A1_HE sa podacima). Program samo čita preparate.")
