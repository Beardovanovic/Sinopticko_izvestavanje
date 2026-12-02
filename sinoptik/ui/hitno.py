"""The „Hitno” mark in the windows (schema 21; the rules are in sinoptik/hitno.py): the check box of the forms that
make an order, the red HITNO mark of a card and the HITNO cell of a table row. Colours only through theme.py (the
`alarm` token, light and dark)."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QLabel

from .. import hitno as H
from ..auth import ui_visible
from . import theme


def may_set(user) -> bool:
    """The box and the action show: a pathologist or the Administrator, on a PC whose workplace offers it."""
    return H.may_set(user) and ui_visible(user, H.UI_OPTION)


def may_switch(lab, user, order: dict) -> bool:
    """„Označi kao hitno” / „Ukloni oznaku hitno” on this open order (lab: CaseDB.lab)."""
    return may_set(user) and lab.may_switch_hitno(user, order)


def checkbox(parent=None) -> QCheckBox:
    box = QCheckBox(H.LABEL, parent)
    box.setObjectName("hitnoBox")
    box.setToolTip(H.TIP)
    return box


def badge(parent=None) -> QLabel:
    mark = QLabel(H.BADGE, parent)
    mark.setObjectName("hitnoBadge")
    mark.setToolTip(H.TIP)
    return mark


def mark_item(item, on: bool) -> None:
    """A table or list cell that says HITNO (in the alarm colour) or nothing."""
    item.setText(H.BADGE if on else "")
    theme.set_item_tone(item, H.TONE if on else None)
    item.setToolTip(H.TIP if on else "")
