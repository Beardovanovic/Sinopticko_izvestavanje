"""„Radne liste” and „Na čekanju” in the reporting window (the rules are in sinoptik/worklists.py).

- Above the case list: „Radne liste:” – a pick-list of the built-in lists and the user's saved ones, each with its
  count, and a ⋯ menu: „Sačuvaj kao radnu listu…” (the chosen list + the search text), „Preimenuj…”, „Obriši”, and
  „Nacrti stariji od N dana…” (the user's own N). The case list then shows only that list's cases; the search box
  narrows it further. Pathologist, resident and Administrator; never the technician's grossing window.
- „Na čekanju…” in the toolbar: puts the open (saved, unsigned) case on hold with a reason and a note, or releases it;
  the dialog shows the history of the case's holds. A held case has the badge NA ČEKANJU next to its number and the
  mark ⏸ in the case list.
- Podešavanja → „Razlozi za „Na čekanju”…” (Administrator): the pick-list of reasons.
No colours here: the badge's look is QLabel#holdBadge in theme.py.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QToolButton,
                               QVBoxLayout, QWidget)

from datetime import datetime

from .. import live, storage
from .. import worklists as W

STRIP_LABEL = "Radne liste:"
ACTION = "Na čekanju…"
ACTION_TIP = ("Stavi slučaj na čekanje (uz razlog) ili ga skini sa čekanja. Ne sprečava potpis: potpisivanjem se "
              "slučaj sam skida sa čekanja.")
SETTINGS_ACTION = "Razlozi za „Na čekanju”…"
SETTING_KEY = "worklist"            # QSettings: the list the user chose last, per user


def allowed(win) -> bool:
    """The levels that write reports; never the grossing window of the technician."""
    return not getattr(win, "grossing", False) and win.can("edit") and W.uses(win.user)


def _settings_key(win) -> str:
    return SETTING_KEY + (f"/{win.user.username.lower()}" if win.user else "")


# ---------------------------------------------------------------- the strip above the case list
def build_strip(win, layout) -> QWidget:
    box = win.wl_box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(QLabel(STRIP_LABEL))
    combo = win.wl_combo = QComboBox()
    combo.setToolTip("Sačuvani filteri liste slučajeva; broj u zagradi je broj slučajeva na listi.")
    combo.setMaxVisibleItems(30)
    row.addWidget(combo, 1)
    btn = win.wl_menu_btn = QToolButton(text="⋯")
    btn.setToolTip("Sačuvaj, preimenuj ili obriši radnu listu")
    menu = win.wl_menu = QMenu(btn)
    win.wl_a_save = menu.addAction("Sačuvaj kao radnu listu…", lambda: save_current(win))
    win.wl_a_rename = menu.addAction("Preimenuj…", lambda: rename_current(win))
    win.wl_a_delete = menu.addAction("Obriši", lambda: delete_current(win))
    menu.addSeparator()
    win.wl_a_days = menu.addAction("Nacrti stariji od N dana…", lambda: ask_days(win))
    btn.setMenu(menu)
    btn.setPopupMode(QToolButton.InstantPopup)
    row.addWidget(btn)
    layout.addWidget(box)
    win._wl_holds = {}
    win._wl_loading = False
    combo.currentIndexChanged.connect(lambda _i: _picked(win))
    return box


def _current(win):
    """("builtin", key) | ("saved", id) of the pick-list; ("builtin", "") without a strip."""
    combo = getattr(win, "wl_combo", None)
    if combo is None or not allowed(win):
        return ("builtin", W.ALL)
    data = combo.currentData()
    return tuple(data) if data else ("builtin", W.ALL)


def criteria(win) -> dict:
    """What the case list shows now: the base list and the text of the search box."""
    kind, value = _current(win)
    base = value if kind == "builtin" else W.ALL
    if kind == "saved":
        for s in W.saved(win.db.conn, win.user):
            if s["id"] == value:
                base = s["criteria"]["base"]
                break
    return {"base": base, "text": win.search.text()}


def _picked(win) -> None:
    if win._wl_loading:
        return
    kind, value = _current(win)
    win.settings.setValue(_settings_key(win), f"{kind}:{value}")
    if kind == "saved":                 # a saved list brings its search text along
        for s in W.saved(win.db.conn, win.user):
            if s["id"] == value:
                win.search.blockSignals(True)
                win.search.setText(s["criteria"]["text"])
                win.search.blockSignals(False)
                break
    _menu_state(win)
    win.refresh_case_list()


def _menu_state(win) -> None:
    kind, _ = _current(win)
    win.wl_a_rename.setEnabled(kind == "saved")
    win.wl_a_delete.setEnabled(kind == "saved")
    win.wl_a_save.setEnabled(win.user is not None)
    win.wl_a_days.setText(f"Nacrti stariji od N dana… (sada {W.draft_days(win.db, win.user)})")


def refresh_strip(win) -> None:
    """The items with their counts; keeps the choice (or takes the one remembered for the user)."""
    combo = getattr(win, "wl_combo", None)
    if combo is None:
        return
    may = allowed(win)
    win.wl_box.setVisible(may)
    if not may:
        return
    who = win.user.username if win.user else None
    same_user = combo.count() and getattr(win, "_wl_user", None) == who
    want = _current(win) if same_user else _remembered(win)
    win._wl_user = who
    mine = W.saved(win.db.conn, win.user)
    # the counts change only with the database (the live counters), the user's N, the saved lists and the hour
    key = (who, tuple(sorted(live.counters(win.db.conn).items())), W.draft_days(win.db, win.user),
           tuple((s["id"], s["name"], s["criteria"]["base"], s["criteria"]["text"]) for s in mine),
           datetime.now().strftime("%Y-%m-%d %H"))
    if same_user and key == getattr(win, "_wl_key", None):
        _menu_state(win)
        return
    win._wl_key = key
    counts = W.counts(win.db, win.user)
    items = [(W.ALL_LABEL, ("builtin", W.ALL), "Cela lista slučajeva, kao i do sada.")]
    for k in W.visible(win.user):
        items.append((f"{W.label(k, win.db, win.user)} ({counts.get(k, 0)})", ("builtin", k), W.TIPS[k]))
    for s in mine:
        n = W.count_of(win.db, win.user, s["criteria"], counts)
        text = s["criteria"]["text"]
        tip = (f"Sačuvana lista: {W.label(s['criteria']['base'], win.db, win.user)}"
               + (f", pretraga „{text}”" if text else ""))
        items.append((f"★ {s['name']} ({n})", ("saved", s["id"]), tip))
    win._wl_loading = True
    try:
        combo.clear()
        pick = 0
        for i, (text, data, tip) in enumerate(items):
            combo.addItem(text, list(data))
            combo.setItemData(i, tip, Qt.ToolTipRole)
            if data == tuple(want):
                pick = i
        combo.setCurrentIndex(pick)
    finally:
        win._wl_loading = False
    _menu_state(win)


def _remembered(win):
    raw = str(win.settings.value(_settings_key(win), "") or "")
    kind, _, value = raw.partition(":")
    if kind == "saved" and value.isdigit():
        return ("saved", int(value))
    if kind == "builtin" and value in W.BUILTINS:
        return ("builtin", value)
    return ("builtin", W.ALL)


def rows(win) -> list[dict]:
    """The rows of the case list (refresh_case_list): the counts are refreshed too, and the open holds remembered
    for the list's marks."""
    try:
        refresh_strip(win)
        win._wl_holds = W.open_holds(win.db.conn)
        return W.rows(win.db, win.user, criteria(win))
    except storage.Errors:
        win._wl_holds = {}
        return win.db.quick_search(win.search.text(), user=win.user)


def list_mark(win, case_row) -> str:
    """„ ⏸” right after the mark of a held case (the first line, always visible in a narrow list)."""
    return f" {W.LIST_MARK}" if case_row["id"] in getattr(win, "_wl_holds", {}) else ""


def list_note(win, case_row) -> str:
    """„  ·  ⏸ na čekanju: čeka IHC” after a held case in the list."""
    h = getattr(win, "_wl_holds", {}).get(case_row["id"])
    return f"  ·  {W.LIST_MARK} na čekanju: {h['reason']}" if h else ""


def _ask_text(win, title: str, label: str, text: str = "") -> str | None:
    value, ok = QInputDialog.getText(win, title, label, QLineEdit.Normal, text)
    return value if ok else None


def _select(win, data) -> None:
    combo = win.wl_combo
    for i in range(combo.count()):
        if tuple(combo.itemData(i) or ()) == tuple(data):
            combo.setCurrentIndex(i)
            return


def save_current(win, name: str | None = None) -> int | None:
    """„Sačuvaj kao radnu listu…”: the chosen list and the search text under a name."""
    if name is None:
        name = _ask_text(win, "Sačuvaj radnu listu", "Naziv radne liste:")
        if name is None:
            return None
    try:
        list_id = W.save_list(win.db.conn, win.user, name, criteria(win))
    except (W.WorklistError, *storage.Errors) as e:
        QMessageBox.warning(win, "Radna lista", str(e))
        return None
    refresh_strip(win)
    _select(win, ("saved", list_id))
    win.statusBar().showMessage("Radna lista je sačuvana.", 5000)
    return list_id


def rename_current(win, name: str | None = None) -> bool:
    kind, list_id = _current(win)
    if kind != "saved":
        return False
    old = next((s["name"] for s in W.saved(win.db.conn, win.user) if s["id"] == list_id), "")
    if name is None:
        name = _ask_text(win, "Preimenuj radnu listu", "Novi naziv:", old)
        if name is None:
            return False
    try:
        W.rename_list(win.db.conn, win.user, list_id, name)
    except (W.WorklistError, *storage.Errors) as e:
        QMessageBox.warning(win, "Radna lista", str(e))
        return False
    refresh_strip(win)
    return True


def delete_current(win, confirm: bool = True) -> bool:
    kind, list_id = _current(win)
    if kind != "saved":
        return False
    if confirm and QMessageBox.question(win, "Radna lista", "Obrisati izabranu radnu listu? Slučajevi ostaju "
                                        "netaknuti.") != QMessageBox.Yes:
        return False
    try:
        W.delete_list(win.db.conn, win.user, list_id)
    except (W.WorklistError, *storage.Errors) as e:
        QMessageBox.warning(win, "Radna lista", str(e))
        return False
    win.wl_combo.setCurrentIndex(0)
    refresh_strip(win)
    win.refresh_case_list()
    return True


def ask_days(win, days: int | None = None) -> int | None:
    if days is None:
        days, ok = QInputDialog.getInt(win, "Nacrti stariji od N dana", "Broj dana:",
                                       W.draft_days(win.db, win.user), W.MIN_DAYS, W.MAX_DAYS)
        if not ok:
            return None
    try:
        n = W.set_draft_days(win.db, win.user, days)
    except storage.Errors as e:
        QMessageBox.warning(win, "Radna lista", str(e))
        return None
    win.refresh_case_list()
    return n


# ---------------------------------------------------------------- hold of the open case
class HoldDialog(QDialog):
    """Puts the case on hold or releases it; writes on OK and stays open when something is missing."""

    def __init__(self, db, case_id: int, user=None, number: str = "", parent=None):
        super().__init__(parent)
        self.db, self.case_id, self.user = db, case_id, user
        self.current = W.open_hold(db.conn, case_id)
        self.setWindowTitle(f"{W.HOLD_LABEL} – {number}" if number else W.HOLD_LABEL)
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.reason = QComboBox()
        self.reason.addItems(W.reasons(db))
        self.note = QPlainTextEdit()
        self.note.setPlaceholderText("Kratka napomena (za razlog „drugo” obavezna)")
        self.note.setFixedHeight(60)
        if self.current:
            info = QLabel(f"<b>Na čekanju od {W.fmt_at(self.current['held_at'])}</b> "
                          f"({self.current.get('held_name') or self.current.get('held_by') or '—'})<br>"
                          f"Razlog: {_html(W.hold_text(self.current))}")
            info.setWordWrap(True)
            lay.addWidget(info)
            self.note.setPlaceholderText("Napomena pri skidanju sa čekanja (nije obavezna)")
            form.addRow("Napomena:", self.note)
        else:
            form.addRow("Razlog:", self.reason)
            form.addRow("Napomena:", self.note)
        lay.addLayout(form)
        past = W.history(db.conn, case_id)
        if past:
            lay.addWidget(QLabel("Istorija:"))
            self.past = QListWidget()
            for h in past:
                line = f"{W.fmt_at(h['held_at'])}  {h.get('held_name') or h.get('held_by') or ''}: {W.hold_text(h)}"
                if h.get("released_at"):
                    line += (f"\n    skinuto {W.fmt_at(h['released_at'])}"
                             f" {h.get('released_display') or h.get('released_by') or ''}"
                             + (f" ({h['release_note']})" if h.get("release_note") else ""))
                self.past.addItem(line)
            self.past.setMaximumHeight(140)
            lay.addWidget(self.past)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.ok = QPushButton("Skini sa čekanja" if self.current else "Stavi na čekanje")
        buttons.addButton(self.ok, QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def accept(self):
        try:
            if self.current:
                W.release(self.db, self.case_id, self.user, self.note.toPlainText())
            else:
                W.hold(self.db, self.case_id, self.reason.currentText(), self.note.toPlainText(), self.user)
        except (W.WorklistError, *storage.Errors) as e:
            QMessageBox.warning(self, W.HOLD_LABEL, str(e))
            return
        super().accept()


def _html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_badge(win, row) -> QLabel:
    """NA ČEKANJU next to the case number."""
    badge = win.hold_badge = QLabel()
    badge.setObjectName("holdBadge")
    badge.hide()
    row.addWidget(badge)
    return badge


def refresh_case(win) -> None:
    """Badge and toolbar action of the open case (_apply_status, a change on another PC)."""
    badge = getattr(win, "hold_badge", None)
    action = getattr(win, "a_hold", None)
    may = allowed(win)
    try:
        h = W.open_hold(win.db.conn, win.case_id) if may else None
    except storage.Errors:
        h = None
    if badge is not None:
        badge.setVisible(h is not None)
        if h:
            badge.setText(f"{W.BADGE}: {h['reason']}")
            badge.setToolTip(f"Na čekanju od {W.fmt_at(h['held_at'])} "
                             f"({h.get('held_name') or h.get('held_by') or '—'})\n{W.hold_text(h)}")
    if action is not None:
        action.setVisible(may)
        action.setEnabled(may and win.case_id is not None and (win.status != "final" or h is not None))
        action.setText("Skini sa čekanja…" if h else ACTION)


def hold_dialog(win) -> HoldDialog | None:
    if win.case_id is None or not allowed(win):
        return None
    return HoldDialog(win.db, win.case_id, win.user, number=win.f_case.text().strip(), parent=win)


def toggle_hold(win) -> bool:
    """The toolbar action: True when something was written."""
    d = hold_dialog(win)
    if d is None or not d.exec():
        return False
    refresh_case(win)
    win.refresh_case_list()
    win.statusBar().showMessage("Slučaj je skinut sa čekanja." if d.current else "Slučaj je stavljen na čekanje.",
                                5000)
    return True


def on_lab_changed(win) -> None:
    """The laboratory register changed on some PC: the lists that depend on orders get their new counts."""
    if getattr(win, "wl_combo", None) is not None and allowed(win):
        win._wl_key = None                 # count again even if no counter moved (a write outside lab_log)
        win.refresh_case_list()


# ---------------------------------------------------------------- the Administrator's pick-list of reasons
class ReasonsDialog(QDialog):
    def __init__(self, db, user=None, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle(SETTINGS_ACTION.rstrip("…"))
        lay = QVBoxLayout(self)
        hint = QLabel("Jedan razlog u svakom redu. Razlog „drugo” (uz obaveznu napomenu) uvek je poslednji.")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.text = QPlainTextEdit("\n".join(r for r in W.reasons(db) if r != W.OTHER))
        lay.addWidget(self.text)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        reset = buttons.addButton("Podrazumevano", QDialogButtonBox.ResetRole)
        reset.clicked.connect(lambda: self.text.setPlainText("\n".join(r for r in W.DEFAULT_REASONS if r != W.OTHER)))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def accept(self):
        try:
            W.set_reasons(self.db, self.text.toPlainText(), self.user)
        except (W.WorklistError, *storage.Errors) as e:
            QMessageBox.warning(self, SETTINGS_ACTION, str(e))
            return
        super().accept()


def show_reasons(win) -> None:
    if win.user is not None and not win.user.can("manage"):
        return
    ReasonsDialog(win.db, win.user, parent=win).exec()
