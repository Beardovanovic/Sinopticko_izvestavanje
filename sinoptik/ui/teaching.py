"""Nastavna zbirka in the windows (the rules are in sinoptik/teaching.py).

- „Nastavna zbirka ▾” on the toolbar of the reporting window: „Dodaj u nastavnu zbirku…” (pathologist,
  Administrator) puts the open, saved case in the collection with a title, diagnosis, organ system, tags, a note and
  the chosen grossing photos and scanned slides of the case; „Nastavna zbirka…” opens the collection.
- The window „Nastavna zbirka”: search by diagnosis (or title), organ system and tag; „Sakrij dijagnozu” hides the
  title, diagnosis, organ system, tags and note of every entry until „Prikaži dijagnozu” (a quiz). An entry shows
  its note, its photos and its slides read only, without the PH number, the patient ID or any date; every text of
  an entry is shown as plain text. Slides are shown without their label: the thumbnail and the preview are the
  processed scan of the tissue only. „Otvori u SlideViewer-u (puna rezolucija)” is offered only to the person who
  added the entry and the Administrator, because SlideViewer shows the label (TE3); everyone else reads why it is
  not there. A picture that is gone says so.
- The person who added an entry and the Administrator see the source case (and open it), change and remove it.
No colours here.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListView, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
                               QTableWidget, QTableWidgetItem, QTextBrowser, QToolButton, QVBoxLayout, QWidget)

from .. import slides as S
from .. import storage
from .. import teaching as T
from . import theme
from . import dbguard
from .lab_window import PlainDialog              # ENT1: Enter in the search never presses „Prikaži dijagnozu”

DB_AWAY = "Baza podataka trenutno nije dostupna. Pokušajte ponovo za trenutak."
ANY_ORGAN = "Svi organski sistemi"
ANY_TAG = "Sve oznake"
HIDDEN = "—"
THUMB = 150                          # photo thumbnails in the collection
SLIDE_THUMB = (110, 220)             # tissue only, upright
PICK_ICON = 96                       # thumbnails in the add dialog


def guarded(parent, title: str, fn, *args, **kw) -> tuple[bool, object]:
    """(True, result) or (False, None) after the user was told why not."""
    try:
        return True, fn(*args, **kw)
    except T.TeachingError as e:
        QMessageBox.warning(parent, title, str(e))
    except storage.Errors:
        QMessageBox.information(parent, title, DB_AWAY)
    return False, None


def _user(win):
    return getattr(win, "user", None)


# ---------------------------------------------------------------- the reporting window: toolbar
def install(win) -> None:
    """„Nastavna zbirka ▾” before „Laboratorija”; shown by apply_role through win._role_options
    (teaching, teaching_add)."""
    menu = QMenu(win)
    a_add = win.a_teach_add = menu.addAction(T.ADD, lambda: add_case(win))
    a_add.setToolTip("Dodaj otvoreni slučaj u nastavnu zbirku (anonimno, sa izabranim fotografijama i preparatima)")
    a_win = win.a_teach_window = menu.addAction(T.WINDOW, lambda: show_window(win))
    btn = win.teach_btn = QToolButton(text="Nastavna zbirka ▾")
    btn.setToolTip("Nastavna zbirka: zanimljivi slučajevi odeljenja, anonimno, pretraga po dijagnozi")
    btn.setMenu(menu)
    btn.setPopupMode(QToolButton.InstantPopup)
    a_btn = win.a_teach = win.toolbar.insertWidget(win.a_lab, btn)
    win._role_options["teaching"] = [a_btn, a_win]
    win._role_options["teaching_add"] = [a_add]


def refresh(win) -> None:
    """„Dodaj u nastavnu zbirku…” is usable on a saved case (after every open, save and new case)."""
    a = getattr(win, "a_teach_add", None)
    if a is not None:
        a.setEnabled(getattr(win, "case_id", None) is not None and not getattr(win, "grossing", False))


# ---------------------------------------------------------------- pictures of the open case
def _is_video(path: str) -> bool:
    from ..photos import VIDEO_EXT
    return os.path.splitext(str(path))[1].lower() in VIDEO_EXT


def case_choices(win, case_number: str, patient_id: str) -> list[dict]:
    """The photos and slides the panels show for the open case (videos and the '?' maybe-slides left out), as
    choices {kind, ref, path, caption, turned, icon}. Captions never carry a number or a date."""
    out = []
    view = getattr(getattr(win, "photo_panel", None), "view", None)
    if view is not None:
        k = 0
        for i in range(view.count()):
            li = view.item(i)
            path = li.data(Qt.UserRole)
            if not path or _is_video(path):
                continue
            k += 1
            lines = (li.text() or "").split("\n")
            head = lines[1] if li.data(Qt.UserRole + 1) and len(lines) > 1 else lines[0]
            out.append({"kind": T.PHOTO, "ref": str(path), "path": str(path), "turned": 0, "icon": li.icon(),
                        "caption": T.safe_caption(head, case_number, patient_id, f"Fotografija {k}")})
    panel = getattr(win, "slide_panel", None)
    sview = getattr(panel, "view", None)
    if sview is not None:
        known, maybe = getattr(panel, "_slides", {}) or {}, getattr(panel, "_maybe", set()) or set()
        k = 0
        for i in range(sview.count()):
            li = sview.item(i)
            folder = li.data(Qt.UserRole)
            sl = known.get(folder)
            if sl is None or folder in maybe:
                continue
            k += 1
            caption = S.describe_code(sl.code) or f"Preparat {k}"
            out.append({"kind": T.SLIDE, "ref": sl.folder, "path": str(sl.path) if sl.path else "",
                        "turned": int(S.shown_turned(sl)), "icon": li.icon(),
                        "caption": T.safe_caption(caption, case_number, patient_id, f"Preparat {k}")})
    return out


# ---------------------------------------------------------------- the add / edit dialog
class EntryDialog(QDialog):
    """Title, diagnosis, organ system, tags, note and the photos and slides to include (ticks)."""

    def __init__(self, title: str, fields: dict, choices: list[dict], chosen: set | None = None,
                 organs: list[str] = (), parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 720)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.title = QLineEdit(fields.get("title", ""))
        self.title.setMaxLength(T.MAX_TITLE)
        self.diagnosis = QLineEdit(fields.get("diagnosis", ""))
        self.diagnosis.setMaxLength(T.MAX_DIAGNOSIS)
        self.organ = QComboBox()
        self.organ.setEditable(True)
        self.organ.addItems(sorted(set(o for o in organs if o), key=T.fold))
        self.organ.setCurrentText(fields.get("organ", ""))
        self.tags = QLineEdit(fields.get("tags", ""))
        self.tags.setPlaceholderText("npr. retko, diferencijalna dijagnoza, imunohistohemija (razdvojeno zarezom)")
        self.note = QPlainTextEdit(fields.get("note", ""))
        self.note.setPlaceholderText("Nastavna napomena: šta je poučno u ovom slučaju")
        self.note.setFixedHeight(110)
        form.addRow("Naslov:", self.title)
        form.addRow("Dijagnoza:", self.diagnosis)
        form.addRow("Organski sistem:", self.organ)
        form.addRow("Oznake:", self.tags)
        form.addRow("Napomena:", self.note)
        lay.addLayout(form)
        anon = QLabel("Zbirka je anonimna: bez broja slučaja, ID pacijenta i datuma u tekstu.")
        anon.setWordWrap(True)
        lay.addWidget(anon)
        chosen = set() if chosen is None else chosen
        self.choices = choices
        self.photos = self._list([c for c in choices if c["kind"] == T.PHOTO], chosen)
        self.slides = self._list([c for c in choices if c["kind"] == T.SLIDE], chosen)
        lay.addWidget(QLabel("<b>Fotografije</b>"))
        warn = self.photo_warning = QLabel(T.PHOTO_WARNING)
        warn.setWordWrap(True)
        theme.set_tone(warn, "warn")
        lay.addWidget(warn)
        lay.addWidget(self.photos if self.photos.count() else QLabel("Slučaj nema fotografija."), 1)
        lay.addWidget(QLabel("<b>Preparati</b> (u zbirci se prikazuju bez nalepnice)"))
        lay.addWidget(self.slides if self.slides.count() else QLabel("Slučaj nema skeniranih preparata."), 1)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText("Sačuvaj")
        bb.button(QDialogButtonBox.Cancel).setText("Odustani")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    @staticmethod
    def _list(choices: list[dict], chosen: set) -> QListWidget:
        lw = QListWidget()
        lw.setViewMode(QListView.IconMode)
        lw.setIconSize(QSize(PICK_ICON, PICK_ICON))
        lw.setResizeMode(QListView.Adjust)
        lw.setWordWrap(True)
        lw.setSpacing(4)
        for c in choices:
            text = c["caption"] + ("" if c.get("available", True) else f"\n({T.NOT_AVAILABLE})")
            li = QListWidgetItem(text)
            icon = c.get("icon")
            if isinstance(icon, QIcon) and not icon.isNull():
                li.setIcon(icon)
            li.setFlags(li.flags() | Qt.ItemIsUserCheckable)
            li.setCheckState(Qt.Checked if (c["kind"], c["ref"]) in chosen else Qt.Unchecked)
            li.setData(Qt.UserRole, (c["kind"], c["ref"]))
            lw.addItem(li)
        return lw

    def fields(self) -> dict:
        return {"title": self.title.text(), "diagnosis": self.diagnosis.text(), "organ": self.organ.currentText(),
                "tags": self.tags.text(), "note": self.note.toPlainText()}

    def chosen_items(self) -> list[dict]:
        picked = set()
        for lw in (self.photos, self.slides):
            for i in range(lw.count()):
                li = lw.item(i)
                if li.checkState() == Qt.Checked:
                    picked.add(tuple(li.data(Qt.UserRole)))
        return [{k: c[k] for k in ("kind", "ref", "path", "caption", "turned")}
                for c in self.choices if (c["kind"], c["ref"]) in picked]


def _organs(win_or_protocols, conn) -> list[str]:
    protocols = getattr(win_or_protocols, "protocols", win_or_protocols) or {}
    cats = {getattr(p, "category", "") for p in protocols.values()}
    try:
        cats |= set(T.organs(conn))
    except storage.Errors:
        pass
    return sorted((c for c in cats if c), key=T.fold)


def add_case(win) -> int | None:
    """„Dodaj u nastavnu zbirku…” for the open case; returns the new entry's id."""
    user = _user(win)
    if not T.may_add(user):
        return None
    if getattr(win, "case_id", None) is None:
        QMessageBox.information(win, T.TITLE, "Sačuvajte slučaj pre dodavanja u nastavnu zbirku.")
        return None
    try:
        case = win.db.get(win.case_id) or {}
        defaults = T.case_defaults(win.db.conn, win.protocols, win.case_id)
    except storage.Errors:
        QMessageBox.information(win, T.TITLE, DB_AWAY)
        return None
    number, pid = case.get("case_number") or "", case.get("patient_id") or ""
    choices = case_choices(win, number, pid)
    dlg = EntryDialog(f"{T.ADD.rstrip('…')} – {number}", defaults, choices, None,
                      _organs(win, win.db.conn), win)
    while True:
        if dlg.exec() != QDialog.Accepted:
            return None
        ok, eid = guarded(win, T.TITLE, T.add, win.db.conn, win.case_id, dlg.fields(), dlg.chosen_items(), user)
        if ok:
            win.statusBar().showMessage("Slučaj je dodat u nastavnu zbirku.", 5000)
            w = getattr(win, "_teach_window", None)
            if w is not None:
                w.reload()
            return eid


# ---------------------------------------------------------------- thumbnails (background)
def tissue_image(slide_dir: Path, turned: bool, small: bool = True) -> QImage:
    """The processed scan of the slide cropped to the tissue, turned upright: never the label, the whole glass or
    the macro photo (they show the case number). small: the thumbnail's level (the preview's level if missing)."""
    from .slides import THUMB_SCAN_SIDE, _tissue_box, scan_image
    scan, _ = scan_image(slide_dir, THUMB_SCAN_SIDE) if small else (QImage(), {})
    if scan.isNull():
        scan, _ = scan_image(slide_dir)
    if scan.isNull():
        return scan
    if turned:
        scan = scan.transformed(QTransform().rotate(180))
    return scan.copy(_tissue_box(scan))


def slide_thumb(slide_dir: Path, turned: bool, cache: Path | None, size=SLIDE_THUMB) -> QImage:
    key = f"{slide_dir}|tissue-only|{180 if turned else 0}|{size[0]}x{size[1]}"
    cached = cache / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".jpg") if cache else None
    if cached is not None and cached.is_file():
        img = QImage(str(cached))
        if not img.isNull():
            return img
    tissue = tissue_image(slide_dir, turned)
    if tissue.isNull():
        return tissue
    w, h = size
    out = QImage(w, h, QImage.Format_RGB888)
    out.fill(Qt.white)                            # paper: the slide image itself, the same in both looks
    tis = tissue.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    p = QPainter(out)
    p.drawImage((w - tis.width()) // 2, (h - tis.height()) // 2, tis)
    p.end()
    if cached is not None:
        try:
            cached.parent.mkdir(parents=True, exist_ok=True)
            out.save(str(cached), "JPG", 90)
        except OSError:
            pass
    return out


class _Signals(QObject):
    thumb = Signal(int, str, int, QImage)         # token, kind, index, picture
    missing = Signal(int, str, int)               # token, kind, index (the picture is gone)


class _Seen:
    """What the thumbnail jobs of one window learned: the token of the entry now shown (a job of an earlier entry
    stops at its next picture) and, per (token, kind, index), whether the picture is still there. Plain Python
    object, shared with the worker thread (single assignments, no lock needed)."""

    def __init__(self):
        self.token = 0
        self.available: dict[tuple, bool] = {}


class _ThumbJob(QRunnable):
    def __init__(self, token: int, its: list[dict], sig: _Signals, seen: _Seen | None = None):
        super().__init__()
        self.token, self.sig, self.seen = token, sig, seen
        self.its = [dict(it) for it in its]

    def stale(self) -> bool:
        return self.seen is not None and self.seen.token != self.token

    def run(self):
        from . import photo_thumbs
        from .slides import default_cache_dir
        n = {T.PHOTO: 0, T.SLIDE: 0}
        for it in self.its:
            if self.stale():                          # another entry is open now: the rest is not wanted (TE1)
                return
            kind = it["kind"]
            i = n[kind]
            n[kind] += 1
            try:
                there = T.item_available(it)
                if self.seen is not None:
                    self.seen.available[(self.token, kind, i)] = there
                if not there:
                    self.sig.missing.emit(self.token, kind, i)
                    continue
                p = T.item_path(it)
                if kind == T.PHOTO:
                    st = p.stat()
                    img = photo_thumbs.thumbnail(p, st.st_size, st.st_mtime, THUMB, photo_thumbs.default_cache_dir())
                else:
                    img = slide_thumb(p, bool(it["turned"]), default_cache_dir())
            except Exception:                         # noqa: BLE001 - an unreadable picture: no thumbnail
                continue
            if not img.isNull():
                self.sig.thumb.emit(self.token, kind, i, img)


def _read_picture(it: dict) -> tuple[bool, QImage]:
    """(still there, picture) of one item, read in a worker thread; a null picture when it cannot be read."""
    if not T.item_available(it):
        return False, QImage()
    p = T.item_path(it)
    if it["kind"] == T.PHOTO:
        from . import photo_thumbs
        return True, photo_thumbs.read_scaled(p, 3000)
    return True, tissue_image(p, bool(it["turned"]), small=False)


def _alive(w) -> bool:
    """False when the widget was closed (and deleted) before a worker's result came back."""
    try:
        from shiboken6 import isValid
        return isValid(w)
    except ImportError:                               # pragma: no cover - shiboken6 ships with PySide6
        return True


# ---------------------------------------------------------------- viewing one picture
class PictureDialog(QDialog):
    """A photo, or a slide's tissue at low zoom, zoomable; nothing that names the case (no path, no date)."""

    def __init__(self, it: dict, parent=None, full_viewer: bool = False):
        super().__init__(parent)
        from .slides import _ZoomView
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.it = it
        self.full_viewer = full_viewer               # TE3: SlideViewer only for who already sees the source case
        is_slide = it["kind"] == T.SLIDE
        self.setWindowTitle(f"{T.TITLE} – {'preparat' if is_slide else 'fotografija'}: {it.get('caption') or ''}")
        self.resize(1000, 760)
        lay = QVBoxLayout(self)
        self.view = _ZoomView()
        lay.addWidget(self.view, 1)
        self.state = QLabel("")
        lay.addWidget(self.state)
        row = QHBoxLayout()
        for text, fn in (("−", lambda: self.view.zoom(0.8)), ("+", lambda: self.view.zoom(1.25)),
                         ("Ceo prikaz", self.view.fit), ("Okreni 180°", self.turn)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        self.viewer_btn = None
        self.viewer_note = None
        if is_slide:
            note = self.viewer_note = QLabel(T.VIEWER_NOTE if full_viewer else T.NO_VIEWER_NOTE)
            note.setTextFormat(Qt.PlainText)
            note.setWordWrap(True)
            row.addWidget(note, 1)
            if full_viewer:
                b = self.viewer_btn = QPushButton("Otvori u SlideViewer-u (puna rezolucija)")
                b.setToolTip(T.VIEWER_NOTE)
                b.clicked.connect(self.open_viewer)
                row.addWidget(b)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.close)
        row.addWidget(close)
        lay.addLayout(row)
        self.img = QImage()
        self.load()

    def load(self) -> None:
        """Reads the picture in a worker thread (TE1): a large photo or a slide scan on a slow share must not hold
        the window. The dialog shows "Učitava se…" until it arrives."""
        self.state.setText("Učitava se…")
        it = dict(self.it)
        dbguard.run(lambda: _read_picture(it), self._loaded, self._load_failed, where="nastavna zbirka – slika")

    def _loaded(self, result) -> None:
        if not _alive(self):
            return
        there, img = result
        if not there:
            self.state.setText(f"Ova {'slika preparata' if self.it['kind'] == T.SLIDE else 'fotografija'} "
                               f"{T.NOT_AVAILABLE}.")
            if self.viewer_btn is not None:
                self.viewer_btn.setEnabled(False)
            return
        if img.isNull():
            self.state.setText("Slika ne može da se pročita.")
            return
        self.state.setText("")
        self.img = img
        self.view.set_image(img)

    def _load_failed(self, _text) -> None:
        if _alive(self):
            self.state.setText("Slika ne može da se pročita.")

    def turn(self) -> None:
        if not self.img.isNull():
            self.img = self.img.transformed(QTransform().rotate(180))
            self.view.set_image(self.img)

    def open_viewer(self) -> None:
        if not self.full_viewer:                      # TE3: never the label for an anonymous viewer
            return
        from .slides import open_in_viewer
        viewer = None
        try:
            viewer = self.parent().viewer_program() if hasattr(self.parent(), "viewer_program") else None
        except Exception:                             # noqa: BLE001
            viewer = None
        p = T.item_path(self.it)
        if p is not None:
            open_in_viewer(self, p, viewer)


# ---------------------------------------------------------------- the collection window
class CollectionWindow(PlainDialog):
    """„Nastavna zbirka”: search, list, and the open entry read only."""

    COLS = ("Naslov", "Dijagnoza", "Organski sistem", "Oznake", "Slike")

    def __init__(self, db, protocols: dict, user=None, parent=None, open_case=None, case_choices_fn=None,
                 viewer=None):
        super().__init__(parent)
        self.db, self.protocols, self.user, self.open_case = db, protocols, user, open_case
        self.case_choices_fn = case_choices_fn       # (case_id) -> the open case's choices, or [] when not open
        self._viewer = viewer
        self.rows: list[dict] = []
        self.revealed: set[int] = set()
        self.current: dict | None = None
        self.current_items: list[dict] = []
        self._token = 0
        self._seen = _Seen()                         # what the thumbnail jobs learned (TE1)
        self._sig = _Signals()                       # no parent: a late thumbnail never reaches a closed window
        self._sig.thumb.connect(self._on_thumb)
        self._sig.missing.connect(self._on_missing)
        self.setWindowTitle(T.TITLE)
        self.resize(1250, 800)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Pretraga po dijagnozi ili naslovu")
        self.search.setClearButtonEnabled(True)
        dbguard.on_typing(self, self.search, self.reload)   # one search per pause in typing (TE1)
        self.organ = QComboBox()
        self.organ.currentIndexChanged.connect(lambda _i: self.reload())
        self.tag = QComboBox()
        self.tag.currentIndexChanged.connect(lambda _i: self.reload())
        self.hide_dx = QCheckBox(T.HIDE)
        self.hide_dx.setToolTip("Kviz: naslov, dijagnoza i napomena se ne vide dok se ne pritisne „Prikaži dijagnozu”")
        self.hide_dx.toggled.connect(self._hide_toggled)
        self.b_show = QPushButton(T.SHOW)
        self.b_show.clicked.connect(self.reveal)
        top.addWidget(self.search, 2)
        top.addWidget(self.organ, 1)
        top.addWidget(self.tag, 1)
        top.addWidget(self.hide_dx)
        top.addWidget(self.b_show)
        lay.addLayout(top)
        split = QSplitter(Qt.Horizontal)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(list(self.COLS))
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().hide()
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._selected)
        split.addWidget(self.table)
        side = QWidget()
        sl = QVBoxLayout(side)
        self.l_title = QLabel()
        self.l_title.setWordWrap(True)
        bold = self.l_title.font()
        bold.setBold(True)
        self.l_title.setFont(bold)
        self.l_dx = QLabel()
        self.l_dx.setWordWrap(True)
        self.l_dx.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.l_meta = QLabel()
        self.l_meta.setWordWrap(True)
        self.note = QTextBrowser()
        self.note.setMaximumHeight(140)
        sl.addWidget(self.l_title)
        sl.addWidget(self.l_dx)
        sl.addWidget(self.l_meta)
        sl.addWidget(self.note)
        sl.addWidget(QLabel("<b>Fotografije</b>"))
        self.photos = self._thumbs(QSize(THUMB, THUMB))
        sl.addWidget(self.photos, 1)
        sl.addWidget(QLabel("<b>Preparati</b> (sken tkiva, bez nalepnice; dvoklik: pregled)"))
        self.slides = self._thumbs(QSize(*SLIDE_THUMB))
        sl.addWidget(self.slides, 1)
        self.l_missing = QLabel()
        self.l_missing.setWordWrap(True)
        theme.set_tone(self.l_missing, "warn")
        self.l_missing.hide()
        sl.addWidget(self.l_missing)
        src = QHBoxLayout()
        self.l_source = QLabel()
        self.l_source.setWordWrap(True)
        for lab in (self.l_title, self.l_dx, self.l_meta, self.l_source):
            lab.setTextFormat(Qt.PlainText)          # TE3: what a user typed is never read as markup
        self.b_open = QPushButton("Otvori izvorni slučaj")
        self.b_open.clicked.connect(self.open_source)
        src.addWidget(self.l_source, 1)
        src.addWidget(self.b_open)
        sl.addLayout(src)
        split.addWidget(side)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        lay.addWidget(split, 1)
        row = QHBoxLayout()
        self.count = QLabel()
        row.addWidget(self.count)
        row.addStretch(1)
        self.b_edit = QPushButton("Izmeni…")
        self.b_edit.clicked.connect(self.edit)
        self.b_remove = QPushButton("Ukloni iz zbirke")
        self.b_remove.clicked.connect(self.remove)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.close)
        for b in (self.b_edit, self.b_remove, close):
            row.addWidget(b)
        lay.addLayout(row)
        self.photos.itemDoubleClicked.connect(lambda li: self.open_item(T.PHOTO, self.photos.row(li)))
        self.slides.itemDoubleClicked.connect(lambda li: self.open_item(T.SLIDE, self.slides.row(li)))
        try:
            from .. import live
            from . import live as live_ui
            live_ui.shared(db).changed.connect(lambda areas: self._live(areas, live.TEACHING))
        except Exception:                             # noqa: BLE001 - no live refresh (tests without a timer)
            pass
        self.load_filters()
        self.reload()

    def viewer_program(self):
        return self._viewer() if callable(self._viewer) else self._viewer

    @staticmethod
    def _thumbs(size: QSize) -> QListWidget:
        lw = QListWidget()
        lw.setViewMode(QListView.IconMode)
        lw.setIconSize(size)
        lw.setResizeMode(QListView.Adjust)
        lw.setMovement(QListView.Static)
        lw.setWordWrap(True)
        lw.setSpacing(4)
        return lw

    def _live(self, areas, area) -> None:
        if area in areas:
            try:
                self.load_filters()
                self.reload()
            except RuntimeError:                      # the window was closed
                pass

    # -------------------------------------------------------- list
    def load_filters(self) -> None:
        for combo, first, values in ((self.organ, ANY_ORGAN, T.organs), (self.tag, ANY_TAG, T.all_tags)):
            keep = combo.currentData()
            try:
                vals = values(self.db.conn)
            except storage.Errors:
                vals = []
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(first, "")
            for v in vals:
                combo.addItem(v, v)
            i = combo.findData(keep) if keep else 0
            combo.setCurrentIndex(max(i, 0))
            combo.blockSignals(False)

    def hidden(self, e: dict | None) -> bool:
        return e is not None and self.hide_dx.isChecked() and e["id"] not in self.revealed

    def reload(self) -> None:
        dbguard.settle(self)
        keep = self.current["id"] if self.current else None
        try:
            self.rows = T.search(self.db.conn, self.search.text(), self.organ.currentData() or "",
                                 self.tag.currentData() or "")
        except storage.Errors:
            self.rows = []
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.rows))
        for r, e in enumerate(self.rows):
            hide = self.hidden(e)
            pics = f"{e['n_photos']} foto · {e['n_slides']} prep."
            vals = (f"Slučaj {len(self.rows) - r}" if hide else e["title"], HIDDEN if hide else e["diagnosis"],
                    HIDDEN if hide else e["organ"], HIDDEN if hide else e["tags"], pics)   # TE3: quiz
            for c, v in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(v))
        self.table.blockSignals(False)
        self.count.setText(f"{len(self.rows)} u zbirci" + (" (pretraga)" if self.search.text().strip()
                                                           or self.organ.currentData() or self.tag.currentData()
                                                           else ""))
        row = next((i for i, e in enumerate(self.rows) if e["id"] == keep), 0 if self.rows else -1)
        if row >= 0:
            self.table.selectRow(row)
        self._selected()

    def _hide_toggled(self, _on: bool) -> None:
        self.revealed.clear()
        self.reload()

    def reveal(self) -> None:
        if self.current is not None:
            self.revealed.add(self.current["id"])
            self.reload()

    # -------------------------------------------------------- the open entry
    def _selected(self) -> None:
        sel = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        row = sel[0].row() if sel else -1
        self.current = self.rows[row] if 0 <= row < len(self.rows) else None
        self.show_entry()

    def show_entry(self) -> None:
        e = self.current
        self._token += 1
        self._seen.token = self._token               # a thumbnail job of the previous entry stops (TE1)
        self._seen.available.clear()
        self.photos.clear()
        self.slides.clear()
        self.l_missing.hide()
        self.missing: dict[str, set] = {T.PHOTO: set(), T.SLIDE: set()}
        mine = T.may_edit(e, self.user)
        self.b_edit.setVisible(mine)
        self.b_remove.setVisible(mine)
        if e is None:
            for w in (self.l_title, self.l_dx, self.l_meta, self.l_source):
                w.setText("")
            self.note.clear()
            self.b_open.hide()
            self.b_show.setEnabled(False)
            self.current_items = []
            return
        hide = self.hidden(e)
        self.b_show.setEnabled(hide)
        self.l_title.setText(HIDDEN if hide else (e["title"] or ""))
        self.l_dx.setText("Dijagnoza: " + (f"{HIDDEN} (pritisnite „{T.SHOW}”)" if hide else (e["diagnosis"] or "")))
        if hide:                                      # TE3: the quiz hides the organ system and the tags too
            self.l_meta.setText("Organski sistem i oznake: " + HIDDEN)
        else:
            meta = [f"Organski sistem: {e['organ']}" if e["organ"] else "",
                    f"Oznake: {e['tags']}" if e["tags"] else ""]
            self.l_meta.setText(" · ".join(m for m in meta if m))
        self.note.setPlainText("" if hide else e["note"])
        try:
            self.current_items = T.items(self.db.conn, e["id"])
            source, exists = T.source_info(self.db.conn, e, self.user)
        except storage.Errors:
            self.current_items, source, exists = [], "", False
        self.l_source.setText(source)
        self.l_source.setVisible(bool(source))
        self.b_open.setVisible(exists and self.open_case is not None)       # TE3: on the data, not on the words
        for it in self.current_items:
            lw = self.photos if it["kind"] == T.PHOTO else self.slides
            lw.addItem(QListWidgetItem(it["caption"] or ""))
        QThreadPool.globalInstance().start(_ThumbJob(self._token, self.current_items, self._sig, self._seen))

    def _on_thumb(self, token, kind, i, img) -> None:
        if token != self._token:
            return
        lw = self.photos if kind == T.PHOTO else self.slides
        if i < lw.count():
            lw.item(i).setIcon(QIcon(QPixmap.fromImage(img)))

    def _on_missing(self, token, kind, i) -> None:
        if token != self._token:
            return
        lw = self.photos if kind == T.PHOTO else self.slides
        if i < lw.count():
            li = lw.item(i)
            li.setText(f"{li.text()}\n({T.NOT_AVAILABLE})")
            theme.set_item_tone(li, "warn")
        self.missing[kind].add(i)
        n_ph, n_sl = len(self.missing[T.PHOTO]), len(self.missing[T.SLIDE])
        bits = [f"{n_ph} fotografija" if n_ph else "", f"{n_sl} preparata" if n_sl else ""]
        self.l_missing.setText(f"Nije više dostupno: {' i '.join(b for b in bits if b)} (premešteno ili obrisano, "
                               "ili računar sa folderom nije uključen).")
        self.l_missing.show()

    def _kind_items(self, kind: str) -> list[dict]:
        return [it for it in self.current_items if it["kind"] == kind]

    def open_item(self, kind: str, i: int) -> PictureDialog | None:
        its = self._kind_items(kind)
        if not 0 <= i < len(its):
            return None
        d = PictureDialog(its[i], self, full_viewer=T.may_open_viewer(self.current, self.user))
        d.show()
        return d

    # -------------------------------------------------------- the adder and the Administrator
    def open_source(self) -> None:
        if self.current is not None and self.open_case is not None and T.sees_source(self.current, self.user):
            self.open_case(self.current["case_id"])

    def edit(self) -> None:
        e = self.current
        if e is None or not T.may_edit(e, self.user):
            return
        have = []
        n = {T.PHOTO: 0, T.SLIDE: 0}
        for it in self.current_items:
            c = {k: it[k] for k in ("kind", "ref", "path", "caption", "turned")}
            i = n[it["kind"]]
            n[it["kind"]] += 1
            # what the thumbnail job already learned; only a picture it has not reached yet is looked at here (TE1)
            known = self._seen.available.get((self._token, it["kind"], i))
            c["available"] = T.item_available(it) if known is None else known
            have.append(c)
        extra = self.case_choices_fn(e["case_id"]) if self.case_choices_fn else []
        known = {(c["kind"], c["ref"]) for c in have}
        for c in extra:
            key = (c["kind"], c["ref"])
            if key in known:
                for h in have:
                    if (h["kind"], h["ref"]) == key and c.get("icon") is not None:
                        h["icon"] = c["icon"]
            else:
                have.append(c)
        have.sort(key=lambda c: c["kind"] != T.PHOTO)
        dlg = EntryDialog(f"{T.TITLE} – izmena", e, have, known, _organs(self.protocols, self.db.conn), self)
        while dlg.exec() == QDialog.Accepted:
            ok, _ = guarded(self, T.TITLE, T.update, self.db.conn, e["id"], dlg.fields(), dlg.chosen_items(),
                            self.user)
            if ok:
                self.load_filters()
                self.reload()
                return

    def remove(self) -> None:
        e = self.current
        if e is None or not T.may_edit(e, self.user):
            return
        if QMessageBox.question(self, T.TITLE, f"Ukloniti „{e['title']}” iz nastavne zbirke? Slike i preparati ostaju "
                                "gde jesu.") != QMessageBox.Yes:
            return
        ok, _ = guarded(self, T.TITLE, T.remove, self.db.conn, e["id"], self.user)
        if ok:
            self.current = None
            self.load_filters()
            self.reload()

    def closeEvent(self, ev):
        self._token += 1                              # thumbnails still on the way are dropped
        self._seen.token = self._token
        super().closeEvent(ev)


def show_window(win) -> CollectionWindow | None:
    if not T.may_view(_user(win)):
        return None
    w = getattr(win, "_teach_window", None)
    if w is None:
        def open_case(cid):
            if cid != win.case_id:
                if not win._confirm_discard():
                    return
                win.open_case(cid)
            win.raise_()
            win.activateWindow()

        def choices(cid):
            if getattr(win, "case_id", None) != cid:
                return []
            try:
                case = win.db.get(cid) or {}
            except storage.Errors:
                return []
            return case_choices(win, case.get("case_number") or "", case.get("patient_id") or "")

        def viewer():                                 # Podešavanja → Program za preparate (SlideViewer)…
            return getattr(getattr(win, "slide_panel", None), "viewer", None)
        w = win._teach_window = CollectionWindow(win.db, win.protocols, _user(win), win, open_case=open_case,
                                                 case_choices_fn=choices, viewer=viewer)
        w.setModal(False)
    else:
        w.user = _user(win)
        w.load_filters()
        w.reload()
    w.show()
    w.raise_()
    w.activateWindow()
    return w
