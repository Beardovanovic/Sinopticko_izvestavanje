"""„Predlozi” – grossing photos Sinoptik could not file on its own (v0.63.0).

Each photo offered a case (by the active case at the grossing table without a checked camera clock, by time
between two known numbers, by an ex tempore case opened then, by its burst) or filed with sources that disagree
(„sukob”: name says one number, the code another) is listed with a thumbnail, the reason in plain words and the
offered case. Potvrdi / Promeni… / Odbaci decide for the photo, or for its whole burst („ceo niz”, on by
default). Decisions go to the department database (photo_store.photo_assign), show at once on every computer
and are never undone by a new pass. Unconfirmed photos never appear in a case. Nothing is written to the share.

Organ check (part 2): a photo filed to a case whose organ it does not look like („Ne liči na fotografiju dojke,
proveriti”, organ_check.warnings) is listed too, red; Potvrdi keeps it in its case and ends the warning.

Since Bojan's 29 Nov instruction the list also holds photos with no trace at all, and any of them can be given
to a case by hand („Dodeli slučaju…”: the number typed or scanned) or marked „Ne pripada nijednom slučaju”.
The list comes from the department database (photo_store.photo_pending, written by the indexing PC), so it is
the same on every computer. Two more uses of the same list:
  * target – „Dodaj fotografije ovom slučaju…” from the photo panel: photos tied to the open case first, one
    button gives the chosen ones to it;
  * duty – „Obavezno dodeljivanje fotografija” (Administrator): the Makroskop and Grossing workplaces must
    resolve every open photo before they leave a case or close the window; their own photos come first.
"""
from __future__ import annotations

import time
from datetime import datetime

from PySide6.QtCore import QObject, QRunnable, QSize, QThreadPool, Signal
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog, QLabel,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout, QWidget)

from .. import case_lookup, casecode, casenum, organ_check as OC, photo_assign as PA, photo_store
from . import theme

THUMB = 120
ORGAN = OC.WARN_STATUS                  # a filed photo the organ check warns about
STATUS_LABEL = {PA.SUGGESTED: "predlog", PA.CONFLICT: "sukob", PA.NONE: "bez slučaja", ORGAN: "provera organa"}
NUMBER_PROMPT = "Broj slučaja (upišite ga ili skenirajte kod slučaja ili nalepnicu, npr. 1234/26):"


def keys_label(text: str) -> str:
    """'201/2026' (index form) -> '201/26'."""
    return PA.show(PA.keys_parse(text))


def describe(row: dict) -> str:
    """The text of one photo in the list (Serbian)."""
    when = datetime.fromtimestamp(row["taken"]).strftime("%d.%m.%Y. %H:%M:%S") if row["taken"] else "?"
    if row["status"] == ORGAN:
        head = f"PROVERITI ORGAN – sada pod {keys_label(row['filed'])}"
    elif row["status"] == PA.CONFLICT:
        head = f"SUKOB – sada pod {keys_label(row['filed'])}"
    elif row["status"] == PA.NONE or not row["suggest"]:
        head = "Bez slučaja"
    else:
        head = f"Predlog: {keys_label(row['suggest'])}"
    if row.get("own"):
        head += " · snimljeno dok je vaš slučaj bio otvoren"
    reason = row["reason"] or ("nema broja u imenu, koda na fotografiji ni otvorenog slučaja"
                               if row["status"] == PA.NONE else "")
    organ = row.get("organ") or ""
    if organ and reason:
        reason = f"{organ}\n{reason}"
    return f"{head}\n{row['rel']}\n{when} · niz {row['burst']}\n{reason or organ}"


def offered(row: dict) -> str:
    """The case Potvrdi gives a photo: the offered one, or for an organ warning the case it is filed to."""
    return row["filed"] if row["status"] == ORGAN else row["suggest"]


def add_organ_rows(rows: list[dict], warned: list[dict]) -> list[dict]:
    """The organ check's warnings joined to the list: an offered photo gets the warning on its own row, a filed
    photo gets a row of its own. Newest first, as the list."""
    by_rel = {r["rel"]: r for r in rows}
    for w in warned:
        if w["rel"] in by_rel:
            by_rel[w["rel"]]["organ"] = w["organ"]
        elif w["status"] == ORGAN:
            rows.append(w)
    rows.sort(key=lambda r: (-r["taken"], r["rel"]))
    return rows


def number_from(text: str) -> tuple[str | None, str]:
    """('1234/26', '') from a typed number or a scanned code (case code or label), else (None, the reason)."""
    number, why = casenum.check(text)
    if number is not None:
        return number.text(), ""
    scanned = casecode.case_of_code(text)
    return (scanned, "") if scanned else (None, why)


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
    """PS1 (v0.154.0): thumbnails come from the same cache on this computer as the case's photo panel
    (photo_thumbs), so a photo is read from the share once, not again at every decision and every refresh."""

    def __init__(self, token: int, paths: list, sig: _Signals, cache=None):
        super().__init__()
        self.token, self.paths, self.sig, self.cache = token, paths, sig, cache

    def run(self):
        import os
        from . import photo_thumbs
        for i, path in enumerate(self.paths):
            try:
                st = os.stat(path)
                img = photo_thumbs.thumbnail(path, st.st_size, st.st_mtime, THUMB, self.cache)
            except Exception:                        # noqa: BLE001 – a missing or damaged photo: no thumbnail
                continue
            if not img.isNull():
                try:
                    self.sig.thumb.emit(self.token, i, img)
                except RuntimeError:                 # the list is gone
                    return


def _may_assign(user) -> bool:
    try:
        from ..auth import ui_visible
        return bool(ui_visible(user, "photo_assign"))
    except Exception:
        return False


class SuggestionsWidget(QWidget):
    """The list. `root` = photo folder of this computer (for the thumbnails), `db` = the department database.
    target = an open case: „Dodaj ovom slučaju”; duty = the photos „Obavezno dodeljivanje” asks for."""
    decided = Signal()

    def __init__(self, root: str | None, db, user=None, parent=None, target: str | None = None,
                 duty: bool = False):
        super().__init__(parent)
        self.root, self.db, self.user = root, db, user
        self.target = target or None
        self.duty = duty
        self.may_decide = user is None or _may_assign(user)   # permission „gross” (photo_assign); others only look
        self.rows: list[dict] = []
        self.error = ""                         # PS1: why the list could not be read ('' = it was read)
        self._token = 0
        self._thumb_cache = None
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
        self.b_here = QPushButton(f"Dodaj slučaju {self.target}" if self.target else "Dodaj ovom slučaju")
        self.b_here.setToolTip("Izabrane fotografije pripadaju slučaju koji je sada otvoren")
        self.b_here.clicked.connect(self.add_here)
        self.b_here.setVisible(bool(self.target))
        self.b_ok = QPushButton("Potvrdi predlog")
        self.b_ok.setToolTip("Prihvata predloženi slučaj (kod sukoba bira se jedan od brojeva)")
        self.b_ok.clicked.connect(self.confirm)
        self.b_change = QPushButton("Dodeli slučaju…")
        self.b_change.setToolTip("Upišite broj slučaja ili skenirajte kod slučaja ili nalepnicu")
        self.b_change.clicked.connect(self.change)
        self.b_no = QPushButton("Ne pripada nijednom slučaju")
        self.b_no.setToolTip("Fotografija se ne prikazuje ni u jednom slučaju (npr. proba, greška); odluka se pamti")
        self.b_no.clicked.connect(self.reject)
        self.b_reload = QPushButton("Osveži")
        self.b_reload.clicked.connect(self.reload)
        for w in (self.whole, self.b_here, self.b_ok, self.b_change, self.b_no):
            row.addWidget(w)
            if not self.may_decide:
                w.setVisible(False)
        if not self.may_decide:
            ro = QLabel("Samo pregled: fotografije slučajevima dodeljuju korisnici koji rade makroskopiju.")
            ro.setWordWrap(True)
            row.addWidget(ro, 1)
        row.addStretch(1)
        row.addWidget(self.b_reload)
        lay.addLayout(row)
        self.reload()

    # ------------------------------------------------------------ the list
    def _who(self):
        return getattr(self.user, "username", None)

    def load_rows(self) -> list[dict]:
        conn = self.db.conn
        now = time.time()
        if self.duty:
            return photo_store.duty(conn, self._who(), now)
        rows = photo_store.pending(conn, None, now)
        try:
            warned = OC.warnings(conn, now)
        except Exception:
            warned = []
        if self.target:                          # „Dodaj ovom slučaju”: photos without a case only
            warned = [w for w in warned if w["status"] != ORGAN]
        rows = add_organ_rows(rows, warned)
        photo_store.mark_own(conn, rows, self._who(), now)
        if self.target:
            photo_store.tied_to(conn, rows, self.target, now)
            rows.sort(key=lambda r: (not r["tied"], not r["own"], -r["taken"], r["rel"]))
        return rows

    def _path(self, rel: str):
        import os
        from pathlib import Path
        from .. import sources
        if sources.split(rel)[0] is not None:              # v0.66: '3:…' names its photo folder
            got = sources.path_of(rel, sources.PHOTOS)
            return Path(got) if got else None
        return Path(os.path.join(self.root, *rel.split("/"))) if self.root else None

    def reload(self) -> None:
        try:
            self.rows = self.load_rows()
            self.error = ""
        except Exception as e:                   # an older database, the network: never a crash, and never
            self.rows = []                       # „nothing to do” either (PS1): the reason is shown
            self.error = f"{type(e).__name__}: {e}"
        for r in self.rows:
            r["path"] = self._path(r["rel"])
        self._token += 1
        self.list.clear()
        n_conf = sum(r["status"] == PA.CONFLICT for r in self.rows)
        n_organ = sum(bool(r.get("organ")) for r in self.rows)
        n_own = sum(bool(r.get("own")) for r in self.rows)
        if self.error:
            self.head.setText("<b>Spisak fotografija nije mogao da se pročita</b> (baza ili mreža): "
                              f"{self.error}. Pokušajte ponovo dugmetom „Osveži”.")
            theme.set_tone(self.head, "alarm")
        elif not self.rows:
            self.head.setText("Nema fotografija bez slučaja." if self.duty else
                              "Nema predloga ni fotografija bez slučaja: svaka fotografija je razvrstana po imenu, "
                              "kodu ili odluci.")
        elif self.duty:
            self.head.setText(f"<b>{len(self.rows)}</b> fotografija još nema slučaj"
                              + (f" (od toga <b>{n_own}</b> snimljeno dok je vaš slučaj bio otvoren – one su prve)"
                                 if n_own else "")
                              + ". Dodelite svaku slučaju ili označite da ne pripada nijednom slučaju.")
        else:
            self.head.setText((f"Fotografije za slučaj <b>{self.target}</b>: prve su one koje mu verovatno "
                               "pripadaju. " if self.target else "")
                              + f"<b>{len(self.rows)}</b> fotografija čeka odluku"
                              + (f" (od toga <b>{n_conf}</b> sukob)" if n_conf else "")
                              + (f"; <b>{n_organ}</b> ne liči na organ svog slučaja – proveriti" if n_organ else "")
                              + ". Nepotvrđene fotografije se ne prikazuju u slučaju.")
        self.clock.setText(self._clock_text())
        for r in self.rows:
            it = QListWidgetItem(describe(r))
            if r["status"] == PA.CONFLICT or r.get("organ"):
                theme.set_item_tone(it, "alarm")
            it.setToolTip(str(r["path"] or r["rel"]))
            self.list.addItem(it)
        if not self.error:
            theme.set_tone(self.head, None)
        paths = [r["path"] for r in self.rows]
        if self.rows and all(paths):
            if self._thumb_cache is None:
                try:
                    from . import photo_thumbs
                    self._thumb_cache = photo_thumbs.default_cache_dir()
                except Exception:                # noqa: BLE001 – no cache folder: read from the share
                    self._thumb_cache = None
            self._pool.start(_Thumbs(self._token, paths, self._sig, self._thumb_cache))
        self._update_buttons()

    def _clock_text(self) -> str:
        c = photo_store.clock(self.db.conn)
        if not c["anchors"]:
            return ("Sat kamere: još nije upoređen sa računarom za makroskopiju (potrebne su fotografije sa "
                    "brojem snimljene dok je slučaj bio otvoren).")
        minutes = round(c["offset"] / 60)
        sure = "pouzdano" if c["stable"] else "još nepouzdano – aktivan slučaj samo predlaže"
        sign = "+" if minutes >= 0 else "−"
        return (f"Sat kamere: računar je {sign}{abs(minutes)} min u odnosu na kameru ({sure}, "
                f"{c['anchors']} fotografija za proveru).")

    def _on_thumb(self, token: int, i: int, img: QImage) -> None:
        if token == self._token and i < self.list.count():
            self.list.item(i).setIcon(QIcon(QPixmap.fromImage(img)))

    def _update_buttons(self) -> None:
        chosen = self.selected_rows()
        for b in (self.b_here, self.b_change, self.b_no):
            b.setEnabled(bool(chosen))
        self.b_ok.setEnabled(any(r["status"] != PA.NONE and (r["suggest"] or r["filed"]) for r in chosen))
        organ = any(r["status"] == ORGAN for r in chosen)
        self.b_ok.setText("Potvrdi slučaj" if organ and all(r["status"] == ORGAN for r in chosen)
                          else "Potvrdi predlog")
        self.b_ok.setToolTip("Fotografija ostaje u svom slučaju; upozorenje o organu se više ne prikazuje"
                             if organ else "Prihvata predloženi slučaj (kod sukoba bira se jedan od brojeva)")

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
    def _decide(self, rows: list[dict], action: str, number: str | None) -> bool:
        if not self.may_decide:
            return False
        try:
            photo_store.decide(self.db.conn, [r["rel"] for r in rows], action, number, self._who())
        except Exception as e:
            QMessageBox.warning(self, "Fotografije", f"Odluka nije sačuvana: {e}")
            return False
        self.decided.emit()
        self.reload()
        return True

    def confirm(self) -> None:
        rows = [r for r in self.targets() if r["status"] != PA.NONE]
        if not rows:
            return
        cases = {offered(r) for r in rows if r["status"] in (PA.SUGGESTED, ORGAN)}
        conflicts = [r for r in rows if r["status"] == PA.CONFLICT]
        if conflicts or len(cases) != 1:
            choices = []
            for r in rows:
                for c in (conflict_choices(r) if r["status"] == PA.CONFLICT else [keys_label(offered(r))]):
                    if c and c not in choices:
                        choices.append(c)
            number, ok = QInputDialog.getItem(self, "Potvrdi", "Kom slučaju pripadaju izabrane fotografije?",
                                              choices, 0, False)
            if not ok:
                return
        else:
            number = keys_label(next(iter(cases)))
        self._decide(rows, photo_store.CONFIRMED, number)

    def ask_number(self) -> str | None:
        """SB2/PS1 (v0.154.0): the typed or scanned number is looked up and shown as understood („1234/26 –
        šablon, nacrt”) before anything is decided; a number no case has is refused."""
        text, ok = QInputDialog.getText(self, "Dodeli slučaju", NUMBER_PROMPT)
        if not ok:
            return None
        number, why = number_from(text)
        if number is None:
            QMessageBox.warning(self, "Dodeli slučaju", why)
            return None
        try:
            found = case_lookup.find(self.db.conn, number)
        except Exception as e:                  # noqa: BLE001 – the network: nothing is decided
            QMessageBox.warning(self, "Dodeli slučaju", f"Broj nije mogao da se proveri u bazi: {e}")
            return None
        if found is None:
            QMessageBox.warning(self, "Dodeli slučaju", case_lookup.not_found(number))
            return None
        answer = QMessageBox.question(
            self, "Dodeli slučaju",
            f"Upisano ili skenirano: „{text.strip()}”\nRazumljeno kao slučaj: "
            f"{found.understood(getattr(self.db, 'protocols', None))}\n\nDodeliti izabrane fotografije ovom "
            "slučaju?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return number if answer == QMessageBox.Yes else None

    def change(self) -> None:
        rows = self.targets()
        if not rows:
            return
        number = self.ask_number()
        if number:
            self._decide(rows, photo_store.CHANGED, number)

    def add_here(self) -> None:
        rows = self.targets()
        if rows and self.target:
            self._decide(rows, photo_store.CHANGED, self.target)

    def reject(self) -> None:
        rows = self.targets()
        if rows:
            self._decide(rows, photo_store.REJECTED, None)


class SuggestionsDialog(QDialog):
    def __init__(self, root: str | None, db, user=None, parent=None, target: str | None = None,
                 duty: bool = False, why: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Fotografije bez slučaja" if duty else
                            f"Dodaj fotografije slučaju {target}" if target else "Predlozi fotografija")
        self.resize(900, 700)
        lay = QVBoxLayout(self)
        if why:
            note = QLabel(why)
            note.setWordWrap(True)
            theme.set_tone(note, "alarm")
            lay.addWidget(note)
        self.widget = SuggestionsWidget(root, db, user, self, target=target, duty=duty)
        lay.addWidget(self.widget)
        bb = QDialogButtonBox()
        if duty:
            self.b_go = bb.addButton("Nastavi", QDialogButtonBox.AcceptRole)
            bb.addButton("Odustani", QDialogButtonBox.RejectRole)
            bb.accepted.connect(self.accept)
            self.widget.decided.connect(self._update_go)
            self.widget.b_reload.clicked.connect(self._update_go)    # PS1: after „Osveži” too
            self._update_go()
        else:
            bb.addButton(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _update_go(self) -> None:
        open_ = len(self.widget.rows)
        failed = bool(self.widget.error)         # PS1: an unread list is not an empty one
        self.b_go.setEnabled(open_ == 0 and not failed)
        self.b_go.setToolTip("Spisak fotografija nije pročitan; pokušajte ponovo („Osveži”)." if failed else
                             "" if open_ == 0 else f"Još {open_} fotografija nema slučaj.")
