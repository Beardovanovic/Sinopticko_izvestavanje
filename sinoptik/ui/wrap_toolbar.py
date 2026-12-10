"""A toolbar that wraps onto a second (third …) row instead of hiding buttons behind » (Bojan 10 Dec 2026).

Qt's QToolBar puts the buttons that do not fit into a small » popup at the right end. On the Administrator's
reporting window that popup held half of the options and closed as soon as the mouse left it. WrapToolBar is a
QToolBar (so every install() that calls toolbar.addAction / insertAction / insertWidget / addSeparator, and every
`isinstance(tb, QToolBar)` check, works unchanged), but it lays its buttons out itself, in rows:

- the buttons keep their order; when the next one does not fit in the width of the window it starts a new row;
- a separator never starts or ends a row (it is simply not drawn there);
- the rows are redone live when the window is resized, an option is shown or hidden (apply_role, another user) or a
  button's text changes (counters such as „Laboratorija (3)”);
- by width, not by account level: a toolbar whose buttons fit keeps exactly one row and looks as before;
- the » extension button is never shown.

Buttons are made the way QToolBar makes them (auto-raise, no keyboard focus, the toolbar's button style), and they
are children of the toolbar, so the theme's „QToolBar QToolButton” rules, tooltips and shortcuts stay the same.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, QSize, Qt
from PySide6.QtGui import QAction, QPainter
from PySide6.QtWidgets import QSizePolicy, QStyle, QStyleOption, QToolBar, QToolButton, QWidget, QWidgetAction


class _Separator(QWidget):
    """The thin line between groups of buttons, drawn by the style exactly like QToolBar's own separator."""

    def __init__(self, toolbar: QToolBar):
        super().__init__(toolbar)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Minimum)

    def _option(self) -> QStyleOption:
        opt = QStyleOption()
        opt.initFrom(self)
        opt.state |= QStyle.State_Horizontal
        return opt

    def sizeHint(self) -> QSize:                                    # noqa: N802 (Qt name)
        ext = self.style().pixelMetric(QStyle.PM_ToolBarSeparatorExtent, self._option(), self.parentWidget())
        return QSize(ext, ext)

    def paintEvent(self, _event):                                   # noqa: N802 (Qt name)
        p = QPainter(self)
        self.style().drawPrimitive(QStyle.PE_IndicatorToolBarSeparator, self._option(), p, self.parentWidget())


class WrapToolBar(QToolBar):
    """QToolBar whose buttons wrap onto more rows when the window is too narrow; never shows the » popup."""

    def __init__(self, title: str = "", parent: QWidget | None = None):
        super().__init__(title, parent)
        self._items: list[tuple[QAction, QWidget]] = []      # in the order of self.actions()
        self._owned: set[int] = set()                         # separators and buttons made here (not tb.addWidget)
        self._row_count = 1
        self._hint_height = -1
        self._busy = False
        self.toolButtonStyleChanged.connect(self._restyle)
        self.iconSizeChanged.connect(self._restyle)

    # ------------------------------------------------------------------ what the tests and the windows ask
    def row_count(self) -> int:
        """How many rows the visible buttons take at the current width."""
        return self._row_count

    def item_widget(self, action: QAction) -> QWidget | None:
        """The button (or the widget) that shows `action` on this toolbar."""
        for a, w in self._items:
            if a is action:
                return w
        return None

    def widgetForAction(self, action: QAction) -> QWidget | None:     # noqa: N802 (Qt name)
        return self.item_widget(action)

    # ------------------------------------------------------------------ actions → widgets
    def actionEvent(self, event):                                   # noqa: N802 (Qt name)
        kind, action = event.type(), event.action()
        if kind == QEvent.ActionAdded:
            self._add(action, event.before())
        elif kind == QEvent.ActionRemoved:
            self._remove(action)
        elif kind == QEvent.ActionChanged:
            pass                                    # text, visibility or enabled state: the rows are redone below
        else:
            super().actionEvent(event)
            return
        self._relayout()

    def _add(self, action: QAction, before: QAction | None) -> None:
        if action.isSeparator():
            w: QWidget = _Separator(self)
            self._owned.add(id(w))
        elif isinstance(action, QWidgetAction) and (got := action.requestWidget(self)) is not None:
            w = got
        else:
            btn = QToolButton(self)
            btn.setAutoRaise(True)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setIconSize(self.iconSize())
            btn.setToolButtonStyle(self.toolButtonStyle())
            btn.setDefaultAction(action)
            btn.triggered.connect(self.actionTriggered)
            w = btn
            self._owned.add(id(w))
        at = len(self._items)
        if before is not None:
            at = next((i for i, (a, _) in enumerate(self._items) if a is before), at)
        self._items.insert(at, (action, w))
        w.setVisible(action.isVisible())

    def _remove(self, action: QAction) -> None:
        for i, (a, w) in enumerate(self._items):
            if a is action:
                del self._items[i]
                if id(w) in self._owned:
                    self._owned.discard(id(w))
                    w.hide()
                    w.deleteLater()
                else:                               # a widget of a QWidgetAction (tb.addWidget): give it back
                    a.releaseWidget(w)
                return

    def _restyle(self, *_args) -> None:
        for a, w in self._items:
            if isinstance(w, QToolButton) and w.defaultAction() is a:
                w.setIconSize(self.iconSize())
                w.setToolButtonStyle(self.toolButtonStyle())
        self._relayout()

    # ------------------------------------------------------------------ the rows
    def _margin(self) -> int:
        st = self.style()
        return st.pixelMetric(QStyle.PM_ToolBarItemMargin, None, self) + \
            st.pixelMetric(QStyle.PM_ToolBarFrameWidth, None, self)

    def _spacing(self) -> int:
        return max(0, self.style().pixelMetric(QStyle.PM_ToolBarItemSpacing, None, self))

    def _handle(self) -> int:
        return self.style().pixelMetric(QStyle.PM_ToolBarHandleExtent, None, self) if self.isMovable() else 0

    def _rows(self, width: int) -> list[list[tuple[QAction, QWidget, QSize]]]:
        """The visible items split into rows that fit `width`; separators at a row's start or end are left out."""
        avail = max(1, width - 2 * self._margin() - self._handle())
        sp = self._spacing()
        rows: list[list[tuple[QAction, QWidget, QSize]]] = [[]]
        used = 0
        for a, w in self._items:
            if not a.isVisible():
                continue
            sh = w.sizeHint().expandedTo(w.minimumSizeHint()) if not isinstance(w, _Separator) else w.sizeHint()
            need = sh.width() + (sp if rows[-1] else 0)
            if rows[-1] and used + need > avail:
                rows.append([])
                used, need = 0, sh.width()
            rows[-1].append((a, w, sh))
            used += need
        for row in rows:
            while row and isinstance(row[0][1], _Separator):
                row.pop(0)
            while row and isinstance(row[-1][1], _Separator):
                row.pop()
        return [r for r in rows if r] or [[]]

    @staticmethod
    def _row_height(row) -> int:
        return max((sh.height() for _a, w, sh in row if not isinstance(w, _Separator)), default=0)

    def _height_for(self, width: int) -> int:
        rows = self._rows(width)
        content = sum(self._row_height(r) for r in rows) + self._spacing() * (len(rows) - 1)
        return content + 2 * self._margin()

    def _one_row_width(self) -> int:
        rows = self._rows(10 ** 7)
        sp = self._spacing()
        row = rows[0]
        return sum(sh.width() for _a, _w, sh in row) + sp * max(0, len(row) - 1) + 2 * self._margin() + \
            self._handle()

    def _relayout(self) -> None:
        if self._busy:
            return
        self._busy = True
        try:
            self._place()
        finally:
            self._busy = False

    def _place(self) -> None:
        m, sp = self._margin(), self._spacing()
        left = m + self._handle()
        avail = max(1, self.width() - left - m)
        rows = self._rows(self.width())
        shown: set[int] = set()
        y = m
        for row in rows:
            rh = self._row_height(row)
            used = sum(sh.width() for _a, _w, sh in row) + sp * max(0, len(row) - 1)
            grow = [w for _a, w, _sh in row if w.sizePolicy().expandingDirections() & Qt.Horizontal
                    and not isinstance(w, (QToolButton, _Separator))]
            extra = max(0, avail - used) // len(grow) if grow else 0
            x = left
            for _a, w, sh in row:
                wd = sh.width() + (extra if w in grow else 0)
                if isinstance(w, (QToolButton, _Separator)) or \
                        w.sizePolicy().expandingDirections() & Qt.Vertical:
                    h, top = rh, y
                else:
                    h = min(rh, sh.height())
                    top = y + (rh - h) // 2
                w.setGeometry(QRect(x, top, wd, h))
                shown.add(id(w))
                x += wd + sp
            y += rh + sp
        for _a, w in self._items:
            want = id(w) in shown
            if w.isHidden() == want:
                w.setVisible(want)
        self._row_count = len(rows)
        height = self._height_for(self.width())
        if height != self._hint_height:
            self._hint_height = height
            self.updateGeometry()                   # the main window gives the toolbar its new height

    # ------------------------------------------------------------------ sizes for the main window
    def sizeHint(self) -> QSize:                                    # noqa: N802 (Qt name)
        width = self._one_row_width()
        return QSize(width, self._height_for(self.width() if self.width() > 1 else width))

    def minimumSizeHint(self) -> QSize:                             # noqa: N802 (Qt name)
        widest = max((w.sizeHint().width() for a, w in self._items if a.isVisible()), default=0)
        return QSize(widest + 2 * self._margin() + self._handle(), self.sizeHint().height())

    def hasHeightForWidth(self) -> bool:                            # noqa: N802 (Qt name)
        return True

    def heightForWidth(self, width: int) -> int:                    # noqa: N802 (Qt name)
        return self._height_for(width)

    def resizeEvent(self, event):                                   # noqa: N802 (Qt name)
        super().resizeEvent(event)
        self._relayout()

    def event(self, event):
        result = super().event(event)
        # a button's text changed („Laboratorija (3)”), the style changed (Svetla / Tamna / Skener) …
        if event.type() in (QEvent.LayoutRequest, QEvent.StyleChange, QEvent.FontChange, QEvent.Show):
            self._relayout()
        return result
