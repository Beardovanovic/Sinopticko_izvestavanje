"""C44: the size boxes (mm) of the imaging rule forms: BI-RADS, TI-RADS, O-RADS (it uses the thyroid rows) and LI-RADS.

One validator for all of them. While typing it takes only digits with one decimal (comma or point), so a sign, an
exponent, "nan" or "inf" never get in; a refused key shows a short Serbian tip under the box. Zero can be typed on
the way to „0,5”, but it is not a size: the box keeps it as unfinished and the report's „Nedostaje” list names the
field with the same rule (imaging.size_gaps), so a report with a zero, negative or pasted non-number size is never
signed. The limits are the stores' own: imaging.size_mm (above 0, at most imaging.MAX_MM).
"""
from __future__ import annotations

import re

from PySide6.QtCore import QPoint
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import QLineEdit, QToolTip

from .. import imaging as I

_TYPING = re.compile(r"\d{0,3}([.,]\d?)?")
REFUSED = "Veličina: " + I.SIZE_RULE + "."


class MmValidator(QValidator):
    def validate(self, text: str, pos: int):
        t = text.strip()
        if t == "":
            return QValidator.Acceptable, text, pos
        if not _TYPING.fullmatch(t):
            return QValidator.Invalid, text, pos
        state = QValidator.Acceptable if I.size_mm(t) is not None else QValidator.Intermediate
        return state, text, pos


def _refused(edit: QLineEdit) -> None:
    QToolTip.showText(edit.mapToGlobal(QPoint(0, edit.height())), REFUSED, edit)


def size_box(edit: QLineEdit) -> QLineEdit:
    """Give a size box the shared validator and the Serbian tip on a refused key; returns the box."""
    edit.setValidator(MmValidator(edit))
    edit.setToolTip(REFUSED)
    edit.inputRejected.connect(lambda: _refused(edit))
    return edit
