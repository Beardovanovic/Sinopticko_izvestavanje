"""Template version control in the windows (P14; the rules are in sinoptik/template_versions.py).

- An unsigned case opened with a template that changed since the case was started: one quiet line under the number
  of the case, „Šablon je izmenjen od početka rada (…)”, with „Šta je promenjeno” (added, removed and reworded items
  and options; answers whose item or option no longer exists, in their old wording). Nothing blocks.
- A signed case whose template changed since signing: preview and „Kopiraj” use the stored signed text (signed_text).
- Podešavanja → „Verzije šablona…” (Administrator): per template its current version, when BRPIS first saw it,
  unsigned cases on an older version, the seen versions with a diff between any two, Excel export.
No colours here.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from .. import storage
from .. import template_versions as T
from .. import xlsx_out


# ---------------------------------------------------------------- the line of the open case
def build(win, meta) -> None:
    """The quiet line and its button, in a row of the case's form (hidden until a case needs it)."""
    box = win.tv_box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    label = win.l_tv = QLabel()
    label.setObjectName("labTag")
    label.setWordWrap(True)
    row.addWidget(label, 1)
    btn = win.tv_btn = QPushButton(T.BUTTON + "…")
    btn.setToolTip("Dodate, uklonjene i preformulisane stavke i opcije šablona od početka rada na ovom slučaju, "
                   "i odgovori čija stavka ili opcija više ne postoji")
    btn.clicked.connect(lambda: show_changes(win))
    row.addWidget(btn)
    box.hide()
    win.tv_change = None
    meta.addRow("", box)


def refresh(win) -> None:
    box = getattr(win, "tv_box", None)
    if box is None:
        return
    change = None
    if win.case_id is not None and win.status != "final":
        try:
            change = T.changed_since_start(win.db.conn, win.case_id, win.protocol)
            if change and change["info"] is None:     # this PC's version not registered yet (started before it)
                with win.db.conn:
                    T.ensure(win.db.conn, win.protocol)
                change["info"] = T.version_info(win.db.conn, win.protocol.id, change["new"])
        except storage.Errors:
            change = None
    win.tv_change = change
    if change:
        win.l_tv.setText(T.line_text(change))
    box.setVisible(bool(change))


def signed_text(win) -> str | None:
    """main_window.report_text: the stored signed text of a signed case (always, code review C38), else None."""
    if win.case_id is None or win.status != "final":
        return None
    try:
        return T.stored_signed_text(win.db.conn, win.case_id)
    except storage.Errors:
        return None


class ChangesDialog(QDialog):
    """„Šta je promenjeno”: the diff since the case was started and the answers to enter again."""

    def __init__(self, title: str, rows: list[dict], orphans: list[dict], head: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        lay = QVBoxLayout(self)
        if head:
            h = QLabel(head)
            h.setWordWrap(True)
            lay.addWidget(h)
        if orphans is not None:
            lay.addWidget(QLabel(f"<b>Odgovori koje treba ponovo uneti ({len(orphans)})</b>" if orphans else
                                 "Svi odgovori slučaja postoje i u novoj verziji šablona."))
            if orphans:
                self.orphans = QTableWidget(len(orphans), 4)
                self.orphans.setHorizontalHeaderLabels(["Odeljak", "Stavka", "Ranije uneto", "Zašto"])
                self.orphans.setEditTriggers(QAbstractItemView.NoEditTriggers)
                for i, o in enumerate(orphans):
                    for j, k in enumerate(("where", "item", "answer", "why")):
                        self.orphans.setItem(i, j, QTableWidgetItem(o.get(k) or ""))
                self.orphans.horizontalHeader().setStretchLastSection(True)
                self.orphans.resizeColumnsToContents()
                self.orphans.setMaximumHeight(200)
                lay.addWidget(self.orphans)
                note = QLabel("Ovi odgovori su sačuvani u slučaju, ali ih nova verzija šablona ne prikazuje: "
                              "unesite ih ponovo u odgovarajuće stavke.")
                note.setWordWrap(True)
                lay.addWidget(note)
        lay.addWidget(QLabel("<b>Promene šablona</b>"))
        self.text = QPlainTextEdit(T.diff_text(rows))
        self.text.setReadOnly(True)
        lay.addWidget(self.text, 1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        brow = QHBoxLayout()
        brow.addStretch(1)
        brow.addWidget(close)
        lay.addLayout(brow)
        self.resize(780, 560)


def changes_for(conn, protocol, change: dict, answers: dict) -> tuple[list[dict], list[dict], str]:
    old = T.content(conn, protocol.id, change["old"])
    new = T.content(conn, protocol.id, change["new"]) or T.canonical(protocol)
    oi = change.get("old_info") or {}
    ni = change.get("info") or {}
    head = (f"Slučaj je započet na verziji {T.label(oi.get('edition'), change['old'])}"
            + (f" (viđena {T.when(oi.get('first_seen'))})" if oi.get("first_seen") else "")
            + f", a šablon je sada u verziji {T.label(ni.get('edition'), change['new'])}"
            + (f" (od {T.when(ni.get('first_seen'))}, BRPIS {ni.get('program_version')})"
               if ni.get("first_seen") else "") + ".")
    if old is None:
        head += " Sadržaj verzije na kojoj je slučaj započet nije sačuvan, pa razlike ne mogu da se prikažu."
        return [], [], head
    return T.diff(old, new), T.orphan_answers(answers, old, new), head


def show_changes(win) -> None:
    change = getattr(win, "tv_change", None)
    if not change:
        return
    try:
        rows, orphans, head = changes_for(win.db.conn, win.protocol, change, win.answers)
    except storage.Errors as e:
        QMessageBox.warning(win, T.BUTTON, f"Baza nije dostupna: {e}")
        return
    ChangesDialog(f"{T.BUTTON} – {win.protocol.title}", rows, orphans, head, win).exec()


# ---------------------------------------------------------------- the Administrator's window
class VersionsDialog(QDialog):
    """Podešavanja → „Verzije šablona…”."""

    def __init__(self, db, protocols: dict, parent=None):
        super().__init__(parent)
        self.db, self.protocols = db, protocols
        self.rows: list[dict] = []
        self.setWindowTitle(T.TITLE)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Traži šablon…")
        self.filter.textChanged.connect(self._fill)
        top.addWidget(self.filter, 1)
        self.only_older = QPushButton("Samo sa nepotpisanim na starijoj verziji")
        self.only_older.setCheckable(True)
        self.only_older.toggled.connect(self._fill)
        top.addWidget(self.only_older)
        self.excel_btn = QPushButton("Izvoz u Excel…")
        self.excel_btn.clicked.connect(self.export)
        top.addWidget(self.excel_btn)
        lay.addLayout(top)
        self.count = QLabel()
        self.count.setWordWrap(True)
        lay.addWidget(self.count)
        split = QSplitter(Qt.Vertical)
        self.table = QTableWidget(0, len(T.HEADER))
        self.table.setHorizontalHeaderLabels(T.HEADER)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._selected)
        split.addWidget(self.table)
        lower = QWidget()
        ll = QVBoxLayout(lower)
        ll.setContentsMargins(0, 0, 0, 0)
        self.versions_label = QLabel("Izaberite šablon da vidite njegove verzije.")
        ll.addWidget(self.versions_label)
        self.versions = QTableWidget(0, 5)
        self.versions.setHorizontalHeaderLabels(["Verzija", "Prvi put viđena", "Verzija programa", "Računar",
                                                 "Napomena"])
        self.versions.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.versions.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.versions.horizontalHeader().setStretchLastSection(True)
        self.versions.setMaximumHeight(160)
        ll.addWidget(self.versions)
        drow = QHBoxLayout()
        drow.addWidget(QLabel("Razlike od:"))
        self.v_from = QComboBox()
        drow.addWidget(self.v_from, 1)
        drow.addWidget(QLabel("do:"))
        self.v_to = QComboBox()
        drow.addWidget(self.v_to, 1)
        self.diff_btn = QPushButton("Prikaži razlike")
        self.diff_btn.clicked.connect(self.show_diff)
        drow.addWidget(self.diff_btn)
        ll.addLayout(drow)
        self.diff = QPlainTextEdit()
        self.diff.setReadOnly(True)
        ll.addWidget(self.diff, 1)
        split.addWidget(lower)
        split.setSizes([330, 330])
        lay.addWidget(split, 1)
        note = QLabel("Verzija šablona je izdanje koje šablon navodi i heš njegovog sadržaja (stavke, opcije, "
                      "formulacije, šifre). Potpisan izveštaj se nikad ne menja kada se šablon promeni.")
        note.setWordWrap(True)
        lay.addWidget(note)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        brow = QHBoxLayout()
        brow.addStretch(1)
        brow.addWidget(close)
        lay.addLayout(brow)
        self.resize(1100, 720)
        self.load()

    def load(self) -> None:
        try:
            T.register(self.db.conn, self.protocols)     # this PC's versions are in the list even before a restart
            self.rows = T.overview(self.db.conn, self.protocols)
        except storage.Errors as e:
            QMessageBox.warning(self, T.TITLE, f"Baza nije dostupna: {e}")
            self.rows = []
        self._fill()

    def shown_rows(self) -> list[dict]:
        text = self.filter.text().strip().lower()
        out = [r for r in self.rows if not text or text in (r["title"] or "").lower() or text in r["protocol_id"]]
        return [r for r in out if r["older"]] if self.only_older.isChecked() else out

    def _fill(self, *_a) -> None:
        rows = self.shown_rows()
        data = T.table_rows(rows)
        self.table.setRowCount(len(data))
        for i, row in enumerate(data):
            for j, v in enumerate(row):
                it = QTableWidgetItem(v)
                if j == 0:
                    it.setData(Qt.UserRole, rows[i]["protocol_id"])
                self.table.setItem(i, j, it)
        self.table.resizeColumnsToContents()
        older = sum(r["older"] for r in self.rows)
        changed = sum(1 for r in self.rows if r["seen"] > 1)
        self.count.setText(f"Šablona: {len(self.rows)}  ·  sa više viđenih verzija: {changed}  ·  nepotpisanih "
                           f"slučajeva na starijoj verziji: {older}")
        self.excel_btn.setEnabled(bool(rows))

    def _selected(self) -> None:
        items = self.table.selectedItems()
        pid = self.table.item(items[0].row(), 0).data(Qt.UserRole) if items else None
        self.select(pid)

    def select(self, pid: str | None) -> None:
        self.pid = pid
        self.v_from.clear()
        self.v_to.clear()
        self.diff.clear()
        vs = T.versions(self.db.conn, pid) if pid else []
        self.versions.setRowCount(len(vs))
        cur = T.current_hash(self.protocols[pid]) if pid in self.protocols else None
        for i, v in enumerate(vs):
            note = "trenutna" if v["hash"] == cur else ""
            if v["baseline"]:
                note = ", ".join(x for x in (note, "početno stanje (prva poznata verzija)") if x)
            for j, val in enumerate((T.label(v["edition"], v["hash"]), T.when(v["first_seen"]),
                                     v["program_version"] or "", v["host"] or "", note)):
                self.versions.setItem(i, j, QTableWidgetItem(val))
            text = f"{T.label(v['edition'], v['hash'])} ({T.when(v['first_seen'])})"
            self.v_from.addItem(text, v["hash"])
            self.v_to.addItem(text, v["hash"])
        self.versions.resizeColumnsToContents()
        if pid:
            title = self.protocols[pid].title if pid in self.protocols else pid
            self.versions_label.setText(f"Viđene verzije: {title} ({len(vs)})")
        if len(vs) >= 2:
            self.v_from.setCurrentIndex(len(vs) - 2)
            self.v_to.setCurrentIndex(len(vs) - 1)
            self.show_diff()
        elif vs:
            self.diff.setPlainText("BRPIS je video samo jednu verziju ovog šablona.")
        self.diff_btn.setEnabled(len(vs) >= 2)

    def show_diff(self) -> None:
        pid = getattr(self, "pid", None)
        if not pid:
            return
        a, b = self.v_from.currentData(), self.v_to.currentData()
        if a == b:
            self.diff.setPlainText("Izaberite dve različite verzije.")
            return
        try:
            old, new = T.content(self.db.conn, pid, a), T.content(self.db.conn, pid, b)
        except storage.Errors as e:
            self.diff.setPlainText(f"Baza nije dostupna: {e}")
            return
        if old is None or new is None:
            self.diff.setPlainText("Sadržaj jedne od verzija nije sačuvan.")
            return
        self.diff.setPlainText(T.diff_text(T.diff(old, new)))

    def export(self) -> None:
        default = str(Path.home() / "verzije_sablona.xlsx")
        path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel", default, "Excel (*.xlsx)")
        if not path:
            return
        try:
            T.to_xlsx(path, self.shown_rows())
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, "Izvoz u Excel", xlsx_out.failure(e))
            return
        QMessageBox.information(self, "Izvoz u Excel", f"Sačuvano: {path}")


def show_admin(win) -> None:
    if not win._settings_allowed():
        return
    VersionsDialog(win.db, win.protocols, win).exec()
