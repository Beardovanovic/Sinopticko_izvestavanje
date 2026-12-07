"""Helpers of the form reuse tests (optimisation review, finding 5): answers of two different cases of a protocol,
what a form shows widget by widget, what its widgets give back, and a person's use of an open case."""
import copy

from sinoptik import cyto_link, gross
from sinoptik.engine import CHOICE, EXCLUDED_KEY, MULTI, NUMBER, TEXT


# ---------------------------------------------------------------- answers of two different cases
def _value(it, which: str, n: int):
    """A filled answer for the item: case "A" takes the first options, case "B" the last ones."""
    if it.type == CHOICE and it.options:
        o = it.options[0] if which == "A" else it.options[-1]
        out = {it.id: o.id}
        if o.input:
            out[f"{it.id}:{o.id}"] = "12" if which == "A" else "7"
        return out
    if it.type == MULTI and it.options:
        opts = it.options[:2] if which == "A" else it.options[-1:]
        out = {it.id: [o.id for o in opts]}
        for o in opts:
            if o.input:
                out[f"{it.id}:{o.id}"] = "34" if which == "A" else "5"
        return out
    if it.type == NUMBER:
        return {it.id: "12.5" if which == "A" else "3"}
    if it.type == TEXT:
        return {it.id: (f"Pacijent A, polje {n}.\nDrugi red teksta A." if which == "A" else f"Slučaj B {n}")}
    return {}


def answers(p, which: str) -> dict:
    """Case A answers every item; case B a different value, and every third item left empty (A's must go)."""
    a, items = {}, [it for it in p.items() if it.type != "header"]
    for n, it in enumerate(items):
        if which == "B" and n % 3 == 0:
            continue
        a.update(_value(it, which, n))
    ex = [it.id for it in items[:2]] if which == "A" else [it.id for it in items[1:4:2]][::-1]   # one shared
    if ex:
        a[EXCLUDED_KEY] = ex
    if gross.part_ids(p):                                   # the further numbers' boxes of a range
        parts = gross.part_items(p)
        if which == "A":
            a[gross.PARTS_KEY] = [{"num": "11124/26", **_value(parts[0], "A", 1)}, {"num": "11125/26"}]
        else:
            a[gross.PARTS_KEY] = [{"num": "201/26", **_value(parts[0], "B", 2)}]
    return a


def numbers(p, which: str) -> list[str]:
    if not gross.part_ids(p):
        return []
    return {"A": ["11123/26", "11124/26", "11125/26"], "B": ["200/26", "201/26"], "E": []}[which]


# ---------------------------------------------------------------- what a form shows, widget by widget
_PROPS = ("missing", "excluded", "conflict", "filtered", "recording")


def _widget_state(w) -> tuple:
    from PySide6.QtWidgets import (QAbstractButton, QComboBox, QLabel, QLineEdit, QPlainTextEdit)
    rec = [type(w).__name__, w.objectName(), w.isHidden(), w.isEnabled(), w.toolTip(),
           tuple(w.property(k) for k in _PROPS)]
    if isinstance(w, QLabel):
        rec.append(w.text())
    elif isinstance(w, QAbstractButton):
        rec += [w.text(), w.isCheckable() and w.isChecked()]
    elif isinstance(w, QLineEdit):
        rec += [w.text(), w.isReadOnly(), w.isUndoAvailable(), w.isRedoAvailable(), w.isModified(),
                w.cursorPosition(), w.hasSelectedText()]
    elif isinstance(w, QPlainTextEdit):
        doc = w.document()
        rec += [w.toPlainText(), w.isReadOnly(), doc.isUndoAvailable(), doc.isRedoAvailable(), doc.isModified(),
                w.textCursor().position(), w.textCursor().hasSelection(), w.verticalScrollBar().value(),
                w.horizontalScrollBar().value()]
        spell = getattr(w, "_spell", None)
        if spell is not None:
            rec += [sorted(spell._ask), sorted(spell._blocks), spell._timer.isActive()]
    elif isinstance(w, QComboBox):
        rec += [w.currentIndex(), w.count(), w.currentText()]
    bar = w if type(w).__name__ == "DictationBar" else None
    if bar is not None:
        rec += [bar.state, bar.last_audio is None, bar._anchor, bar._span, bar._prefix, bar._toggle_mode]
    return tuple(rec)


def _ours(w) -> bool:
    """Widgets the form made (Qt's own inner widgets, e.g. a scroll area's viewport, are left out)."""
    return not w.objectName().startswith("qt_") and type(w).__name__ in {
        "QLabel", "QLineEdit", "QPlainTextEdit", "QComboBox", "QCheckBox", "QRadioButton", "QToolButton",
        "QPushButton", "QGroupBox", "QWidget", "ItemWidget", "DictationBar", "_ClickLabel"}


def snapshot(form) -> dict:
    from PySide6.QtWidgets import QWidget
    items = []
    for iw in form._all():
        items.append((iw.key, iw.answers is form.answers or iw.box > 1, iw._suggested, iw._loading,
                      _widget_state(iw), [_widget_state(c) for c in iw.findChildren(QWidget) if _ours(c)]))
    boxes = [(sec.id, box.isHidden(), box.title()) for sec, box in form.boxes]
    return {
        "items": items, "boxes": boxes, "filter": form.filter, "numbers": list(form._numbers),
        "read_only": form._read_only, "tools": (form._wording_on, form._training_on, form._dictation_on),
        "extras": len(form.extras), "parts": len(form.part_blocks),
        "first_head": None if form._first_head is None else (form._first_head.text(), form._first_head.isHidden()),
        "cyto": None if form.cyto_status is None else form.cyto_status.text(),
        "lookup": getattr(form.case_lookup, "__func__", None) is type(form)._window_cases,
        "layout": form.inner_lay.count(), "scroll": (form.verticalScrollBar().value(),
                                                     form.horizontalScrollBar().value()),
        "children": sum(1 for c in form.widget().findChildren(QWidget) if _ours(c)),
    }


def collected(form) -> dict:
    """What the widgets give back: every item writes its answer from its widgets (as on any edit)."""
    for w in form._all():
        w.blockSignals(True)
        try:
            w._on_change()
        finally:
            w.blockSignals(False)
    return copy.deepcopy(form.answers)


# ---------------------------------------------------------------- using case A as a person would
def use(form, p, qapp):
    """Everything that leaves a trace on a form while a case is open."""
    from PySide6.QtWidgets import QGroupBox, QLineEdit, QPlainTextEdit
    form.set_numbers(numbers(p, "A"))
    form.add_section(QGroupBox("IMUNOHISTOHEMIJA"))
    form.apply_all_suggestions()
    if form.cyto_status is not None:                    # serous fluid cytology taken into the CAP gyn field
        form.case_lookup = lambda: [{"id": 9, "case_number": "77/26", "protocol_id": cyto_link.SEROUS,
                                     "status": "final", "finalized_at": "2026-12-01T10:00:00",
                                     "created_at": "2026-11-30T09:00:00",
                                     "answers": {"specimen_site": "peritoneal", "category": "mal"}}]
        assert form.take_cytology()
    typed = 0
    for w in form._all():                              # typing (undo history), and a field of a further number
        edit = getattr(w, "edit", None)
        if isinstance(edit, QPlainTextEdit) and typed < 3:
            edit.moveCursor(edit.textCursor().MoveOperation.End)
            edit.insertPlainText(" dopisano rukom")
            typed += 1
        elif isinstance(edit, QLineEdit) and typed < 6:
            edit.insert("9")
            typed += 1
        for e in w.inputs.values():
            e.insert("1")
            break
        bar = getattr(w, "dictation", None)
        if bar is not None:
            bar.last_audio = [0.0, 0.1]
            bar.label.setText("Gotovo – proverite i po potrebi ispravite tekst.")
            bar._prefix, bar._anchor, bar._span = "Pacijent A", 3, 4
        w.set_warning("upozorenje slučaja A")
        w.set_missing(True)
    form.set_wording_visible(False)
    form.set_training_visible(True)
    form.set_dictation_visible(False)
    ids = [it.id for it in p.items()][:5]
    form.set_filter(set(ids))
    form.set_read_only(True)
