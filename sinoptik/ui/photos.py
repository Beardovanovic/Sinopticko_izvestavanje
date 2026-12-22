"""'Fotografije' tab: grossing photos of the open case, read from the share (v0.30).

The folder is listed and thumbnails are made in a background thread, so a slow share never freezes the window.
Thumbnails are kept on this computer (photo_thumbs.py): a photo already seen is not read from the share again, and
a photo change on another PC (live refresh) lists the case again and fetches only new or changed photos
(PhotoPanel.refresh). Double click opens the original photo. Nothing is written to the share.
Organ check (part 2): a photo that does not look like the organ of the case is red, with the warning under it.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, QObject, QRunnable, QSize, Qt, QThreadPool, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem, QPushButton, QStyle,
                               QVBoxLayout, QWidget)

from .. import casenum, errorhook, opening
from .. import photos as P
from . import photo_thumbs, theme

_OPENED = opening.RecentOpens()       # v0.66.3: one double click used to open the photo twice

THUMB = 160


def et_label(number: str) -> str:
    """Label of material shown in the linked regular case under its ex tempore number (v0.48)."""
    return f"Ex tempore {number}"


WHOLE_RANGE = "Ceo raspon"


def range_label(found_under: list[str], numbers: list[str]) -> str:
    """Range PR 4: the number(s) of a range case a photo is filed under, shown above it – „11124/26”; a photo
    filed to every number (taken before range PR 4, or before any box was used) is „Ceo raspon”."""
    if len(numbers) < 2 or not found_under:
        return ""
    if len(found_under) == len(numbers) and len(numbers) > 2:
        return WHOLE_RANGE
    return ", ".join(found_under)


def is_et(label: str) -> bool:
    return label.startswith(et_label(""))


def also_numbers(case_number: str, also: str) -> list[str]:
    """Numbers of `also` (the ex tempore number of the linked case) that the case itself does not hold."""
    own = set(casenum.case_numbers(case_number))
    return [n for n in casenum.case_numbers(also) if n not in own]


UNREACHABLE = "nedostupan"                  # sources.UNREACHABLE


class _Signals(QObject):
    listed = Signal(int, object, object, object)   # token, folder, [(Photo, label)] (label '' for the own
    #                                                number), names of photo folders that are „nedostupan” (v0.66)
    thumb = Signal(int, int, QImage)          # token, index, image
    failed = Signal(int, str)                 # token, why the case's photos could not be listed (C61)


def thumb_key(ph) -> tuple[int, float]:
    """What tells that a photo's thumbnail is still right: its size and time (with the path)."""
    return int(getattr(ph, "size", 0) or 0), float(ph.mtime)


class _Job(QRunnable):
    def __init__(self, token: int, root: str, case_number: str, sig: _Signals, also: str = "",
                 cache: Path | None = None, known: dict | None = None):
        super().__init__()
        self.token, self.root, self.case_number, self.sig, self.also = token, root, case_number, sig, also
        self.cache = cache
        self.known = dict(known or {})    # path -> thumb_key of the thumbnails the panel already shows

    def run(self):
        """C61 (code review of v0.152.1): runs at every case opened; an unexpected error is logged and shown in
        the panel (`failed`), never raised in the pool's thread (where its error box could close the program)."""
        try:
            self._run()
        except Exception as e:                    # noqa: BLE001
            errorhook.log_exception(e, "fotografije slučaja")
            try:
                self.sig.failed.emit(self.token, f"{type(e).__name__}: {e}")
            except RuntimeError:                  # the panel is gone
                pass

    def _run(self):
        from .. import sources
        folder, items, away = None, [], []
        seen, under = set(), {}
        lists = sources.current(sources.PHOTOS)          # v0.66: every folder of „Folderi fotografija”
        numbers = casenum.case_numbers(self.case_number)
        groups = [(n, "") for n in numbers or [self.case_number]]  # v0.40: a range
        if self.also:                                     # v0.48: then the material of the ex tempore case
            label = et_label(casenum.first_key(self.also))
            groups += [(n, label) for n in also_numbers(self.case_number, self.also)]
        for n, label in groups:
            if lists:
                f, found, gone = P.find_all(n, lists)
                away += [g for g in gone if g not in away]
            else:
                f, found = P.find_photos(self.root, n)
            folder = folder or f
            for ph in found:
                if not label:
                    under.setdefault(ph.path, []).append(n)
                if ph.path not in seen:
                    seen.add(ph.path)
                    items.append((ph, label))
        if len(numbers) > 1:                              # range PR 4: each photo says which number it is of
            items = [(ph, label or range_label(under.get(ph.path, []), numbers)) for ph, label in items]
            place = {n: i for i, n in enumerate(numbers)}
            items.sort(key=lambda it: (is_et(it[1]), it[1] == WHOLE_RANGE,
                                       place.get(it[1].split(",")[0], len(numbers))))   # by number, stable
        self.sig.listed.emit(self.token, folder, items, away)
        photo_thumbs.prune_once(self.cache)               # the cache's clean-up, once per program run
        for i, (ph, _label) in enumerate(items):
            if ph.video or self.known.get(str(ph.path)) == thumb_key(ph):
                continue                                  # a video, or its thumbnail is already on screen
            size, mtime = thumb_key(ph)
            try:                                          # one damaged photo: no thumbnail, the others come
                img = photo_thumbs.thumbnail(ph.path, size, mtime, THUMB, self.cache)
            except Exception as e:                        # noqa: BLE001
                errorhook.log_exception(e, "sličica fotografije")
                continue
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

    def __init__(self, parent=None, cache_dir: Path | None = None):
        super().__init__(parent)
        self.cache_dir = cache_dir if cache_dir is not None else photo_thumbs.default_cache_dir()
        self._icons: dict[str, tuple[tuple[int, float], QIcon]] = {}   # path -> (thumb_key, icon) of this case
        self._known: dict[str, tuple[int, float]] = {}   # what the running job was told is already on screen
        self._refreshing = False                         # the running job is a refresh: the list stays as it is
        self._shown_sig: tuple = ()                      # what the list shows now, to skip a rebuild with no change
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
        self._sig.failed.connect(self._on_failed)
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
        self.folder_btn = QPushButton("Folderi fotografija…")
        self.folder_btn.setToolTip("Folderi odakle se čitaju fotografije (Administrator)")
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
        self.view.itemActivated.connect(self._open_item)     # a double click sends this too (only once: v0.66.3)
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
            self._icons.clear()                 # thumbnails of the last case are not kept in memory
            self.reload()
        from .. import casenum
        self.add_btn.setEnabled(casenum.check(self.case_number)[0] is not None)

    def reload(self):
        """Lists the case again from scratch (case opened, „Osveži”, folder changed). Thumbnails still come from
        this computer's cache; only photos not seen before are read from the share."""
        self._token += 1
        self._refreshing = False
        self._shown_sig = ()
        self.view.clear()
        self.folder = None
        self.open_btn.setEnabled(False)
        if not self.root:
            self._show_state("Folder makroskopskih fotografija nije podešen "
                             + ("(Podešavanja → Folderi fotografija…)." if self.can_configure
                                else "– podešava ga administrator."))
            return
        if not self.case_number:
            self._show_state("Unesite broj slučaja.")
            return
        if not casenum.case_numbers(self.case_number):
            self._show_state(f"Broj slučaja „{self.case_number}” nije u obliku 1234/26 – fotografije se ne traže.")
            return
        self._show_state("Tražim fotografije…")
        self._start_job()

    def refresh(self):
        """A photo change somewhere (live refresh, PHOTOS): the case is listed again, but the list stays on screen,
        the photos it already shows keep their thumbnails, and only new or changed photos are fetched. Photos no
        longer filed here disappear; assignments, organ warnings and drawings („✎”) show at once."""
        if not (self.root and self.case_number and casenum.case_numbers(self.case_number)) or not self.view.count():
            self.reload()                       # nothing listed yet (or no folder/number): the normal way
            return
        self._token += 1
        self._refreshing = True
        self._start_job()

    def _start_job(self):
        also = self.also if also_numbers(self.case_number, self.also) else ""
        self._known = {p: k for p, (k, _icon) in self._icons.items()}
        self._pool.start(_Job(self._token, self.root, self.case_number, self._sig, also,
                              cache=self.cache_dir, known=self._known))

    def open_folder(self):
        if self.folder is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder)))

    # ---------------------------------------------------------------- internals
    def _show_state(self, text: str = "", n: int = 0):
        self.head.setText(text)
        self.count_changed.emit(n)

    def _on_failed(self, token, why: str):
        if token != self._token:
            return
        self._refreshing = False
        self._show_state(f"Fotografije trenutno ne mogu da se pročitaju ({why}). Pokušajte „Osveži”; "
                         "detalji su u C:\\ProgramData\\Sinoptik\\sinoptik.log.", self.view.count())

    def _on_listed(self, token, folder, items, away=()):
        if token != self._token:
            return
        refreshing, self._refreshing = self._refreshing, False
        if refreshing and folder is None:
            self.view.clear()                   # every photo of the case was taken away
            self._shown_sig = ()
        self.folder = folder
        self.open_btn.setEnabled(folder is not None)
        gone = (f" Folder {', '.join(away)} je {UNREACHABLE}: njegove fotografije se sada ne prikazuju."
                if len(away) == 1 else
                f" Folderi {', '.join(away)} su nedostupni: njihove fotografije se sada ne prikazuju." if away else "")
        if folder is None:
            et = f" ni za ex tempore {casenum.first_key(self.also)}" if also_numbers(self.case_number, self.also) else ""
            from .. import sources
            where = ("ni u jednom folderu fotografija" if len(sources.current(sources.PHOTOS)) > 1
                     else f"ni u jednom folderu ispod {self.root}")
            self._show_state(f"Nema fotografija za {self.case_number}{et} {where} "
                             f"(traži se u svim podfolderima, po imenu slike ili foldera).{gone}")
            return
        sig = tuple((str(ph.path), thumb_key(ph), label, ph.caption, getattr(ph, "organ", ""), ph.video)
                    for ph, label in items)
        if not (refreshing and sig == self._shown_sig):  # a refresh that changed nothing leaves the list alone
            self._fill(items, sig, keep_place=refreshing)
        more = " (prikazano prvih %d)" % P.MAX_FILES if len(items) >= P.MAX_FILES else ""
        elsewhere = sum(1 for ph, _ in items if Path(folder) not in ph.path.parents)
        where = f"u folderu {folder}" + (f" i još {elsewhere} na drugim mestima" if elsewhere else "")
        et = sum(1 for _, label in items if is_et(label))
        et_note = f", od toga {et} iz ex tempore {casenum.first_key(self.also)}" if et else ""
        n_organ = sum(1 for ph, _ in items if getattr(ph, "organ", ""))
        organ_note = (f". {n_organ} ne liči na organ ovog slučaja – proveriti (crveno)" if n_organ else "")
        per: dict[str, int] = {}                    # range PR 4: how many under each number
        for _, label in items:
            if label and not is_et(label):
                per[label] = per.get(label, 0) + 1
        per_note = f" ({', '.join(f'{k}: {v}' for k, v in per.items())})" if per else ""
        self._show_state((f"{len(items)} {where}{per_note}{et_note}{more}{organ_note}" if items
                          else f"Folder {folder} je prazan.") + gone, len(items))
        from . import photo_draw as draw_ui     # P13: „✎” in front of the photos that have a drawing
        draw_ui.mark_drawn(self)

    def _fill(self, items, sig, keep_place: bool):
        """Puts the photos in the list. Photos whose thumbnail is already known keep it (no reading); on a refresh
        the scroll position and the selected photo stay where they were."""
        bar = self.view.verticalScrollBar()
        pos = bar.value()
        cur = self.view.currentItem()
        cur_path = cur.data(Qt.UserRole) if cur is not None else None
        selected = {it.data(Qt.UserRole) for it in self.view.selectedItems()}
        self.view.setUpdatesEnabled(False)
        try:
            self.view.clear()
            keep: dict[str, tuple[tuple[int, float], QIcon]] = {}
            for ph, label in items:
                caption = f"{label}\n{ph.caption}" if label else ph.caption
                organ = getattr(ph, "organ", "")
                path, key = str(ph.path), thumb_key(ph)
                icon = self._video if ph.video else self._placeholder
                known = self._icons.get(path)
                if not ph.video and known is not None and known[0] == key and self._known.get(path) == key:
                    icon = known[1]                         # the job does not fetch it again
                    keep[path] = known
                li = QListWidgetItem(icon, f"{caption}\n{organ}" if organ else caption)
                li.setData(Qt.UserRole, path)
                li.setData(Qt.UserRole + 1, label)
                li.setData(Qt.UserRole + 2, key)
                li.setToolTip((f"{label}\n" if label else "") + f"{ph.path}\n{ph.taken}"
                              + (f"\n{organ} (Predlozi fotografija: Potvrdi slučaj ili Dodeli slučaju…)"
                                 if organ else ""))
                if organ:
                    theme.set_item_tone(li, "alarm")
                self.view.addItem(li)
                if keep_place and path in selected:
                    li.setSelected(True)
                if keep_place and path == cur_path:
                    self.view.setCurrentItem(li, QItemSelectionModel.NoUpdate)
            self._icons = keep                              # photos no longer here are forgotten
            self._shown_sig = sig
        finally:
            self.view.setUpdatesEnabled(True)
        if keep_place:
            bar.setValue(pos)

    def _on_thumb(self, token, i, img):
        if token == self._token and i < self.view.count():
            li = self.view.item(i)
            icon = QIcon(QPixmap.fromImage(img))
            li.setIcon(icon)
            key = li.data(Qt.UserRole + 2)
            if key is not None:
                self._icons[li.data(Qt.UserRole)] = (tuple(key), icon)

    def _open_item(self, li):
        path = li.data(Qt.UserRole)
        if _OPENED.first(path):                  # v0.66.3: the same photo is not opened twice within 2 s
            from . import photo_draw as draw_ui  # P13: pictures open in BRPIS with the drawing; videos in Windows
            if not draw_ui.open_photo(self, path, self.case_number):
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))
