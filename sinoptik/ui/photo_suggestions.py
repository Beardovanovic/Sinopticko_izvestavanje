"""„Predlozi” – grossing photos Sinoptik could not file on its own (v0.59.0).

Each photo offered a case (by the active case at the grossing table without a checked camera clock, by time
between two known numbers, by an ex tempore case opened then, by its burst) or filed with sources that disagree
(„sukob”: name says one number, the code another) is listed with a thumbnail, the reason in plain words and the
offered case. Potvrdi / Promeni… / Odbaci decide for the photo, or for its whole burst („ceo niz”, on by
default). Decisions go to the department database (photo_store.photo_assign), show at once on every computer
and are never undone by a new pass. Unconfirmed photos never appear in a case. Nothing is written to the share.
"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import QIcon, QImage, QImageReader, QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog, QLabel,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout, QWidget)

from .. import casenum, photo_assign as PA, photo_store
from .. import photos as P
from . import theme

THUMB = 120
STATUS_LABEL = {PA.SUGGESTED: "predlog", PA.CONFLICT: "sukob"}


def keys_label(text: str) -> str:
    """'201/2026' (index form) -> '201/26'."""
    return PA.show(PA.keys_parse(text))


def describe(row: dict) -> str:
    """The text of one photo in the list (Serbian)."""
    when = datetime.fromtimestamp(row["taken"]).strftime("%d.%m.%Y. %H:%M:%S") if row["taken"] else "?"
    if row["status"] == PA.CONFLICT:
        head = f"SUKOB – sada pod {keys_label(row['filed'])}"
    else:
        head = f"Predlog: {keys_label(row['suggest'])}"
    return f"{head}\n{row['rel']}\n{when} · niz {row['burst']}\n{row['reason']}"


def conflict_choices(row: dict) -> list[str]:
    """For a „sukob”: every case number one of the sources gives ('201/26', …), the filed one first."""
    out = [keys_label(row["filed"])] if row["filed"] else []
    for part in (row["conflict"] or "").split(";"):
        if "=" in part:
            k = keys_label(part.split("=", 1)[1])
            if k and k not in out:
                out.append(k)
    return out


class _Signals(QObject):
    thumb = Signal(int, int, QImage)


class _Thumbs(QRunnable):
    def __init__(self, token: int, paths: list, sig: _Signals):
        super().__init__()
        self.token, self.paths, self.sig = token, paths, sig

    def run(self):
        for i, path in enumerate(self.paths):
            r = QImageReader(str(path))
            r.setAutoTransform(True)
            size = r.size()
            if size.isValid():
                r.setScaledSize(size.scaled(THUMB, THUMB, Qt.KeepAspectRatio))
            img = r.read()
            if not img.isNull():
                self.sig.thumb.emit(self.token, i, img)


class SuggestionsWidget(QWidget):
    """The list. `root` = photo folder of this computer, `db` = the department database (CaseDB)."""
    decided = Signal()

    def __init__(self, root: str | None, db, user=None, parent=None):
        super().__init__(parent)
        self.root, self.db, self.user = root, db, user
        self.rows: list[dict] = []
        self._token = 0
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._sig = _Signals(self)
        self._sig.thumb.connect(self._on_thumb)
        lay = QVBoxLayout(self)
        self.head = QLabel()
        self.head.setWordWrap(True)
        lay.addWidget(self.head)
        self.clock = QLabel()
        self.clock.setWordWrap(True)
        lay.addWidget(self.clock)
        self.list = QListWidget()
        self.list.setIconSize(QSize(THUMB, THUMB))
        self.list.setSelectionMode(QListWidget.ExtendedSelection)
        self.list.setWordWrap(True)
        self.list.itemSelectionChanged.connect(self._update_buttons)
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.whole = QCheckBox("ceo niz")
        self.whole.setChecked(True)
        self.whole.setToolTip("Odluka važi za sve fotografije iz istog niza (snimljene jedna za drugom)")
        self.b_ok = QPushButton("Potvrdi")
        self.b_ok.setToolTip("Prihvata predloženi slučaj (kod sukoba bira se jedan od brojeva)")
        self.b_ok.clicked.connect(self.confirm)
        self.b_change = QPushButton("Promeni…")
        self.b_change.setToolTip("Upisuje drugi broj slučaja")
        self.b_change.clicked.connect(self.change)
        self.b_no = QPushButton("Odbaci")
        self.b_no.setToolTip("Fotografija ne pripada predloženom slučaju; ostaje nerazvrstana")
        self.b_no.clicked.connect(self.reject)
        self.b_reload = QPushButton("Osveži")
        self.b_reload.clicked.connect(self.reload)
        for w in (self.whole, self.b_ok, self.b_change, self.b_no):
            row.addWidget(w)
        row.addStretch(1)
        row.addWidget(self.b_reload)
        lay.addLayout(row)
        self.reload()

    # ------------------------------------------------------------ the list
    def _index(self):
        return P.FolderIndex.for_root(self.root) if self.root else None

    def reload(self) -> None:
        idx = self._index()
        self.rows = idx.suggestions() if idx is not None else []
        self._token += 1
        self.list.clear()
        if not self.root:
            self.head.setText("Folder fotografija nije podešen.")
        elif not self.rows:
            self.head.setText("Nema predloga: svaka fotografija je razvrstana po imenu, kodu ili potvrdi, "
                              "ili za nju nema nikakvog traga.")
        else:
            n_conf = sum(r["status"] == PA.CONFLICT for r in self.rows)
            self.head.setText(f"<b>{len(self.rows)}</b> fotografija čeka odluku"
                              + (f" (od toga <b>{n_conf}</b> sukob)" if n_conf else "")
                              + ". Nepotvrđene fotografije se ne prikazuju u slučaju.")
        self.clock.setText(self._clock_text(idx))
        for r in self.rows:
            it = QListWidgetItem(describe(r))
            if r["status"] == PA.CONFLICT:
                theme.set_item_tone(it, "alarm")
            it.setToolTip(str(r["path"]))
            self.list.addItem(it)
        if self.rows:
            self._pool.start(_Thumbs(self._token, [r["path"] for r in self.rows], self._sig))
        self._update_buttons()

    @staticmethod
    def _clock_text(idx) -> str:
        try:
            conn = idx._connect() if idx is not None else None
            meta = dict(conn.execute("SELECT key, value FROM photo_meta WHERE key LIKE 'clock_%'").fetchall()) \
                if conn is not None else {}
            if conn is not None:
                conn.close()
        except Exception:
            meta = {}
        if not meta or not int(float(meta.get("clock_anchors", 0))):
            return ("Sat kamere: još nije upoređen sa računarom za makroskopiju (potrebne su fotografije sa "
                    "brojem snimljene dok je slučaj bio otvoren).")
        minutes = round(float(meta.get("clock_offset", 0)) / 60)
        sure = "pouzdano" if meta.get("clock_stable") == "1" else "još nepouzdano – aktivan slučaj samo predlaže"
        sign = "+" if minutes >= 0 else "−"
        return (f"Sat kamere: računar je {sign}{abs(minutes)} min u odnosu na kameru ({sure}, "
                f"{int(float(meta.get('clock_anchors', 0)))} fotografija za proveru).")

    def _on_thumb(self, token: int, i: int, img: QImage) -> None:
        if token == self._token and i < self.list.count():
            self.list.item(i).setIcon(QIcon(QPixmap.fromImage(img)))

    def _update_buttons(self) -> None:
        on = bool(self.list.selectedItems())
        for b in (self.b_ok, self.b_change, self.b_no):
            b.setEnabled(on)

    def selected_rows(self) -> list[dict]:
        return [self.rows[self.list.row(it)] for it in self.list.selectedItems()]

    def targets(self) -> list[dict]:
        """The selected photos, with the rest of their bursts when „ceo niz” is on."""
        chosen = self.selected_rows()
        if self.whole.isChecked():
            bursts = {r["burst"] for r in chosen if r["burst"]}
            chosen += [r for r in self.rows if r["burst"] in bursts and r not in chosen]
        return chosen

    # ------------------------------------------------------------ decisions
    def _who(self):
        return getattr(self.user, "username", None)

    def _decide(self, rows: list[dict], action: str, number: str | None) -> None:
        try:
            photo_store.decide(self.db.conn, [r["rel"] for r in rows], action, number, self._who())
        except Exception as e:
            QMessageBox.warning(self, "Predlozi", f"Odluka nije sačuvana: {e}")
            return
        self.decided.emit()
        self.reload()

    def confirm(self) -> None:
        rows = self.targets()
        if not rows:
            return
        offered = {r["suggest"] for r in rows if r["status"] == PA.SUGGESTED}
        conflicts = [r for r in rows if r["status"] == PA.CONFLICT]
        if conflicts or len(offered) != 1:
            choices = []
            for r in rows:
                for c in (conflict_choices(r) if r["status"] == PA.CONFLICT else [keys_label(r["suggest"])]):
                    if c and c not in choices:
                        choices.append(c)
            number, ok = QInputDialog.getItem(self, "Potvrdi", "Kom slučaju pripadaju izabrane fotografije?",
                                              choices, 0, False)
            if not ok:
                return
        else:
            number = keys_label(next(iter(offered)))
        self._decide(rows, photo_store.CONFIRMED, number)

    def change(self) -> None:
        rows = self.targets()
        if not rows:
            return
        text, ok = QInputDialog.getText(self, "Promeni", "Broj slučaja (npr. 1234/26):")
        if not ok:
            return
        number, why = casenum.check(text)
        if number is None:
            QMessageBox.warning(self, "Promeni", why)
            return
        self._decide(rows, photo_store.CHANGED, number.text())

    def reject(self) -> None:
        rows = self.targets()
        if rows:
            self._decide(rows, photo_store.REJECTED, None)


class SuggestionsDialog(QDialog):
    def __init__(self, root: str | None, db, user=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Predlozi fotografija")
        self.resize(900, 700)
        lay = QVBoxLayout(self)
        self.widget = SuggestionsWidget(root, db, user, self)
        lay.addWidget(self.widget)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
