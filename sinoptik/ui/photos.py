"""'Fotografije' tab: grossing photos of the open case, read from the share (v0.30).

The folder is listed and thumbnails are made in a background thread, so a slow share never freezes the window.
Double click opens the photo in the Windows viewer. Nothing is written to the share.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QImage, QImageReader, QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListView, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
                               QRadioButton, QStyle, QVBoxLayout, QWidget)

from .. import casenum
from .. import photos as P
from . import theme

THUMB = 160


def et_label(number: str) -> str:
    """Label of material shown in the linked regular case under its ex tempore number (v0.48)."""
    return f"Ex tempore {number}"


def also_numbers(case_number: str, also: str) -> list[str]:
    """Numbers of `also` (the ex tempore number of the linked case) that the case itself does not hold."""
    own = set(casenum.case_numbers(case_number))
    return [n for n in casenum.case_numbers(also) if n not in own]


class _Signals(QObject):
    listed = Signal(int, object, object)      # token, folder, [(Photo, label)] – label '' for the own number
    thumb = Signal(int, int, QImage)          # token, index, image


class _Job(QRunnable):
    def __init__(self, token: int, root: str, case_number: str, sig: _Signals, also: str = ""):
        super().__init__()
        self.token, self.root, self.case_number, self.sig, self.also = token, root, case_number, sig, also

    def run(self):
        folder, items = None, []
        seen = set()
        groups = [(n, "") for n in casenum.case_numbers(self.case_number) or [self.case_number]]  # v0.40: a range
        if self.also:                                     # v0.48: then the material of the ex tempore case
            label = et_label(casenum.first_key(self.also))
            groups += [(n, label) for n in also_numbers(self.case_number, self.also)]
        for n, label in groups:
            f, found = P.find_photos(self.root, n)
            folder = folder or f
            for ph in found:
                if ph.path not in seen:
                    seen.add(ph.path)
                    items.append((ph, label))
        self.sig.listed.emit(self.token, folder, items)
        for i, (ph, _label) in enumerate(items):
            if ph.video:
                continue
            r = QImageReader(str(ph.path))
            r.setAutoTransform(True)                  # EXIF orientation from the camera
            size = r.size()
            if size.isValid():
                r.setScaledSize(size.scaled(THUMB, THUMB, Qt.KeepAspectRatio))
            img = r.read()
            if not img.isNull():
                self.sig.thumb.emit(self.token, i, img)


def set_note(label: QLabel, text: str, warn: bool = False) -> None:
    label.setText(text)
    theme.set_tone(label, "alarm" if warn else None)
    label.setStyleSheet("font-size: 9pt;" if warn else "")
    label.setVisible(bool(text))


class PhotoPanel(QWidget):
    """Shows the photos for one case number. `count_changed(n)` lets the window update the tab title.
    The linked regular case of an ex tempore case also shows the photos filed under the ex tempore number,
    each labelled „Ex tempore nnnn/yy” (set_case(number, also=...)); its own photos come first."""
    count_changed = Signal(int)
    change_folder = Signal()
    add_photos = Signal()         # v0.63: „Dodaj fotografije ovom slučaju…” (the window opens the list)
    can_configure = True          # False: the signed-in user may not change the folder (administrator only)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.root: str | None = None
        self.case_number = ""
        self.also = ""                      # v0.48: the ex tempore number whose photos are shown too
        self.folder: Path | None = None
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
        self.open_btn = QPushButton("Otvori folder")
        self.open_btn.setToolTip("Otvara folder slučaja u Windows Exploreru")
        self.open_btn.clicked.connect(self.open_folder)
        self.reload_btn = QPushButton("Osveži")
        self.reload_btn.clicked.connect(self.reload)
        self.folder_btn = QPushButton("Folder fotografija…")
        self.folder_btn.setToolTip("Promena foldera odakle se čitaju fotografije")
        self.folder_btn.clicked.connect(self.change_folder.emit)
        self.add_btn = QPushButton("Dodaj fotografije ovom slučaju…")      # v0.63 (Bojan 29 Nov)
        self.add_btn.setToolTip("Fotografije sa makroskopije koje nemaju slučaj (ili im je samo predložen): "
                                "izaberite koje pripadaju ovom slučaju")
        self.add_btn.clicked.connect(self.add_photos.emit)
        self.add_btn.setEnabled(False)
        self.add_btn.hide()                     # shown by the window where the user may give photos to cases
        lay.addWidget(self.head)                # narrow left column: text on its own line, buttons below
        top = QHBoxLayout()
        top.addWidget(self.reload_btn)
        top.addWidget(self.folder_btn)
        top.addWidget(self.open_btn)
        top.addStretch(1)
        lay.addLayout(top)
        lay.addWidget(self.add_btn)
        self.view = QListWidget()
        self.view.setViewMode(QListView.IconMode)
        self.view.setResizeMode(QListView.Adjust)
        self.view.setMovement(QListView.Static)
        self.view.setIconSize(QSize(THUMB, THUMB))
        self.view.setGridSize(QSize(THUMB + 24, THUMB + 48))
        self.view.setWordWrap(True)
        self.view.setSpacing(4)
        self.view.itemActivated.connect(self._open_item)
        self.view.itemDoubleClicked.connect(self._open_item)
        lay.addWidget(self.view, 1)
        self.index_note = QLabel()                # v0.53: whose index this is and from when
        self.index_note.setWordWrap(True)
        self.index_note.setObjectName("hint")
        self.index_note.hide()
        lay.addWidget(self.index_note)
        self._placeholder = self.style().standardIcon(QStyle.SP_FileIcon)
        self._video = self.style().standardIcon(QStyle.SP_MediaPlay)
        self._show_state()

    # ---------------------------------------------------------------- public
    def set_index_note(self, text: str, warn: bool = False):
        """v0.53: 'Indeks: GROSSING-PC, 27.11. u 10:42' under the photos ('' hides it)."""
        set_note(self.index_note, text, warn)

    def set_root(self, root: str | None):
        self.root = root or None
        self.reload()

    def set_case(self, case_number: str, also: str = ""):
        """also: the ex tempore number of the linked case – its photos are shown too, labelled ('' = none)."""
        case_number, also = (case_number or "").strip(), (also or "").strip()
        if (case_number, also) != (self.case_number, self.also):
            self.case_number, self.also = case_number, also
            self.reload()
        from .. import casenum
        self.add_btn.setEnabled(casenum.check(self.case_number)[0] is not None)

    def reload(self):
        self._token += 1
        self.view.clear()
        self.folder = None
        self.open_btn.setEnabled(False)
        if not self.root:
            self._show_state("Folder makroskopskih fotografija nije podešen "
                             + ("(Podešavanja → Folder makroskopskih fotografija…)." if self.can_configure
                                else "– podešava ga administrator."))
            return
        if not self.case_number:
            self._show_state("Unesite broj slučaja.")
            return
        if not casenum.case_numbers(self.case_number):
            self._show_state(f"Broj slučaja „{self.case_number}” nije u obliku 1234/26 – fotografije se ne traže.")
            return
        self._show_state("Tražim fotografije…")
        also = self.also if also_numbers(self.case_number, self.also) else ""
        self._pool.start(_Job(self._token, self.root, self.case_number, self._sig, also))

    def open_folder(self):
        if self.folder is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder)))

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
            et = f" ni za ex tempore {casenum.first_key(self.also)}" if also_numbers(self.case_number, self.also) else ""
            self._show_state(f"Nema fotografija za {self.case_number}{et} ni u jednom folderu ispod {self.root} "
                             f"(traži se u svim podfolderima, po imenu slike ili foldera).")
            return
        for ph, label in items:
            li = QListWidgetItem(self._video if ph.video else self._placeholder,
                                 f"{label}\n{ph.caption}" if label else ph.caption)
            li.setData(Qt.UserRole, str(ph.path))
            li.setData(Qt.UserRole + 1, label)
            li.setToolTip((f"{label}\n" if label else "") + f"{ph.path}\n{ph.taken}")
            self.view.addItem(li)
        more = " (prikazano prvih %d)" % P.MAX_FILES if len(items) >= P.MAX_FILES else ""
        elsewhere = sum(1 for ph, _ in items if Path(folder) not in ph.path.parents)
        where = f"u folderu {folder}" + (f" i još {elsewhere} na drugim mestima" if elsewhere else "")
        et = sum(1 for _, label in items if label)
        et_note = f", od toga {et} iz ex tempore {casenum.first_key(self.also)}" if et else ""
        self._show_state(f"{len(items)} {where}{et_note}{more}" if items else f"Folder {folder} je prazan.",
                         len(items))

    def _on_thumb(self, token, i, img):
        if token == self._token and i < self.view.count():
            self.view.item(i).setIcon(QIcon(QPixmap.fromImage(img)))

    def _open_item(self, li):
        QDesktopServices.openUrl(QUrl.fromLocalFile(li.data(Qt.UserRole)))


class PhotoFolderDialog(QDialog):
    """Where photos are read from: one folder for all computers (shared database, administrator) or a
    different folder only on this computer (e.g. another share, a test folder, a drive letter)."""

    TITLE = "Folder makroskopskih fotografija"
    PLACEHOLDER = r"\\SERVER\Makroskopija"
    LAYOUT = ("Izaberite glavni folder (ne folder jedne godine): indeksiraju se svi podfolderi do dna, bilo kako "
              "da se zovu, a slika pripada slučaju po broju u svom imenu ili u imenu foldera "
              "(npr. <code>1234-26</code>, <code>dojka 1234-26</code>, <code>1234-1236-26</code>). "
              "Program samo čita fotografije.")

    def __init__(self, shared: str | None, local: str | None, can_shared: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.TITLE)
        self.shared, self.local = shared or "", local or ""
        lay = QVBoxLayout(self)
        info = QLabel(f"Zajednički folder (svi računari): <b>{self.shared or 'nije podešen'}</b><br>"
                      f"Samo ovaj računar: <b>{self.local or '–'}</b><br>" + self.LAYOUT)
        info.setWordWrap(True)
        lay.addWidget(info)
        form = QFormLayout()
        self.path = QLineEdit(self.local or self.shared)
        self.path.setPlaceholderText(self.PLACEHOLDER)
        browse = QPushButton("Izaberi…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.path, 1)
        row.addWidget(browse)
        form.addRow("Folder:", row)
        lay.addLayout(form)
        self.r_shared = QRadioButton("Za sve računare (čuva se u zajedničkoj bazi)")
        self.r_local = QRadioButton("Samo za ovaj računar")
        self.r_shared.setEnabled(can_shared)
        if not can_shared:
            self.r_shared.setToolTip("Zajednički folder menja administrator.")
        (self.r_shared if can_shared and not self.local else self.r_local).setChecked(True)
        lay.addWidget(self.r_shared)
        lay.addWidget(self.r_local)
        self.reset_btn = QPushButton("Ukloni podešavanje za ovaj računar (koristi zajednički folder)")
        self.reset_btn.setEnabled(bool(self.local))
        self.reset_btn.clicked.connect(self._reset_local)
        lay.addWidget(self.reset_btn)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.result_scope: str | None = None        # "shared" | "local" | "reset"
        self.result_path: str | None = None

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, self.TITLE, self.path.text() or "")
        if d:
            self.path.setText(str(Path(d)))

    def _reset_local(self):
        self.result_scope, self.result_path = "reset", None
        self.accept()

    def _ok(self):
        path = self.path.text().strip()
        if not path:
            QMessageBox.warning(self, self.windowTitle(), "Unesite folder.")
            return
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
                path = str(year)
                self.path.setText(path)
        err = P.check_root(path)
        if err and QMessageBox.question(self, self.windowTitle(),
                                        f"{err}\nSačuvati ipak (npr. server trenutno nije uključen)?") != QMessageBox.Yes:
            return
        shared = self.r_shared.isChecked()
        if shared and len(path) > 1 and path[1] == ":" and QMessageBox.question(
                self, self.windowTitle(),
                f"{path} je lokalni ili mapirani disk. Ostali računari ga možda ne vide pod istim slovom.\n"
                f"Bolje je pun mrežni naziv ({self.PLACEHOLDER}). Sačuvati ipak?") != QMessageBox.Yes:
            return
        self.result_scope, self.result_path = ("shared" if shared else "local"), str(Path(path))
        self.accept()
