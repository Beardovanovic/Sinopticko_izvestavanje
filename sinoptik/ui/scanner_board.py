"""„Narudžbenice za skener” (v0.62.0): the board of the Skener workplace.

One yellow card per newly scanned slide the reading could not file (scanner_orders.py): the label as the reading
left it, the scan time and the rack position, why it was not filed and what each reader read. The operator at
the scanner rescans the slide, turns the label and reads it again, types or scans the case number, or marks
„Ne može se utvrditi” with a note (the slide then stays in Nerazvrstani for a pathologist). A card whose slide
got its number another way (a pathologist assigned it, a new reading filed it) disappears at the next refresh,
without a notice. Finished orders are listed on the right; nothing here is printed.

On the Skener PC this board is the whole program for everyone but the Administrator, who opens it from
Fotografije/Sken in the reporting window.

Hitno (part B, schema 21): a pathologist or the Administrator marks a card „Označi kao hitno”; it turns red with
HITNO and stands on top of the board of every Skener computer (scanner_orders.set_hitno). Others see the mark.
"""
from __future__ import annotations

from datetime import datetime, timezone
from html import escape as esc

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QImage, QKeySequence, QPixmap, QTransform
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QMessageBox, QPushButton, QScrollArea, QSplitter, QToolBar, QVBoxLayout,
                               QWidget)

from .. import case_lookup, live, ocr3, storage, workplace
from . import dbguard
from .. import hitno as H
from .. import scanner_orders as O
from .. import slides as S
from ..auth import ui_visible
from . import hitno as hitno_ui
from . import theme

TITLE = "Narudžbenice za skener"
DB_AWAY = "Baza trenutno nije dostupna, pa izmena nije sačuvana. Pokušajte ponovo za nekoliko trenutaka."
LABEL_W, LABEL_H = 300, 150


def _when(at: str | None) -> str:
    """'2026-11-30T08:01:00' (local) or '…Z' (UTC) -> '30.11. 08:01'."""
    if not at:
        return ""
    try:
        dt = datetime.fromisoformat(at.replace("Z", "+00:00"))
    except ValueError:
        return at
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt.strftime("%d.%m. %H:%M")


def _number(text: str) -> str | None:
    """A typed number or a scanned case code ('10741 / 26', '10741&26') as '10741/26'; None when it is none."""
    from .. import casecode
    text = (text or "").strip()
    return S.normalise_case(text) or casecode.parse_scan(text)


def readings_line(r: dict) -> str:
    def one(v):
        return esc(v) if v else "—"
    return (f"RapidOCR: {one(r.get('a'))} · Tesseract: {one(r.get('b'))} · "
            f"{ocr3.ENGINE_NAME}: {one(r.get('c'))}")


def finished_line(o: dict) -> str:
    who = o.get("done_by") or ""
    what = o.get("how") or ""
    if o.get("case_number"):
        what += f" {o['case_number']}"
    if o.get("note"):
        what += f" – {o['note']}"
    return f"{_when(o.get('done_at'))}  {S.slot(o['folder']) or o['folder']}: {what} ({who})"


class OrderCard(QFrame):
    """One open order. Buttons follow who is signed in (scanner_orders.may_assign)."""

    def __init__(self, order: dict, board: "ScannerBoard"):
        super().__init__()
        self.order, self.board, self.turn = order, board, 0
        self.folder = order["folder"]
        self.read_case: str | None = None
        self.read_code: str | None = None
        self.setObjectName("labCard")
        self.setProperty("state", "ordered")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        self.picture = QLabel("nema slike nalepnice")
        self.picture.setFixedSize(LABEL_W, LABEL_H)
        self.picture.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.picture)
        self._image = QImage.fromData(order["label"]) if order.get("label") else QImage()
        self._show_picture()

        col = QVBoxLayout()
        col.setSpacing(3)
        top = QHBoxLayout()
        number = QLabel(esc(S.slot(self.folder) or "preparat"))
        number.setObjectName("labNumber")
        top.addWidget(number)
        top.addWidget(QLabel(f"skeniran {esc(_when(order.get('scanned')) or '?')}"))
        self.badge = hitno_ui.badge()
        top.addWidget(self.badge)
        top.addStretch(1)
        col.addLayout(top)
        name = QLabel(esc(self.folder))
        name.setObjectName("labTag")
        name.setTextInteractionFlags(Qt.TextSelectableByMouse)
        col.addWidget(name)
        col.addWidget(QLabel(f"<b>{esc(order['reason'].capitalize())}</b>"))
        col.addWidget(QLabel(readings_line(order.get("readings") or {})))
        self.result = QLabel("")
        self.result.setWordWrap(True)
        col.addWidget(self.result)

        row = QHBoxLayout()
        self.turn_btn = QPushButton("Okreni 90°")
        self.turn_btn.clicked.connect(self.turn_label)
        self.read_btn = QPushButton("Pročitaj ponovo ovako")
        self.read_btn.clicked.connect(self.read_again)
        self.case_edit = QLineEdit()
        self.case_edit.setPlaceholderText("broj slučaja, npr. 10741/26 (ili skenirajte kod)")
        self.case_edit.returnPressed.connect(self.give_number)
        self.case_edit.setProperty("takesScans", True)   # P9: a scan while typing here fills this field
        self.assign_btn = QPushButton("Dodeli")
        self.assign_btn.setProperty("primary", True)  # drawn as the main button where the look has one (Skener)
        self.assign_btn.clicked.connect(self.give_number)
        for w in (self.turn_btn, self.read_btn, self.case_edit, self.assign_btn):
            row.addWidget(w)
        col.addLayout(row)
        # SB2 (v0.154.0): what the typed or scanned number is understood as, beside the label picture
        self.found = QLabel("")
        self.found.setWordWrap(True)
        col.addWidget(self.found)
        self.case_edit.textChanged.connect(self.show_found)
        row2 = QHBoxLayout()
        self.rescan_btn = QPushButton("Ponovo skeniran")
        self.rescan_btn.setToolTip("Preparat je skeniran još jednom; nov sken se čita sam")
        self.rescan_btn.clicked.connect(self.rescanned)
        self.cannot_btn = QPushButton("Ne može se utvrditi…")
        self.cannot_btn.setToolTip("Preparat ostaje u Nerazvrstanim za patologa; upišite zašto")
        self.cannot_btn.clicked.connect(self.cannot)
        self.hitno_btn = QPushButton(H.SET_TEXT)
        self.hitno_btn.setToolTip(H.TIP)
        self.hitno_btn.clicked.connect(self.switch_hitno)
        self.hitno_btn.setVisible(hitno_ui.may_set(board.user))
        row2.addWidget(self.rescan_btn)
        row2.addWidget(self.cannot_btn)
        row2.addStretch(1)
        row2.addWidget(self.hitno_btn)
        col.addLayout(row2)
        lay.addLayout(col, 1)
        assign = O.may_assign(board.user)
        for w in (self.read_btn, self.case_edit, self.assign_btn, self.found):
            w.setVisible(assign)
        self.show_hitno(order)

    # ------------------------------------------------------------ Hitno
    def show_hitno(self, order: dict) -> None:
        """Red card with HITNO, or the usual yellow one; the button says what a click does."""
        on = H.is_on(order)
        self.order[H.COLUMN] = order.get(H.COLUMN)
        self.badge.setVisible(on)
        self.hitno_btn.setText(H.UNSET_TEXT if on else H.SET_TEXT)
        if bool(self.property("hitno")) != on:
            self.setProperty("hitno", on)
            self.style().unpolish(self)
            self.style().polish(self)

    def switch_hitno(self) -> bool:
        return self.board.switch_hitno(self.folder, not H.is_on(self.order))

    # ------------------------------------------------------------ the label
    def _show_picture(self):
        if self._image.isNull():
            return
        img = self._image.transformed(QTransform().rotate(self.turn)) if self.turn else self._image
        self.picture.setPixmap(QPixmap.fromImage(img).scaled(LABEL_W, LABEL_H, Qt.KeepAspectRatio,
                                                             Qt.SmoothTransformation))

    def turn_label(self):
        self.turn = (self.turn + 90) % 360
        self._show_picture()

    def read_again(self) -> str | None:
        """Reads the label as it is shown now (RapidOCR and Tesseract on this computer); a number both read is
        put in the field, the operator gives it with „Dodeli”."""
        if not self.order.get("label"):
            self.result.setText("Nema slike nalepnice: upišite broj ili skenirajte preparat ponovo.")
            return None
        reading = self.board.read(self.order["label"], self.turn)
        if reading is None:
            self.result.setText("Čitanje nalepnica nije instalirano na ovom računaru.")
            return None
        case, code = reading.decided()[:2]
        self.read_case, self.read_code = case, code
        if case is None:
            theme.set_tone(self.result, "warn")
            self.result.setText("Ni u ovom položaju čitanja (RapidOCR i Tesseract, original i crno-belo) ne daju "
                                "isti broj. Okrenite nalepnicu ili upišite broj.")
            return None
        theme.set_tone(self.result, "ok")
        self.result.setText(f"Pročitano: <b>{esc(case)}</b>" + (f", kalup {esc(code)}" if code else "")
                            + " – proverite na nalepnici i kliknite „Dodeli”.")
        self.case_edit.setText(case)
        return case

    def show_found(self, text: str = "") -> None:
        """SB2: „Slučaj: 10741/26 – Dojka …, nacrt” or that no case has the number, while it is typed."""
        case = _number(text if text else self.case_edit.text())
        if not case:
            self.found.setText("")
            return
        try:
            found = case_lookup.find(self.board.db.conn, case)
        except Exception:                                  # noqa: BLE001 – checked again by „Dodeli”
            self.found.setText("")
            return
        if found is None:
            theme.set_tone(self.found, "alarm")
            self.found.setText(f"Nema slučaja {esc(case)} u bazi.")
        else:
            theme.set_tone(self.found, None)
            self.found.setText("Slučaj: " + esc(found.understood(getattr(self.board.db, "protocols", None))))

    # ------------------------------------------------------------ finishing
    def give_number(self) -> bool:
        case = _number(self.case_edit.text())
        if not case:
            QMessageBox.warning(self, TITLE, "Broj slučaja treba da bude u obliku 10741/26.")
            return False
        how = O.REREAD if case == self.read_case else O.TYPED
        code = self.read_code if case == self.read_case else None
        return self.board.finish(self.folder, how, case=case, code=code)

    def rescanned(self) -> bool:
        return self.board.finish(self.folder, O.RESCANNED)

    def cannot(self) -> bool:
        note, ok = QInputDialog.getText(self, TITLE, "Zašto se broj slučaja ne može utvrditi?\n"
                                                     "(preparat ostaje u Nerazvrstanim za patologa)")
        if not ok:
            return False
        if not note.strip():
            QMessageBox.information(self, TITLE, "Upišite napomenu.")
            return False
        return self.board.finish(self.folder, O.CANNOT, note=note)


class ScannerBoard(QMainWindow):
    """standalone=True: the program on the Skener PC (the only window); False: opened by the Administrator."""

    def __init__(self, db, user, standalone: bool = True, parent=None, index=None, read=None):
        super().__init__(parent)
        self.db, self.user, self.standalone = db, user, standalone
        self._index, self._read = index, read
        self.cards: dict[str, OrderCard] = {}
        self.setWindowTitle(f"{TITLE} – BRPIS")
        self.resize(1200, 800)
        self._build()
        self.reload()
        self._timer = QTimer(self, interval=live.interval_seconds(db) * 1000)
        self._timer.timeout.connect(dbguard.unless_away(self._tick))     # H1S: not while the server is away
        self._timer.start()
        self.watch = live.Watch(db)
        try:
            self.watch.check()                            # the board has just read everything
        except storage.Errors:
            pass
        if standalone:                                    # this PC counts as running (workplace.seen)
            from . import live as live_ui
            self._live = live_ui.shared(db)
            self._live.set_user(user)

    def _build(self):
        tb = QToolBar(TITLE)
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.addToolBar(tb)
        who = QLabel(f"  {esc(self.user.display if self.user else '')} · {storage.hostname()}  ")
        tb.addWidget(who)
        self.a_unassigned = QAction("Nerazvrstani…", self)
        self.a_unassigned.setToolTip("Svi preparati bez broja slučaja (dodela slučaju)")
        self.a_unassigned.triggered.connect(self.show_unassigned)
        self.a_unassigned.setVisible(self.user is None or self.user.can("slide_assign"))
        tb.addAction(self.a_unassigned)
        a = QAction("Osveži", self)
        a.setShortcut(QKeySequence("F5"))
        a.triggered.connect(self.reload)
        tb.addAction(a)
        from . import scan_open as scan_open_ui      # P9: a scanned label marks its card, never assigns (Ctrl+K)
        scan_open_ui.install(self, "skener")

        split = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        self.status = QLabel()
        self.status.setWordWrap(True)
        ll.addWidget(self.status)
        self.empty = QLabel("Nema otvorenih narudžbenica: svi novi preparati su razvrstani.")
        self.empty.setAlignment(Qt.AlignCenter)
        ll.addWidget(self.empty)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.list_box = QWidget()
        self.list_lay = QVBoxLayout(self.list_box)
        self.list_lay.addStretch(1)
        self.scroll.setWidget(self.list_box)
        ll.addWidget(self.scroll, 1)
        split.addWidget(left)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.addWidget(QLabel("<b>Završene narudžbenice</b>"))
        self.done_view = QListWidget()
        rl.addWidget(self.done_view, 1)
        split.addWidget(right)
        split.setSizes([800, 400])
        self.setCentralWidget(split)

    # ------------------------------------------------------------ data
    @property
    def index(self) -> S.SlideIndex:
        if self._index is None:
            from .. import localindex
            got = self._folders()
            if got:                                   # v0.66: one index per slide folder
                self._index = S.SlideSet(shared=self.db.conn)
                self._index.set_folders(got)
            else:
                self._index = S.SlideIndex(localindex.connect(localindex.SLIDES), shared=self.db.conn)
        return self._index

    def _folders(self) -> list:
        from .. import sources
        try:
            if not sources.current(sources.SLIDES):
                sources.load(self.db.conn, QSettings("IOV", "Sinoptik"))
            return sources.current(sources.SLIDES)
        except Exception:
            return []

    def slide_root(self) -> str | None:
        """The first slide folder (v0.66; each slide carries its own); before the lists this computer's own
        setting wins over the department's (as in the main window)."""
        got = self._folders()
        if got:
            return got[0].where
        try:
            from ..indexshare import local_path
            return local_path(QSettings("IOV", "Sinoptik").value(S.SETTING_KEY, "")
                              or self.db.setting(S.SETTING_KEY))
        except Exception:
            return None

    def read(self, jpeg: bytes, angle: int):
        if self._read is not None:
            return self._read(jpeg, angle)
        from .. import ocr
        if not ocr.available():
            return None
        return S.read_label(jpeg, ocr.read_label_lines, ocr.second_engine(), angle=angle, six=True)

    def reload(self) -> None:
        conn = self.db.conn
        try:
            orders = O.open_orders(conn)
            done = O.finished(conn)
            self._status(conn, len(orders))
        except storage.Errors:
            self.status.setText("Baza trenutno nije dostupna; tabla se osvežava sama.")
            return
        seen = set()
        for o in orders:
            seen.add(o["folder"])
            if o["folder"] not in self.cards:          # a card being worked on is not rebuilt
                card = self.cards[o["folder"]] = OrderCard(o, self)
                self.list_lay.insertWidget(self.list_lay.count() - 1, card)
            else:
                self.cards[o["folder"]].show_hitno(o)  # only its mark follows (Hitno, part B)
        for folder in [f for f in self.cards if f not in seen]:
            card = self.cards.pop(folder)              # finished, or the slide got its number: gone silently
            card.setParent(None)
            card.deleteLater()
        for i, o in enumerate(orders):                 # the order of the list: urgent first (open_orders)
            card = self.cards[o["folder"]]
            if self.list_lay.indexOf(card) != i:
                self.list_lay.removeWidget(card)
                self.list_lay.insertWidget(i, card)
        self.empty.setVisible(not orders)
        self.scroll.setVisible(bool(orders))
        self.done_view.clear()
        for o in done:
            it = QListWidgetItem(finished_line(o))
            theme.set_item_tone(it, "warn" if o["state"] == O.UNRESOLVED else "ok")
            self.done_view.addItem(it)

    def _status(self, conn, n_open: int) -> None:
        parts = [f"Otvorenih narudžbenica: <b>{n_open}</b>"]
        folders = self._folders()
        host = None if folders else workplace.slide_indexer(conn)
        for f in folders:                              # v0.66: every slide folder has its own computer
            pc = next((p for p in workplace.pcs(conn) if p["host"].lower() == (f.indexer or "").lower()), None)
            parts.append(f"{esc(f.name)}: indeksira {esc(f.indexer or '?')}"
                         + ("" if pc and pc.get("online") else " (trenutno ne radi)"))
        if host:
            pc = next((p for p in workplace.pcs(conn) if p["host"].lower() == host.lower()), None)
            parts.append(f"indeksira {esc(host)}" + ("" if pc and pc.get("online") else " (trenutno ne radi)"))
        elif not folders:
            parts.append("nijedan računar nije Skladište preparata (indeksiranje)")
        try:
            waiting = ocr3.counts(conn, ocr3.SLIDE).get("waiting", 0)
            readers = ", ".join(w.get("host", "") for w in ocr3.workers(conn))
            parts.append(f"{ocr3.ENGINE_NAME}: čeka {waiting}" + (f", čita {esc(readers)}" if readers else
                                                                   ", nijedan računar ne čita"))
        except Exception:
            pass
        self.status.setText(" · ".join(parts))

    def _tick(self) -> None:
        try:
            changed = self.watch.check()
        except storage.Errors:
            return
        if changed & {live.SCANNER, live.SLIDES, live.WORKPLACE}:
            self.reload()

    # ------------------------------------------------------------ the operator's work
    def finish(self, folder: str, how: str, case: str | None = None, code: str | None = None,
               note: str | None = None) -> bool:
        """SB2 (v0.154.0): a typed or read number must belong to an existing case. SB1: the slide is assigned
        first; the order is closed (with who and how) only after that succeeded, so a failed assignment never
        leaves a closed order and an unfiled slide."""
        if how in (O.TYPED, O.REREAD) and not O.may_assign(self.user):
            return False
        who = self.user.username if self.user else None
        try:
            if case:
                if case_lookup.find(self.db.conn, case) is None:
                    QMessageBox.warning(self, TITLE, case_lookup.not_found(case))
                    return False
                self.index.assign(folder, case, code, who, keep_order=True)
            O.finish(self.db.conn, folder, who, how, case_number=case, note=note)
        except O.OrderGone as e:
            QMessageBox.information(self, TITLE, str(e))
        except ValueError as e:
            QMessageBox.warning(self, TITLE, str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return False
        self.reload()
        return True

    def switch_hitno(self, folder: str, on: bool) -> bool:
        try:
            changed = O.set_hitno(self.db.conn, folder, self.user, on)
        except O.OrderGone as e:
            QMessageBox.information(self, TITLE, str(e))
            changed = False
        except ValueError as e:
            QMessageBox.warning(self, TITLE, str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return False
        self.reload()
        return changed

    def show_unassigned(self):
        from .slides import UnassignedDialog
        UnassignedDialog(self.index, self.slide_root(), QSettings("IOV", "Sinoptik").value(S.VIEWER_KEY, "") or None,
                         self.user.username if self.user else None, parent=self).exec()
        self.reload()


def visible(user) -> bool:
    return ui_visible(user, "scanner_board")
