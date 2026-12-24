"""Scan a slide or cassette label to open its case (P9): the field „Skeniraj ili upiši broj” and what a scan opens
in each main window.

A keyboard-mode scanner is recognised by the program-wide ScanFilter (ui/casecode.py) without clicking anywhere;
the same text can be typed into the small field at the right of the status bar (Ctrl+K puts the cursor there, Enter opens). What
it opens follows the window (`scan_kind`) and never goes past the user's rights:

    main     reporting: the case opens the way a typed number opens it (opens_case, unsaved changes, one open),
             then the Preparati slide of the scanned cassette is selected; grossing mode: the cursor goes to the
             „Ključ kaseta” of that number with the cassette in the status line
    lab      the laboratory board (also the Citologija bench): the cards of that case and block are marked and
             scrolled into view
    skener   the Skener board: the open card whose label readings name that case is marked; a scan never gives a
             number to a card (coordinator, 4 Dec)

A code that names no case, or a case the user may not open, gives one quiet line in the status bar:
„Nije pronađen slučaj za …”. The case code of the grossing sheet keeps its v0.42 behaviour in the reporting window
(asks after recent input, offers a new case to those who may start one).
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import QApplication, QLineEdit

from .. import casenum, gross
from .. import scan_open as SO
from ..auth import opens_case

MESSAGE_MS = 8000
MARK_MS = 6000                 # how long a found card stays marked
FIELD_WIDTH = 190


def _say(win, text: str) -> None:
    try:
        win.statusBar().showMessage(text, MESSAGE_MS)
    except RuntimeError:                                  # the window is gone
        pass


def not_found(win, text: str) -> None:
    _say(win, SO.NOT_FOUND.format(text=" ".join((text or "").split())[:40]))


# ------------------------------------------------------------------ the field

class ScanField(QLineEdit):
    """„Skeniraj ili upiši broj”: Enter opens what was typed or scanned, then the field empties."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setPlaceholderText(SO.FIELD_TEXT)
        self.setToolTip(SO.FIELD_TIP)
        self.setClearButtonEnabled(True)
        self.setMaximumWidth(FIELD_WIDTH)
        self.setObjectName("scanField")
        self.returnPressed.connect(self.go)

    def go(self) -> None:
        text = self.text().strip()
        if not text:
            return
        self.clear()
        deliver(self.win, text, ask=False, typed=True)


def install(win, kind: str) -> ScanField:
    """Puts the field at the right of the window's status bar – always visible, also when a long toolbar hides
    its last buttons – and makes the window answer scans (ScanFilter listens to it)."""
    from . import casecode as casecode_ui
    win.scan_kind = kind
    field = ScanField(win)
    win.scan_field = field
    win.statusBar().addPermanentWidget(field)
    QShortcut(QKeySequence(SO.SHORTCUT), win, lambda: (field.setFocus(Qt.ShortcutFocusReason), field.selectAll()),
              context=Qt.WindowShortcut)
    casecode_ui.ensure_scan_filter()
    return field


# ------------------------------------------------------------------ dispatch

def deliver(win, text: str, ask: bool = False, typed: bool = False) -> None:
    """A scan (typed=False) or the field (typed=True) in window `win`."""
    if win is None or getattr(win, "_locked", False) or getattr(win, "locked", False):
        return
    if QApplication.activeModalWidget() is not None:
        return
    kind = getattr(win, "scan_kind", "main" if hasattr(win, "open_scanned") else "")
    refused = SO.refusal(text)                            # RO5a: an order's code never opens or marks a case
    if refused:
        if kind:
            _say(win, refused)
        return
    target = SO.parse(text)
    if target is None:
        if kind:
            not_found(win, text)
        return
    if kind == "main":
        open_in_main(win, target, ask, typed, text)
    elif kind == "lab":
        find_on_board(win, target, text)
    elif kind == "skener":
        find_on_scanner(win, target, text)


# ------------------------------------------------------------------ reporting and grossing

def is_open(win, case: str) -> bool:
    return win.case_id is not None and case in casenum.case_numbers(win.f_case.text(), saved=True)  # the open case


def open_in_main(win, t: SO.Target, ask: bool, typed: bool, text: str) -> None:
    if t.code is None and not typed:
        win.open_scanned(t.case, ask)                     # the case code: v0.42 as it was
        return
    if not is_open(win, t.case):
        found = [r for r in win.db.numbered_cases(t.case) if opens_case(win.user, r)]
        if not found:
            not_found(win, text)
            return
        win.open_scanned(t.case, ask and not typed)       # rights, unsaved changes, one open – as a typed number
        if not is_open(win, t.case):
            return                                        # declined, or several cases with the number (listed left)
    if t.code:
        if getattr(win, "grossing", False):
            show_cassette_key(win, t)
        else:
            select_slide(win, t)
    else:
        _say(win, f"Otvoren je slučaj {t.case}.")


def select_slide(win, t: SO.Target) -> bool:
    """Selects the first slide of the scanned cassette in Preparati (the slide index knows the cassette of a
    scan, not the number of the slide on the label)."""
    panel = getattr(win, "slide_panel", None)
    view = getattr(panel, "view", None)
    if view is None:
        return False
    slides = getattr(panel, "_slides", {}) or {}
    skip = set(getattr(panel, "_maybe", ()) or ()) | set(getattr(panel, "_et", ()) or ())
    for i in range(view.count()):
        li = view.item(i)
        folder = li.data(Qt.UserRole)
        sl = slides.get(folder)
        if sl is None or folder in skip or not SO.block_matches(sl.code, t.code) or (sl.case_number and sl.case_number != t.case):
            continue
        view.setCurrentItem(li)
        view.scrollToItem(li)
        _say(win, f"Slučaj {t.what()} – preparat je izabran u listi Preparati.")
        return True
    _say(win, f"Slučaj {t.case} je otvoren; među skeniranim preparatima nema preparata za {t.what()}.")
    return False


def show_cassette_key(win, t: SO.Target) -> bool:
    """Grossing: the cursor in „Ključ kaseta” of the scanned number, on the cassette's line when there is one."""
    form = getattr(win, "form", None)
    if form is None:
        return False
    nums = casenum.case_numbers(win.f_case.text(), saved=True)
    pos = nums.index(t.case) + 1 if t.case in nums else 1
    w = form.widget_for(gross.box_key("gross_cassettes", pos)) if hasattr(form, "widget_for") else None
    edit = getattr(w, "edit", None)
    what = t.what()
    if w is None or edit is None or not w.isVisible():
        _say(win, f"Otvoren je slučaj {what}.")
        return False
    form.ensureWidgetVisible(w, 0, 120)
    edit.setFocus(Qt.OtherFocusReason)
    if hasattr(edit, "toPlainText"):
        at = SO.cassette_line(edit.toPlainText(), t.code)
        cur = edit.textCursor()
        cur.setPosition(at if at >= 0 else len(edit.toPlainText()))
        if at >= 0:
            cur.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
        edit.setTextCursor(cur)
    _say(win, f"Slučaj {what} – Ključ kaseta.")
    return True


# ------------------------------------------------------------------ boards

def _mark(cards, area_of, win) -> None:
    for c in cards:
        c.setProperty("found", True)
        c.style().unpolish(c)
        c.style().polish(c)
    if cards:
        area = area_of(cards[0])
        if area is not None:
            area.ensureWidgetVisible(cards[0], 0, 40)

    def clear():
        for c in cards:
            try:
                c.setProperty("found", False)
                c.style().unpolish(c)
                c.style().polish(c)
            except RuntimeError:                          # the card was rebuilt meanwhile
                pass
    if cards:                                             # DW1: dropped with the cards (a rebuilt board)
        QTimer.singleShot(MARK_MS, cards[0], clear)


def cards_word(n: int) -> str:
    """1 kartica, 2-4 kartice, 5+ kartica (11-14: kartica)."""
    word = "kartice" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "kartica"
    return f"{n} {word}"


def find_on_board(win, t: SO.Target, text: str) -> list:
    """The laboratory board: cards of the case; of the block when the block is written as the label's cassette."""
    if hasattr(win, "reload"):
        win.reload()
    of_case, areas = [], {}
    for col in getattr(win, "columns", {}).values():
        for c in col.cards:
            if SO.order_matches(c.order, t):
                of_case.append(c)
                areas[id(c)] = col.area
    of_block = [c for c in of_case if SO.block_matches(c.order.get("block"), t.code)]
    found = of_block or of_case
    if not found:
        not_found(win, text)
        return []
    _mark(found, lambda c: areas.get(id(c)), win)
    what = t.what() if of_block else t.case
    _say(win, f"{what}: {cards_word(len(found))} na tabli.")
    return found


def find_on_scanner(win, t: SO.Target, text: str) -> list:
    """The Skener board: open cards whose label readings name the case (highlight only, never assigns)."""
    found = [c for c in getattr(win, "cards", {}).values()
             if any(SO.text_names(v, t.case) for v in (c.order.get("readings") or {}).values() if isinstance(v, str))]
    if not found:
        not_found(win, text)
        return []
    _mark(found, lambda c: getattr(win, "scroll", None), win)
    _say(win, f"{t.case}: {len(found)} narudžbenica sa tim brojem u čitanju.")
    return found
