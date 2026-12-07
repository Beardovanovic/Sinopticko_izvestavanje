"""One event filter for the whole program instead of one per feature (optimisation review, finding 5).

Several parts of BRPIS watch every event of the application: the time of the last key or mouse press (auto-lock
of the main window and of the other windows), the foot pedal, the USB scanner of case codes and Ctrl+Shift+G of
the bug report. Each was its own filter on the QApplication, so Qt called Python four or more times for each of
the thousands of events a form makes while it is built and shown, only for each filter to see that the event
was not one of its few kinds. Now Qt calls one filter, which looks at the kind of the event once and calls only
the parts that asked for that kind.

Behaviour is as before: the parts are called newest first (the order in which Qt calls filters installed one
after another), the first one that returns True stops the event, an error in one part is reported and the others
still run, and a part goes away by itself when its object is destroyed (as a destroyed filter does in Qt).
"""
from __future__ import annotations

import sys
import weakref

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication

ACTIVITY = (QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.Wheel)   # what counts as someone at the PC


class _Dispatcher(QObject):
    def __init__(self, app):
        super().__init__(app)
        self._parts: list[tuple[weakref.ref, tuple]] = []     # (weak ref to the object, its kinds); newest first
        self._by_kind: dict = {}

    def add(self, owner: QObject, kinds) -> None:
        self.remove(owner)
        ref = weakref.ref(owner)
        self._parts.insert(0, (ref, tuple(kinds)))
        owner.destroyed.connect(lambda *_a, r=ref: self._drop(r))
        self._index()

    def remove(self, owner: QObject) -> None:
        for ref, _kinds in list(self._parts):
            if ref() is owner:
                self._drop(ref)

    def has(self, owner: QObject) -> bool:
        return any(ref() is owner for ref, _kinds in self._parts)

    def _drop(self, ref) -> None:
        parts = [p for p in self._parts if p[0] is not ref]
        if len(parts) != len(self._parts):
            self._parts = parts
            self._index()

    def _index(self) -> None:
        by_kind: dict = {}
        for ref, kinds in self._parts:
            for kind in kinds:
                by_kind.setdefault(kind, []).append(ref)
        self._by_kind = {kind: tuple(refs) for kind, refs in by_kind.items()}

    def eventFilter(self, obj, ev):  # noqa: N802 - Qt's name
        refs = self._by_kind.get(ev.type())
        if refs is None:                   # almost every event: nobody asked for its kind
            return False
        for ref in refs:
            part = ref()
            if part is None:
                continue
            try:
                if part.eventFilter(obj, ev):
                    return True
            except Exception:              # noqa: BLE001 - as Qt does with a filter that fails: report, go on
                sys.excepthook(*sys.exc_info())
        return False


_DISPATCHER: _Dispatcher | None = None


def _dispatcher(app=None) -> _Dispatcher | None:
    global _DISPATCHER
    app = app or QApplication.instance()
    if app is None:
        return None
    try:
        current = _DISPATCHER is not None and _DISPATCHER.parent() is app
    except RuntimeError:                   # its application is gone (a new one was made)
        current = False
    if not current:
        _DISPATCHER = _Dispatcher(app)
        app.installEventFilter(_DISPATCHER)
    return _DISPATCHER


def install(owner: QObject, kinds, app=None) -> None:
    """owner.eventFilter(obj, event) is called for the events of these kinds anywhere in the program, as if owner
    were installed on the application with installEventFilter."""
    d = _dispatcher(app)
    if d is not None:
        d.add(owner, kinds)


def uninstall(owner: QObject) -> None:
    if _DISPATCHER is not None:
        try:
            _DISPATCHER.remove(owner)
        except RuntimeError:               # the application is already gone
            pass


def installed(owner: QObject) -> bool:
    return _DISPATCHER is not None and _DISPATCHER.has(owner)
