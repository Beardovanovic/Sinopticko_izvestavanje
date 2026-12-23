"""'Preparati' panel: scanned slides (3DHISTECH, DICOM or .mrxs) of the open case (v0.31).

Which slide belongs to which case comes from the slide index in the shared database (slides.py): the printed
number on the label is read in the background (ocr.py), unread slides are assigned by hand in
"Nerazvrstani preparati". The thumbnail is the label (number on the glass readable, so a wrong match is easy
to spot) above the processed scan of the tissue. Double click opens the slide in 3DHISTECH SlideViewer. Nothing is written to the
scanner folder; thumbnails are kept only on this computer.
"""
from __future__ import annotations

import hashlib
import time
from pathlib import Path

from PySide6.QtCore import (QObject, QProcess, QRunnable, QSize, QStandardPaths, Qt, QThreadPool, QUrl,
                            Signal)
from PySide6.QtGui import QDesktopServices, QIcon, QImage, QKeySequence, QPainter, QPixmap, QShortcut, QTransform
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFormLayout, QGraphicsPixmapItem,
                               QGraphicsScene, QGraphicsView, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListView, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton,
                               QSplitter, QStyle, QTabWidget, QVBoxLayout, QWidget)

from .. import background, casenum, errorhook, ocr, opening
from .. import slides as S
from . import theme
from .photos import also_numbers, et_label

THUMB_W, THUMB_H = 96, 264          # the whole glass stands upright (about 1 : 2,8), label readable
BIG_THUMB_W, BIG_THUMB_H = 140, 385  # unassigned list: the label must be readable by eye


def default_cache_dir() -> Path:
    base = QStandardPaths.writableLocation(QStandardPaths.CacheLocation) or str(Path.home() / ".sinoptik")
    return Path(base) / "preparati"


THUMB_SCAN_SIDE = 1600              # thumbnails use a small pyramid level (a few tiles)


def _tissue_box(img: QImage) -> "QRect":
    """Bounding box of what is not white/empty in the scan, so the tissue fills the thumbnail."""
    from PySide6.QtCore import QRect
    small = img.scaled(min(img.width(), 160), min(img.height(), 400), Qt.KeepAspectRatio, Qt.FastTransformation)
    sx, sy = img.width() / small.width(), img.height() / small.height()
    xs, ys = [], []
    for y in range(small.height()):
        for x in range(small.width()):
            c = small.pixelColor(x, y)
            if min(c.red(), c.green(), c.blue()) < 215:
                xs.append(x)
                ys.append(y)
    if len(xs) < 4:
        return img.rect()
    pad = 3
    x0, x1 = max(min(xs) - pad, 0), min(max(xs) + pad + 1, small.width())
    y0, y1 = max(min(ys) - pad, 0), min(max(ys) + pad + 1, small.height())
    return QRect(int(x0 * sx), int(y0 * sy), int((x1 - x0) * sx), int((y1 - y0) * sy))


def _read_jpeg(slide_dir: Path, kind: str) -> QImage:
    try:
        data = S.read_image(slide_dir, kind)
    except (OSError, S.SlideFormatError):
        data = None
    return QImage.fromData(data, "JPG") if data else QImage()


def slide_thumbnail(slide_dir: Path, cache: Path | None, turned: bool = False,
                    size: tuple[int, int] = (THUMB_W, THUMB_H)) -> QImage:
    """Upright thumbnail: the label on top (case number readable) and under it the processed scan of the
    tissue (the stitched slide as SlideViewer shows it, cropped to the tissue). Without a scan level the
    scanner's photo of the whole glass is used. Turned by 180° when the scanner stored the slide upside
    down; cached on this computer (key: slide path, rotation and size)."""
    key = f"{slide_dir}|label+scan|{180 if turned else 0}|{size[0]}x{size[1]}"
    cached = cache / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".jpg") if cache else None
    if cached is not None and cached.is_file():
        img = QImage(str(cached))
        if not img.isNull():
            return img
    w, h = size
    label = _read_jpeg(slide_dir, "LABEL")
    scan, _ = scan_image(slide_dir, THUMB_SCAN_SIDE)
    if scan.isNull():                                 # no small level (or its file missing): the preview's level
        scan, _ = scan_image(slide_dir)
    rot = QTransform().rotate(180)
    if not scan.isNull():
        if turned:
            scan = scan.transformed(rot)
        scan = scan.copy(_tissue_box(scan))
        out = QImage(w, h, QImage.Format_RGB888)
        out.fill(Qt.white)                        # paper: the slide image itself, the same in both looks
        p = QPainter(out)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        top = 0
        if not label.isNull():
            if turned:
                label = label.transformed(rot)
            lab = label.scaled(w, h // 3, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            p.drawImage((w - lab.width()) // 2, 0, lab)
            top = lab.height() + 3
        tis = scan.scaled(w, h - top, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        p.drawImage((w - tis.width()) // 2, top + (h - top - tis.height()) // 2, tis)
        p.end()
        img = out
    else:
        img = _read_jpeg(slide_dir, "WHOLE")
        if img.isNull():
            img = label
        if img.isNull():
            return img
        img = img.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if turned:
            img = img.transformed(rot)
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
    def __init__(self, token, slides, cache, sig, size=(THUMB_W, THUMB_H)):
        super().__init__()
        self.token, self.cache, self.sig, self.size = token, cache, sig, size
        self.slides = [S.Slide(s.folder, s.path, s.scanned, s.case_number, s.code, s.source, s.rotated)
                       for s in slides]

    def run(self):
        for i, sl in enumerate(self.slides):
            if sl.path is None:
                continue
            try:                                  # C61: a damaged slide has no thumbnail; the others still come
                img = slide_thumbnail(sl.path, self.cache, S.shown_turned(sl), self.size)
            except Exception as e:                # noqa: BLE001 - logged, never into the error box of the pool
                errorhook.log_exception(e, "sličica preparata")
                continue
            if not img.isNull():
                self.sig.thumb.emit(self.token, i, img)


_OPENED = opening.RecentOpens()       # v0.66.3: one double click used to start SlideViewer twice


def open_in_viewer(parent, slide_dir: Path, configured: str | None) -> bool:
    """Opens the slide (the .mrxs file, or the DICOM slide folder) in SlideViewer; without SlideViewer, the
    folder in Windows Explorer. The same slide asked for again within opening.GUARD_SECONDS is not started a
    second time; the time from the click to SlideViewer's start goes to the log (opening.py)."""
    start = time.perf_counter()
    if not _OPENED.first(slide_dir):
        opening.log(f"SlideViewer: {Path(slide_dir).name} – ponovljen zahtev u {opening.GUARD_SECONDS:g} s, "
                    "nije pokrenut drugi put")
        return True
    exe = S.find_slideviewer(configured)
    if exe is not None:
        target = S.viewer_target(slide_dir)
        ok = QProcess.startDetached(str(exe), [str(target)])
        if (ok[0] if isinstance(ok, tuple) else ok):
            opening.log(f"SlideViewer: {target.name} pokrenut za {opening.ms_since(start)} ms od klika")
            return True
    if QDesktopServices.openUrl(QUrl.fromLocalFile(str(slide_dir))):
        return True
    QMessageBox.warning(parent, "Preparati", "SlideViewer nije pronađen.\n"
                        "Podešavanja → Program za preparate (SlideViewer)…")
    return False


class _ThumbList(QListWidget):
    def __init__(self, parent=None, size=(THUMB_W, THUMB_H)):
        super().__init__(parent)
        self.thumb_size = size
        self.setViewMode(QListView.IconMode)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setIconSize(QSize(*size))
        self.setGridSize(QSize(max(size[0] + 40, 136), size[1] + 44))
        self.setWordWrap(True)
        self.setSpacing(4)


class SlidePanel(QWidget):
    """Slides of one case from the index. `count_changed(n)` updates the title; `unassigned()` opens the list
    of slides without a case; `changed()` is emitted after a slide was re-assigned here.
    The linked regular case of an ex tempore case also shows the slides indexed under the ex tempore number
    (EXTn and the rest), each labelled „Ex tempore nnnn/yy” (set_case(number, also=...)), after its own."""
    count_changed = Signal(int)
    change_folder = Signal()
    show_unassigned = Signal()
    show_check = Signal()                     # v0.60: the slides marked za proveru
    can_configure = True          # False: the signed-in user may not change the folder (administrator only)
    reassign = Signal(str)                    # folder name
    gross_answers = None          # I2: callable -> the open case's answers (Makroskopski opis), set by the main window

    def __init__(self, parent=None, cache_dir: Path | None = None):
        super().__init__(parent)
        self.index: S.SlideIndex | None = None
        self.root: str | None = None
        self.viewer: str | None = None
        self.case_number = ""
        self.also = ""                      # v0.48: the ex tempore number whose slides are shown too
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
        self.check_btn = QPushButton("Za proveru…")       # v0.60: shown only when there are such slides
        self.check_btn.setToolTip("Preparati dodeljeni slučaju po većini čitanja, a jedan program je pročitao "
                                  "drugi broj – potvrda ili premeštanje")
        self.check_btn.clicked.connect(self.show_check.emit)
        self.check_btn.hide()
        self.reload_btn = QPushButton("Osveži")
        self.reload_btn.clicked.connect(self.reload)
        self.folder_btn = QPushButton("Folder…")
        self.folder_btn.setToolTip("Folderi preparata (Administrator)")
        self.folder_btn.clicked.connect(self.change_folder.emit)
        top = QHBoxLayout()
        top.addWidget(self.head, 1)
        top.addWidget(self.unassigned_btn)
        top.addWidget(self.check_btn)
        top.addWidget(self.reload_btn)
        top.addWidget(self.folder_btn)
        lay.addLayout(top)
        self.gap = QLabel()                       # v0.41: slides of the case that are not there
        self.gap.setWordWrap(True)
        theme.set_tone(self.gap, "alarm")
        self.gap.setStyleSheet("font-weight: bold;")
        self.gap.hide()
        lay.addWidget(self.gap)
        self.view = _ThumbList()
        self.view.itemActivated.connect(self._open_item)     # a double click sends this too (only once: v0.66.3)
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu)
        lay.addWidget(self.view, 1)
        self.index_note = QLabel()                # v0.53: whose index this is and from when
        self.index_note.setWordWrap(True)
        self.index_note.setObjectName("hint")
        self.index_note.hide()
        lay.addWidget(self.index_note)
        self._placeholder = self.style().standardIcon(QStyle.SP_FileIcon)
        self._slides: dict[str, S.Slide] = {}
        self._maybe: set[str] = set()
        self._et: set[str] = set()              # folders shown under the ex tempore number (v0.48)
        self._badges: dict = {}                  # I2: folder -> fragments.Badge
        self.user: str | None = None            # who assigns slides here (set by the main window)
        QShortcut(QKeySequence(Qt.Key_Space), self.view, self._preview_current, context=Qt.WidgetShortcut)
        self.reload()

    def _preview_current(self):
        li = self.view.currentItem()
        if li is not None:
            self.preview(li)

    def preview(self, li) -> "SlidePreviewDialog | None":
        sl = self._slides.get(li.data(Qt.UserRole))
        if sl is None or not self.root:
            return None
        dlg = SlidePreviewDialog(sl, self.root, self.viewer, self)
        dlg.fragment_badge = getattr(self, "_badges", {}).get(sl.folder)     # I2
        dlg.show()
        return dlg

    def set_index_note(self, text: str, warn: bool = False):
        """v0.53: 'Indeks: STORAGE-PC, 27.11. u 10:42' under the slides ('' hides it)."""
        from .photos import set_note
        set_note(self.index_note, text, warn)

    def set_source(self, index: S.SlideIndex | None, root: str | None):
        self.index, self.root = index, root or None
        self.reload()

    def set_case(self, case_number: str, also: str = ""):
        """also: the ex tempore number of the linked case – its slides are shown too, labelled ('' = none)."""
        case_number, also = (case_number or "").strip(), (also or "").strip()
        if (case_number, also) != (self.case_number, self.also):
            self.case_number, self.also = case_number, also
            self.reload()

    def _count_check(self) -> None:
        n = 0
        if self.index is not None and hasattr(self.index, "third_counts"):
            try:
                n = self.index.third_counts()["check"]
            except Exception:
                n = 0
        self.check_btn.setText(f"Za proveru ({n})…")
        self.check_btn.setVisible(n > 0)

    def reload(self):
        self._token += 1
        self.view.clear()
        self.gap.hide()
        self._count_check()
        if not self.root:
            self._state("Folder skeniranih preparata nije podešen "
                        + ("(Podešavanja → Folderi preparata…)." if self.can_configure
                           else "– podešava ga administrator."))
            return
        if self.index is None:
            self._state("")
            return
        if not self.case_number:
            self._state("Unesite broj slučaja.")
            return
        nums = casenum.case_numbers(self.case_number)        # v0.40: every number of a range 110-114/26
        if not nums or S.normalise_case(nums[0]) is None:
            self._state(f"Broj slučaja „{self.case_number}” nije u obliku 1234/26.")
            return
        case = S.normalise_case(nums[0])
        try:
            self.index.sync_manual()              # assignments made on other computers (v0.41)
        except Exception:
            pass
        found: dict[str, S.Slide] = {}
        for n in nums:
            for sl in self.index.for_case(n):
                found.setdefault(sl.folder, sl)
        slides = S.attach_paths(list(found.values()), self.root)
        et_nums = also_numbers(self.case_number, self.also)   # v0.48: the material of the ex tempore case
        et_found: dict[str, S.Slide] = {}
        for n in et_nums:
            for sl in self.index.for_case(n):
                if sl.folder not in found:
                    et_found.setdefault(sl.folder, sl)
        et_slides = S.attach_paths(list(et_found.values()), self.root)
        label = et_label(casenum.first_key(self.also)) if et_nums else ""
        gaps = S.missing_numbers(slides)
        et_norm = {S.normalise_case(n) for n in et_nums}
        maybe = S.attach_paths([sl for sl in self.index.maybe_for_case(nums[0], slides, same_day=bool(gaps))
                                if sl.folder not in found and sl.folder not in et_found
                                and sl.case_number not in nums and sl.case_number not in et_norm], self.root)
        if gaps:
            self._show_gaps(gaps, len(maybe))
        rng = len(nums) > 1                                    # range PR 4: slides under each number, in order
        if rng:
            place = {S.normalise_case(n): i for i, n in enumerate(nums)}
            slides.sort(key=lambda sl: place.get(sl.case_number, len(nums)))     # stable: kalup order kept
        shown = slides + maybe + et_slides                    # the own number first
        self._badges = self._fragment_badges(slides)          # I2: pieces on the slide vs. the gross description
        self._slides = {sl.folder: sl for sl in shown}
        self._maybe = {sl.folder for sl in maybe}
        self._et = {sl.folder for sl in et_slides}
        for sl in shown:
            is_maybe = sl.folder in self._maybe
            li = QListWidgetItem(self._placeholder, ("? " if is_maybe else "") + sl.caption)
            li.setData(Qt.UserRole, sl.folder)
            if sl.folder in self._et:
                li.setData(Qt.UserRole + 1, label)
                li.setText(f"{label}\n" + ("? " if sl.code_unsure else "") + sl.caption)
                li.setToolTip(f"{label} – preparat ex tempore slučaja\n{sl.folder}\n"
                              + (f"Kalup NESIGURAN:\n{sl.readings}\n" if sl.code_unsure else "")
                              + "Dvoklik: otvara u SlideViewer-u · razmak: pregled")
            elif is_maybe:
                read = "nesigurno čitanje: " + ", ".join(f"„{r}”" for r in S.readings_of(sl))   # C52
                li.setToolTip(f"{sl.folder}\nMOŽDA pripada slučaju {case} ({read}); nije razvrstan ni u jedan slučaj.\n"
                              f"Desni klik → „Dodeli slučaju {case}” ako je tako.")
                theme.set_item_tone(li, "inactive")
                if sl.readings:
                    li.setToolTip(li.toolTip() + f"\n{sl.readings}")
            elif sl.check:                                      # v0.60: another engine read another number
                li.setToolTip(f"{sl.folder}\nZA PROVERU – prihvaćen je {sl.case_number}, a jedno čitanje je dalo "
                              f"{sl.other_case}:\n{sl.readings}\nRazmak: pregled nalepnice · desni klik → "
                              "potvrdite slučaj ili dodelite drugom")
                theme.set_item_tone(li, "warn")
            elif sl.code_unsure:
                li.setText("? " + sl.caption)
                li.setToolTip(f"{sl.folder}\nKalup NESIGURAN – dva čitanja se razlikuju:\n{sl.readings}\n"
                              "Razmak: pregled nalepnice · desni klik → potvrdite kalup")
                theme.set_item_tone(li, "inactive")
            else:
                how = "dodeljen ručno" if sl.source == "manual" else "broj pročitan sa nalepnice"
                li.setToolTip(f"{sl.folder}\n{how}\nDvoklik: otvara u SlideViewer-u · razmak: pregled · "
                              "desni klik: pregled, drugi slučaj")
            if rng and sl.folder not in self._et and not is_maybe and sl.case_number:
                li.setText(f"{sl.case_number}\n{li.text()}")        # range PR 4: which number of the range
                li.setToolTip(f"Broj {sl.case_number}\n{li.toolTip()}")
            badge = self._badges.get(sl.folder)
            if badge is not None:
                if badge.text:
                    li.setText(f"{li.text()}\n{badge.text}")
                if badge.tip:
                    li.setToolTip(f"{li.toolTip()}\n{badge.tip}")
                if badge.warn:
                    theme.set_item_tone(li, "warn")
            self.view.addItem(li)
        extra = f", još {len(maybe)} možda (sa „?”, proverite nalepnicu)" if maybe else ""
        et_extra = f", {len(et_slides)} iz ex tempore {casenum.first_key(self.also)}" if et_slides else ""
        per: dict[str, int] = {}
        for sl in slides if rng else ():
            per[sl.case_number] = per.get(sl.case_number, 0) + 1
        own = (f"{len(slides)} za slučaj {self.case_number} ({', '.join(f'{k}: {v}' for k, v in per.items())})"
               if per else f"{len(slides)} za slučaj {case}")
        self._state(f"{own}{et_extra}{extra}" if shown else
                    "Nema skeniranih preparata za ovaj slučaj (još nisu skenirani ili su među nerazvrstanim).",
                    len(slides) + len(et_slides))
        if shown:
            self._pool.start(_ThumbJob(self._token, shown, self.cache_dir, self._sig))

    def _fragment_badges(self, slides: list) -> dict:
        """I2: folder -> fragments.Badge of the case's own slides that were counted ({} when off or not counted)."""
        conn = getattr(self.index, "shared", None) or getattr(self.index, "conn", None)
        if conn is None or not slides:
            return {}
        answers = None
        if callable(self.gross_answers):
            try:
                answers = self.gross_answers()
            except Exception:
                answers = None
        try:
            from .. import fragments
            return fragments.badges(conn, slides, answers, self.case_number)
        except Exception:
            return {}

    def _state(self, text, n=0):
        self.head.setText(text)
        self.count_changed.emit(n)

    def _show_gaps(self, gaps: dict, candidates: int):
        """Red notice: cassettes between 1 and the highest one seen on the case that have no slide."""
        parts = []
        for case, (kal, ext) in sorted(gaps.items()):
            bits = ([("Kalup " if len(kal) == 1 else "Kalupi ") + ", ".join(map(str, kal))] if kal else []) + \
                   ([", ".join(f"EXT{n}" for n in ext)] if ext else [])
            parts.append((f"{case}: " if len(gaps) > 1 else "") + " · ".join(bits))
        text = "Nedostaju preparati: " + "; ".join(parts) + "."
        if candidates:
            text += (f" Mogući kandidati ({candidates}) su ispod sa „?”: prvo oni skenirani istog dana, pa "
                     "najbliži po vremenu (desni klik → Dodeli slučaju).")
        text += " Manje verovatno: preparat nije skeniran ili nije mogao da se skenira."
        self.gap.setText(text)
        self.gap.show()

    def _on_thumb(self, token, i, img):
        if token == self._token and i < self.view.count():
            self.view.item(i).setIcon(QIcon(QPixmap.fromImage(img)))

    def _open_item(self, li):
        if self.root:
            open_in_viewer(self, S.slide_path(self.root, li.data(Qt.UserRole)), self.viewer)

    def _menu(self, pos):
        li = self.view.itemAt(pos)
        if li is None:
            return
        m = QMenu(self)
        m.addAction("Pregled preparata…", lambda: self.preview(li))
        m.addAction("Otvori u SlideViewer-u", lambda: self._open_item(li))
        folder = li.data(Qt.UserRole)
        if folder in self._maybe and self.index is not None:
            case = S.normalise_case(self.case_number)
            m.addAction(f"Dodeli slučaju {case}", lambda: self._assign_here(folder))
        sl = self._slides.get(folder)
        if sl is not None and sl.check and sl.source != "manual" and self.index is not None:
            m.addAction(f"Potvrdi: pripada slučaju {sl.case_number}",
                        lambda: self._confirm_code(folder, sl.code))
            other = sl.other_case
            if other:
                k = sl.code_c if other == sl.case_c else sl.code_c_bw if other == sl.case_c_bw else None
                m.addAction(f"Dodeli slučaju {other} (" + ("pročitao GLM-OCR" if not sl.six else "drugo čitanje") + ")",
                            lambda: self._move(folder, other, k or sl.code))
        if sl is not None and sl.code_unsure and self.index is not None:
            for code in dict.fromkeys(c for c in sl.codes if c):
                m.addAction(f"Kalup je: {S.describe_code(code)}",
                            lambda c=code: self._confirm_code(folder, c))
        m.addAction("Dodeli drugom slučaju…", lambda: self.reassign.emit(folder))
        m.exec(self.view.viewport().mapToGlobal(pos))

    def _confirm_code(self, folder: str, code: str):
        sl = self._slides.get(folder)
        self.index.assign(folder, sl.case_number if sl else self.case_number, code, self.user)
        self.reload()

    def _move(self, folder: str, case: str, code: str | None):
        self.index.assign(folder, case, code, self.user)
        self.reload()

    def _assign_here(self, folder: str):
        sl = self._slides.get(folder)
        self.index.assign(folder, self.case_number, sl.code if sl else None, self.user)
        self.reload()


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
        self.view = _ThumbList(size=(BIG_THUMB_W, BIG_THUMB_H))
        self.view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.view.itemActivated.connect(                     # double click and Enter (v0.66.3: was double click)
            lambda li: open_in_viewer(self, S.slide_path(self.root, li.data(Qt.UserRole)), self.viewer))
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu)
        QShortcut(QKeySequence(Qt.Key_Space), self.view,
                  lambda: self.view.currentItem() and self.preview(self.view.currentItem()), context=Qt.WidgetShortcut)
        self._slides: dict[str, S.Slide] = {}
        lay.addWidget(self.view, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("Broj slučaja:"))
        self.case = QLineEdit(placeholderText="npr. 10741/26")
        row.addWidget(self.case)
        row.addWidget(QLabel("Prvi kalup:"))
        self.cassette = QLineEdit(placeholderText="npr. 1")
        self.cassette.setMaximumWidth(120)
        self.cassette.setToolTip("Za više izabranih preparata kalupi se broje redom (1, 2, 3 …); "
                                 "prazno = bez kalupa")
        row.addWidget(self.cassette)
        self.assign_btn = QPushButton("Dodeli izabrane")
        self.assign_btn.clicked.connect(self.assign_selected)
        row.addWidget(self.assign_btn)
        lay.addLayout(row)
        self.orient_btn = QPushButton()                  # v0.60: labels no turn read like a label
        self.orient_btn.setToolTip("Nalepnice koje ni u jednom položaju (0°, 90°, 180°, 270°) ne daju broj "
                                   "slučaja: okrenite sliku i pročitajte ponovo")
        self.orient_btn.clicked.connect(self.show_unoriented)
        self.orient_btn.hide()
        lay.addWidget(self.orient_btn)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.reload()

    def reload(self):
        self._token += 1
        self.view.clear()
        slides = S.attach_paths(self.index.unassigned(), self.root)
        slides.reverse()                                      # newest first
        self._slides = {sl.folder: sl for sl in slides}
        for sl in slides:
            reads = sl.readings
            if sl.six and sl.best:                            # v0.76: the best candidate first
                text = sl.caption + f"\nNajverovatnije: {sl.best} (proverite nalepnicu)"
            else:
                text = sl.caption + (f"\nA: {sl.case_a or '–'} · B: {sl.case_b or '–'}" if reads else "")
            if sl.unoriented:
                text = "NIJE ORIJENTISANA ILI NEČITLJIVA\n" + text
            li = QListWidgetItem(self.style().standardIcon(QStyle.SP_FileIcon), text)
            li.setData(Qt.UserRole, sl.folder)
            li.setToolTip(f"{sl.folder}\n" + (f"Čitanja se razlikuju – {reads}\n" if reads else "")
                          + "Razmak ili desni klik: pregled (velika nalepnica i celo staklo)")
            self.view.addItem(li)
        self.info.setText(f"{len(slides)} preparata bez broja slučaja. Izaberite jedan ili više (Shift/Ctrl), "
                          "upišite broj slučaja i kliknite „Dodeli izabrane”. Razmak: pregled; dvoklik: SlideViewer."
                          if slides else "Svi preparati su razvrstani.")
        if slides:
            self._pool.start(_ThumbJob(self._token, slides, self.cache_dir, self._sig, self.view.thumb_size))
        self._count_unoriented()

    def _count_unoriented(self) -> None:
        if not hasattr(self, "orient_btn"):
            return
        n = len(self.index.unoriented_slides()) if hasattr(self.index, "unoriented_slides") else 0
        self.orient_btn.setText(f"Nalepnica nije orijentisana ili je nečitljiva ({n})…")
        self.orient_btn.setVisible(n > 0 and type(self) is UnassignedDialog)

    def show_unoriented(self) -> None:
        OrientDialog(self.index, self.root, self.viewer, self.user, cache_dir=self.cache_dir, parent=self).exec()
        self.reload()

    def _on_thumb(self, token, i, img):
        if token == self._token and i < self.view.count():
            self.view.item(i).setIcon(QIcon(QPixmap.fromImage(img)))

    def preview(self, li) -> "SlidePreviewDialog | None":
        sl = self._slides.get(li.data(Qt.UserRole))
        if sl is None:
            return None
        dlg = SlidePreviewDialog(sl, self.root, self.viewer, self)
        dlg.show()
        return dlg

    def _menu(self, pos):
        li = self.view.itemAt(pos)
        if li is None:
            return
        m = QMenu(self)
        sl = self._slides.get(li.data(Qt.UserRole))
        if sl is not None and sl.six and sl.best and type(self) is UnassignedDialog:   # v0.76: best candidate first
            m.addAction(f"Dodeli slučaju {sl.best} (najviše čitanja)", lambda: self._assign_best(sl))
        m.addAction("Pregled preparata…", lambda: self.preview(li))
        m.addAction("Otvori u SlideViewer-u",
                    lambda: open_in_viewer(self, S.slide_path(self.root, li.data(Qt.UserRole)), self.viewer))
        m.exec(self.view.viewport().mapToGlobal(pos))

    def _assign_best(self, sl) -> None:
        """v0.76: a person confirms the best candidate of a nesigurno slide (nothing is filed without a person)."""
        if not known_case(self, self.index, sl.best, self.windowTitle()):  # SB2: the best reading may be no case
            return
        self.index.assign(sl.folder, sl.best, next((k for k in sl.codes if k), None), self.user)
        self.reload()

    def assign_selected(self) -> int:
        items = sorted(self.view.selectedItems(), key=lambda li: li.data(Qt.UserRole))   # scan order
        if not items:
            QMessageBox.information(self, self.windowTitle(), "Izaberite bar jedan preparat.")
            return 0
        case = S.normalise_case(self.case.text())
        if case is None:
            QMessageBox.warning(self, self.windowTitle(), "Broj slučaja treba da bude u obliku 10741/26.")
            return 0
        if not known_case(self, self.index, case, self.windowTitle()):     # SB2: never a number no case has
            return 0
        first = self.cassette.text().strip() or None
        for i, li in enumerate(items):
            self.index.assign(li.data(Qt.UserRole), case, S.next_code(first, i), self.user)
        self.reload()
        return len(items)


class CheckDialog(UnassignedDialog):
    """v0.60: slides marked za proveru – filed on the case RapidOCR and Tesseract both read, while GLM-OCR read
    another number. „Potvrdi izabrane” keeps each on its case, „Dodeli izabrane” moves them; both clear the mark."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setWindowTitle("Preparati za proveru")
        self.confirm_btn = QPushButton("Potvrdi izabrane")
        self.confirm_btn.setToolTip("Izabrani preparati ostaju na slučaju koji su pročitali RapidOCR i Tesseract")
        self.confirm_btn.clicked.connect(self.confirm_selected)
        self.layout().itemAt(2).layout().insertWidget(0, self.confirm_btn)

    def _list(self) -> list:
        return self.index.for_check()

    def reload(self):
        self._token += 1
        self.view.clear()
        slides = S.attach_paths(self._list(), self.root)
        slides.reverse()
        self._slides = {sl.folder: sl for sl in slides}
        for sl in slides:
            li = QListWidgetItem(self.style().standardIcon(QStyle.SP_FileIcon),
                                 f"{sl.case_number} ili {sl.other_case}?\n" + sl.caption.split("\n", 1)[-1])
            li.setData(Qt.UserRole, sl.folder)
            li.setToolTip(f"{sl.folder}\n{sl.readings}\nRazmak ili desni klik: pregled")
            self.view.addItem(li)
        self.info.setText(f"{len(slides)} preparata: većina čitanja daje jedan broj, jedan program je pročitao drugi. "
                          "Pogledajte nalepnicu (razmak), pa „Potvrdi izabrane” (ostaju na slučaju) ili upišite "
                          "drugi broj i „Dodeli izabrane”." if slides else "Nema preparata za proveru.")
        if slides:
            self._pool.start(_ThumbJob(self._token, slides, self.cache_dir, self._sig, self.view.thumb_size))

    def confirm_selected(self) -> int:
        items = self.view.selectedItems()
        if not items:
            QMessageBox.information(self, self.windowTitle(), "Izaberite bar jedan preparat.")
            return 0
        for li in items:
            sl = self._slides[li.data(Qt.UserRole)]
            self.index.assign(sl.folder, sl.case_number, sl.code, self.user)
        self.reload()
        return len(items)


class OrientDialog(UnassignedDialog):
    """v0.60 (Bojan: the label is turned upright before it is read; a nonsense reading suggests a label that is
    not): labels that read like a label in none of the four positions. The label picture is shown as it would be
    read; „Okreni 90°” turns it, „Pročitaj ponovo ovako” reads it in that position with both engines (and later
    GLM-OCR), or the slide is assigned by hand as in Nerazvrstani."""

    def __init__(self, *args, read=None, **kwargs):
        self._angles: dict[str, int] = {}
        self._labels: dict[str, bytes | None] = {}
        self._read = read                                 # tests: read(jpeg, angle) -> LabelReading
        super().__init__(*args, **kwargs)
        self.setWindowTitle(S.NOT_ORIENTED_TITLE)
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignCenter)
        self.picture.setMinimumHeight(220)
        self.layout().insertWidget(2, self.picture)
        row = QHBoxLayout()
        self.turn_btn = QPushButton("Okreni 90°")
        self.turn_btn.setToolTip("Okreće sliku nalepnice izabranog preparata za 90° u smeru kazaljke na satu")
        self.turn_btn.clicked.connect(self.turn_selected)
        self.read_btn = QPushButton("Pročitaj ponovo ovako")
        self.read_btn.setToolTip("Čita nalepnicu u prikazanom položaju (RapidOCR i Tesseract, pa GLM-OCR)")
        self.read_btn.clicked.connect(self.read_selected)
        row.addStretch(1)
        row.addWidget(self.turn_btn)
        row.addWidget(self.read_btn)
        self.layout().insertLayout(3, row)
        self.view.currentItemChanged.connect(lambda cur, _prev: self._show(cur))

    def reload(self):
        self._token += 1
        self.view.clear()
        slides = S.attach_paths(self.index.unoriented_slides(), self.root)
        slides.reverse()
        self._slides = {sl.folder: sl for sl in slides}
        for sl in slides:
            li = QListWidgetItem(self.style().standardIcon(QStyle.SP_FileIcon),
                                 f"{S.slot(sl.folder) or sl.folder}\n"
                                 + (sl.scanned.strftime("%d.%m.%Y. %H:%M") if sl.scanned else ""))
            li.setData(Qt.UserRole, sl.folder)
            li.setToolTip(f"{sl.folder}\nNi u jednom položaju nalepnica ne daje broj slučaja")
            self.view.addItem(li)
        self.info.setText(f"{len(slides)} nalepnica nije orijentisano ili je nečitljivo. Izaberite preparat, "
                          "okrenite nalepnicu tako da se čita (Okreni 90°) i kliknite „Pročitaj ponovo ovako”, ili "
                          "upišite broj slučaja i „Dodeli izabrane”." if slides else
                          "Nema nalepnica koje nisu orijentisane.")
        if slides:
            self._pool.start(_ThumbJob(self._token, slides, self.cache_dir, self._sig, self.view.thumb_size))
            self.view.setCurrentRow(0)
        elif hasattr(self, "picture"):
            self.picture.clear()

    def _label(self, folder: str) -> bytes | None:
        if folder not in self._labels:
            try:
                self._labels[folder] = S.read_image(S.slide_path(self.root, folder), "LABEL")
            except (OSError, S.SlideFormatError):
                self._labels[folder] = None
        return self._labels[folder]

    def _show(self, li) -> None:
        if not hasattr(self, "picture"):
            return
        if li is None:
            self.picture.clear()
            return
        folder = li.data(Qt.UserRole)
        data = self._label(folder)
        img = QImage.fromData(data, "JPG") if data else QImage()
        if img.isNull():
            self.picture.setText("Preparat nema sliku nalepnice.")
            return
        img = img.transformed(QTransform().rotate(self._angles.get(folder, 0)))
        self.picture.setPixmap(QPixmap.fromImage(img).scaled(QSize(520, 300), Qt.KeepAspectRatio,
                                                             Qt.SmoothTransformation))

    def turn_selected(self) -> None:
        li = self.view.currentItem()
        if li is None:
            return
        folder = li.data(Qt.UserRole)
        self._angles[folder] = (self._angles.get(folder, 0) + 90) % 360
        self._show(li)

    def read_selected(self) -> str | None:
        """Reads the shown label in its shown position; returns the case number filed (or None)."""
        li = self.view.currentItem()
        if li is None:
            return None
        folder = li.data(Qt.UserRole)
        data = self._label(folder)
        if not data:
            QMessageBox.information(self, self.windowTitle(), "Preparat nema sliku nalepnice.")
            return None
        angle = self._angles.get(folder, 0)
        if self._read is not None:
            reading = self._read(data, angle)
        else:
            if not ocr.available():
                QMessageBox.information(self, self.windowTitle(), "Čitanje nalepnica nije instalirano.")
                return None
            reading = S.read_label(data, ocr.read_label_lines, ocr.second_engine(), angle=angle, six=True)
        self.index.record_ocr(folder, None, None, "", False, reading)
        case, code = reading.decided()[:2]
        if case is not None:          # a person turned it and saw the number read: every computer gets it
            self.index.assign(folder, case, code, self.user)
        if case is None:
            QMessageBox.information(self, self.windowTitle(),
                                    "Ni u ovom položaju čitanja (RapidOCR i Tesseract, original i crno-belo) ne daju "
                                    "isti broj slučaja. "
                                    "Preparat je u Nerazvrstanim (upišite broj ručno); GLM-OCR ga čita još jednom.")
        self.reload()
        return case


def known_case(parent, index, case: str, title: str):
    """SB2 (v0.154.0): the case a number given by hand belongs to (case_lookup.Found), or None after telling the
    person that no case has it (nothing is assigned). Without the department database (a viewer with no shared
    database) there is nothing to check against: True."""
    from .. import case_lookup
    conn = getattr(index, "shared", None)
    if conn is None:
        return True
    try:
        found = case_lookup.find(conn, case)
    except Exception as e:                        # noqa: BLE001 – the network, an older database
        QMessageBox.warning(parent, title, f"Broj slučaja nije mogao da se proveri u bazi, preparat nije "
                                           f"dodeljen: {e}")
        return None
    if found is None:
        QMessageBox.warning(parent, title, case_lookup.not_found(case))
    return found


def ask_reassign(parent, index: S.SlideIndex, folder: str, user: str | None = None) -> bool:
    text, ok = QInputDialog.getText(parent, "Dodela preparata", f"{folder}\nBroj slučaja (prazno = nerazvrstan):")
    if not ok:
        return False
    text = text.strip()
    case = S.normalise_case(text) if text else None
    if text and case is None:
        QMessageBox.warning(parent, "Dodela preparata", "Broj slučaja treba da bude u obliku 10741/26.")
        return False
    if case:
        found = known_case(parent, index, case, "Dodela preparata")
        if not found:
            return False
        if found is not True:                     # SB2: what the number was understood as, before it is final
            protocols = getattr(getattr(parent, "db", None), "protocols", None)
            if QMessageBox.question(parent, "Dodela preparata",
                                    f"Upisano: „{text}”\nRazumljeno kao slučaj: {found.understood(protocols)}\n\n"
                                    "Dodeliti preparat ovom slučaju?",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return False
    index.assign(folder, case, None, user)
    return True


class _IndexSignals(QObject):
    found = Signal(str, object)                   # folder, S.LabelReading (None = no label image)
    done = Signal(int, str)                       # count, error ('' = ok)


class IndexJob(QRunnable):
    """One pass over the scanner folder: lists every slide (all subfolders), then reads the labels of slides that
    are new, changed or failed last time, newest first, at most `limit` per pass (the main window starts the
    next one). The main thread writes the results (one DB connection); `known` is SlideIndex.known()."""

    def __init__(self, root: str, known: dict, sig: _IndexSignals, limit: int = 200, src: int | None = None):
        super().__init__()
        self.root, self.known, self.sig, self.limit = root, known, sig, limit
        self.src = src                               # v0.66: the source folder; keys go out as '3:<folder>'

    def _key(self, rel: str) -> str:
        from .. import sources
        return sources.gkey(self.src, rel) if self.src is not None else rel

    def run(self):
        """C61 (code review of v0.152.1): whatever happens, `done` is sent (else label reading stopped on this PC
        until a restart), and an unexpected error is logged and reported through `done`, never raised in the
        pool's thread."""
        n, error = 0, ""
        try:
            n = self._run()
        except OSError as e:
            error = str(e)
        except Exception as e:                    # noqa: BLE001
            errorhook.log_exception(e, "čitanje nalepnica preparata")
            error = f"{type(e).__name__}: {e}"
        finally:
            try:
                self.sig.done.emit(n, error)
            except RuntimeError:                  # the window is gone
                pass

    def _run(self) -> int:
        listing, complete = S.list_slides(self.root)
        todo, touch, missing = S.plan(self.known, listing, self.root)
        if touch or (missing and complete):
            self.sig.found.emit(self._key(""), S.SlideRead(touch=touch, missing=missing if complete else []))
        n = 0
        times: list[float] = []
        second = ocr.second_engine()                  # Tesseract, or None: RapidOCR decides alone
        engine = ocr.read_label_lines if ocr.available() else None
        with background.thread_background():          # PR B: the file sharing of the slides goes first
            for p, mtime in todo[:self.limit]:
                t0 = time.perf_counter()
                read = S.read_slide(p, engine, second)    # never raises (C53)
                times.append(time.perf_counter() - t0)
                if read.damaged and S.recently_changed(p):
                    continue                          # still being written by the scanner: the next pass
                read.mtime = mtime
                self.sig.found.emit(self._key(S.slide_key(self.root, p)), read)
                n += 1
        if times:                                     # how long a slide takes, in sinoptik.log on this computer
            opening.log(background.slide_times_line("program", len(times), sum(times), max(times)))
        return n


# ---------------------------------------------------------------- preview window

# SCAN = the processed (stitched, colour-corrected) scan at low zoom, as SlideViewer shows it zoomed out;
# the others are the scanner's camera photos
PREVIEW_IMAGES = (("SCAN", "Sken"), ("WHOLE", "Celo staklo"), ("LABEL", "Nalepnica"), ("OVERVIEW", "Makro foto"))


def scan_image(slide_dir: Path, max_side: int = S.SCAN_MAX_SIDE) -> tuple[QImage, dict]:
    """The low-zoom processed scan put together from its tiles (white where nothing was scanned)."""
    got = S.scan_tiles(slide_dir, max_side)
    if not got:
        return QImage(), {}
    w, h, tiles, info = got
    img = QImage(w, h, QImage.Format_RGB888)
    if img.isNull():
        return img, {}
    img.fill(Qt.white)                            # paper: the scan image itself, the same in both looks
    p = QPainter(img)
    for x, y, data in tiles:
        tile = QImage.fromData(data, "JPG")
        if not tile.isNull():
            p.drawImage(x, y, tile)
    p.end()
    return img, info


class _ZoomView(QGraphicsView):
    """One picture: fits the window; mouse wheel zooms around the cursor, drag pans, double click fits."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.SmoothPixmapTransform | QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.item: QGraphicsPixmapItem | None = None
        self._fit = True

    def set_image(self, img: QImage):
        self.scene().clear()
        self.item = self.scene().addPixmap(QPixmap.fromImage(img))
        self.scene().setSceneRect(self.item.boundingRect())
        self.fit()

    def fit(self):
        if self.item is not None:
            self._fit = True
            self.fitInView(self.item, Qt.KeepAspectRatio)

    def zoom(self, factor: float):
        self._fit = False
        self.scale(factor, factor)

    def wheelEvent(self, e):
        self.zoom(1.25 if e.angleDelta().y() > 0 else 0.8)

    def mouseDoubleClickEvent(self, e):
        self.fit()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._fit:
            self.fit()


class _PreviewSignals(QObject):
    image = Signal(int, str, QImage)              # token, kind, picture
    details = Signal(int, object)                 # token, rows


class _PreviewJob(QRunnable):
    def __init__(self, token, slide_dir: Path, sig):
        super().__init__()
        self.token, self.slide_dir, self.sig = token, slide_dir, sig

    def run(self):
        self.sig.details.emit(self.token, S.slide_details(self.slide_dir))   # never raises
        mrxs_slide = S.is_mrxs(self.slide_dir)
        for kind, _ in PREVIEW_IMAGES:
            img = QImage()
            try:                                      # C61: one picture that fails leaves its tab empty, no more
                if kind == "SCAN":
                    img, _info = scan_image(self.slide_dir)
                elif kind != "OVERVIEW" or mrxs_slide:      # DICOM: the overview already is the whole glass
                    try:
                        data = S.read_image(self.slide_dir, kind)
                    except (OSError, S.SlideFormatError):
                        data = None
                    img = QImage.fromData(data, "JPG") if data else QImage()
            except Exception as e:                    # noqa: BLE001 - logged, never into the pool's error box
                errorhook.log_exception(e, "pregled preparata")
                img = QImage()
            self.sig.image.emit(self.token, kind, img)


class SlidePreviewDialog(QDialog):
    """Everything about one slide that is quick to read, without opening SlideViewer: the processed scan at low
    zoom (the stitched image itself, as SlideViewer shows it zoomed out), the scanner's photos of the whole
    glass, the label and the tissue, all zoomable and turned so the label reads upright, and the scan details.
    Read only."""

    def __init__(self, slide: S.Slide, root: str, viewer: str | None, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.slide, self.root, self.viewer = slide, root, viewer
        self.fragment_badge = None            # I2: fragments.Badge, set by the slide panel
        self.slide_dir = slide.path or S.slide_path(root, slide.folder)
        title = " · ".join(x for x in (slide.case_number, S.describe_code(slide.code)) if x) or "nerazvrstan"
        self.setWindowTitle(f"Pregled preparata – {title}")
        self.resize(1100, 760)
        self.rotated = S.shown_turned(S.Slide(slide.folder, self.slide_dir, slide.scanned, slide.case_number,
                                              slide.code, slide.source, slide.rotated))
        self._images: dict[str, QImage] = {}
        lay = QVBoxLayout(self)
        split = QSplitter(Qt.Horizontal)
        self.tabs = QTabWidget()
        self.views: dict[str, _ZoomView] = {}
        for kind, name in PREVIEW_IMAGES:
            v = _ZoomView()
            self.views[kind] = v
            self.tabs.addTab(v, name)
        self.tabs.setTabToolTip(0, "Obrađen sken (spojena slika, kao u SlideViewer-u pri malom uvećanju)")
        split.addWidget(self.tabs)
        side = QWidget()
        self.form = QFormLayout(side)
        self.form.addRow(QLabel("<b>Podaci skenera</b>"))
        self.loading = QLabel("Učitavanje…")
        self.form.addRow(self.loading)
        split.addWidget(side)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        lay.addWidget(split, 1)
        row = QHBoxLayout()
        for text, fn in (("−", lambda: self._view().zoom(0.8)), ("+", lambda: self._view().zoom(1.25)),
                         ("Ceo prikaz", lambda: self._view().fit()), ("Okreni 180°", self.turn)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        open_btn = QPushButton("Otvori u SlideViewer-u")
        open_btn.clicked.connect(lambda: open_in_viewer(self, self.slide_dir, self.viewer))
        row.addWidget(open_btn)
        close_btn = QPushButton("Zatvori")
        close_btn.clicked.connect(self.close)
        row.addWidget(close_btn)
        lay.addLayout(row)
        self._token = 1
        # no parent: the job keeps the signals alive if the window is closed while the share is slow,
        # and closing never waits for the network (global pool, not one owned by the window)
        self._sig = _PreviewSignals()
        self._sig.image.connect(self._on_image)
        self._sig.details.connect(self._on_details)
        QThreadPool.globalInstance().start(_PreviewJob(self._token, self.slide_dir, self._sig))

    def _view(self) -> _ZoomView:
        return self.tabs.currentWidget()

    def _shown(self, img: QImage) -> QImage:
        return img.transformed(QTransform().rotate(180)) if self.rotated else img

    def _on_image(self, token, kind, img):
        if token != self._token:
            return
        i = list(self.views).index(kind)
        if img.isNull():
            self.tabs.setTabEnabled(i, False)
            self.tabs.setTabToolTip(i, "Skener nije sačuvao ovu sliku")
            return
        self._images[kind] = img
        self.views[kind].set_image(self._shown(img))
        if not self.tabs.isTabEnabled(self.tabs.currentIndex()):
            self.tabs.setCurrentIndex(i)

    def _on_details(self, token, rows):
        if token != self._token:
            return
        self.loading.hide()
        if self.slide.case_number:
            self.form.addRow("Slučaj", QLabel(self.slide.case_number))
        if self.slide.code:
            self.form.addRow("Kalup", QLabel(S.describe_code(self.slide.code)))
        b = self.fragment_badge
        if b is not None and (b.text or b.tip):            # I2: pieces of tissue on the slide
            v = QLabel(b.tip or b.text)
            v.setWordWrap(True)
            if b.warn:
                theme.set_tone(v, "warn")
            self.form.addRow("Fragmenti", v)
        for label, value in rows:
            v = QLabel(value)
            v.setWordWrap(True)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.form.addRow(label, v)

    def turn(self):
        """Turns every picture by 180° (labels of .mrxs slides are saved upside down)."""
        self.rotated = not self.rotated
        for kind, img in self._images.items():
            self.views[kind].set_image(self._shown(img))

    def closeEvent(self, e):
        self._token += 1                           # results still on the way are dropped
        try:
            self._sig.image.disconnect(self._on_image)
            self._sig.details.disconnect(self._on_details)
        except (RuntimeError, TypeError):
            pass
        super().closeEvent(e)
