"""v0.55: „Izgled” – light and dark look of the whole program, in one place.

Every colour that a window shows lives here, as a named token with a light and a dark value; the windows ask for a
token (color(), hex(), set_tone(), set_item_tone(), bind_html()) and never write a colour of their own
(tests/test_theme.py fails on a new hard-coded colour). The choice is Svetla / Tamna / Kao sistem (follows the
Windows setting), per user on this computer (QSettings, not the shared database), applied at once without a restart.

What is printed or exported is NOT themed: reports, the gross sheet, labels, codes, laboratory orders, PDF and Excel
stay black on white, and the A4 picture of a sheet on screen keeps white paper. Code that draws paper marks its lines
with the comment „# paper”. Photos and slide images are shown unaltered.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

LIGHT, DARK, SYSTEM = "light", "dark", "system"
MODES = (LIGHT, DARK, SYSTEM)
MODE_LABELS = {LIGHT: "Svetla", DARK: "Tamna", SYSTEM: "Kao sistem"}
DEFAULT_MODE = LIGHT                     # until a user chooses: the program looks as it always did
SETTINGS_PREFIX = "izgled"               # QSettings("IOV", "Sinoptik"): izgled/<korisnik>, izgled/poslednji
LAST_KEY = f"{SETTINGS_PREFIX}/poslednji"
TONE_ROLE = int(Qt.UserRole) + 4242      # the tone of a list/table item, so that a switch can repaint it

# ------------------------------------------------------------------------------------------------ the two palettes
# Light values are the colours the program had before v0.55 (a few greys darkened to reach WCAG AA on white).
TOKENS: dict[str, dict[str, str]] = {
    LIGHT: {
        # surfaces and text
        "window": "#efefef", "base": "#ffffff", "alt_base": "#f7f7f7", "button": "#efefef",
        "text": "#000000", "text_soft": "#222222", "muted": "#5f6b78", "disabled": "#7d858f",
        "border": "#c8d3e0", "border_strong": "#999999", "edge": "#efefef",
        "highlight": "#2a6fb0", "highlight_text": "#ffffff", "link": "#1f5fbf", "link_visited": "#6a3fa0",
        "tooltip_bg": "#ffffdc", "tooltip_text": "#000000",
        "accent": "#1f3a5f",             # group titles, column headers of the board
        # meanings (text colours)
        "ok": "#1e7b34", "warn": "#a84a08", "alarm": "#b3261e", "staining": "#c0392b", "required": "#c0392b",
        "expired": "#8a4b00", "inactive": "#616d7a", "info": "#1f5fbf", "suggestion": "#1e6b3a",
        "spell": "#d0312d",               # P16: wavy underline of a misspelled word
        "note_link": "#2a5d9f", "excluded": "#7a838d",
        # laboratory order states
        "state_proposed": "#8a4b00", "state_ordered": "#5c5200", "state_working": "#1f5fbf",
        "state_done": "#1e7b34", "state_impossible": "#b3261e", "state_rejected": "#b3261e",
        "state_cancelled": "#5f6b78",
        # report form
        "group_bg": "#fbfcfe", "missing_border": "#e67e22", "missing_bg": "#fff8f0", "note_bg": "#f7f9fc",
        "banner_bg": "#e8f4ea", "banner_text": "#1e6b3a", "banner_warn_bg": "#fff4e0", "banner_warn_text": "#8a4b00",
        # laboratory strip under the toolbar and its tracking boxes
        "strip_bg": "#f3f7fd", "strip_border": "#9db7dd", "track_bg": "#ffffff",
        # laboratory board cards
        "card_bg": "#ffffff", "card_border": "#b9c2cc",
        "card_ordered_bg": "#fff2a8", "card_ordered_border": "#d9bf45",
        "card_working_bg": "#ffffff", "card_working_border": "#9aa7b4",
        "card_sent_bg": "#eaf1fb", "card_sent_border": "#9db7dd",
        "card_done_bg": "#d9f2dc", "card_done_border": "#7fbf8a",
        # schema 21: red is only for „Hitno” (the pale red „Nije moguće” had until then); „Nije moguće” is grey
        "card_hitno_bg": "#f1e4e4", "card_hitno_border": "#cfa3a3",
        "card_impossible_bg": "#dcdcdc", "card_impossible_border": "#999999",
        "card_tag": "#51606f",
        # dictation button
        "mic_border": "#2e86c1", "mic_bg": "#eaf2fb",
        "mic_off_border": "#bbbbbb", "mic_off_bg": "#f2f2f2", "mic_off_text": "#8a8a8a",
        "mic_rec_border": "#c0392b", "mic_rec_bg": "#fdecea", "mic_rec_text": "#b3261e",
        "live_text": "#6b6b6b",          # words still being recognised (italic)
        # dictation comparison (marked differences)
        "diff_wrong_bg": "#ffdddd", "diff_wrong_text": "#aa0000", "diff_right_text": "#007700",
        "diff_missing_text": "#aa0000", "diff_extra_bg": "#ffee99", "diff_extra_text": "#7a4c00",
        # A4 position picker: what is drawn around the paper
        "ruler_text": "#5a5a5a",
        # breast diagram of the imaging centre (ui/breast_map.py) and its markers, coloured by the BI-RADS category
        "map_skin": "#fbf3ee", "map_line": "#7a6a62", "map_grid": "#b7aaa2", "map_areola": "#d9a88f",
        "map_node": "#e9eef5", "map_node_line": "#6d86a8", "map_select": "#1f5fbf",
        "mk_benign": "#1e7b34", "mk_probably": "#8a6a00", "mk_suspicious": "#b04a06", "mk_malignant": "#b3261e",
        "mk_known": "#6a3fa0", "mk_none": "#5f6b78", "mk_text": "#ffffff",
        # NM-2 pictograms of the thyroid form (ui/tirads_icons.py): grey levels of an ultrasound picture
        "ic_tissue": "#a9a9a9", "ic_muscle": "#6f6f6f", "ic_dark": "#1c1c1c", "ic_bright": "#f4f4f4",
        "ic_line": "#3d3d3d",
        # NM-4: the Betezda badge of a signed thyroid cytology (I and III grey-blue, II green, IV and V orange, VI red)
        "bt_unsure": "#4f6d8a", "bt_benign": "#1e7b34", "bt_suspicious": "#b04a06", "bt_malignant": "#b3261e",
        "bt_none": "#5f6b78", "bt_text": "#ffffff",
        # P13 drawing on grossing photos (ui/photo_draw.py): the same in both looks – a photo is never themed
        "draw_red": "#e53935", "draw_yellow": "#fdd835", "draw_green": "#43a047", "draw_blue": "#1e88e5",
        "draw_white": "#ffffff", "draw_halo": "#000000",
    },
    DARK: {
        "window": "#1f2227", "base": "#2a2e35", "alt_base": "#30343c", "button": "#353a42",
        "text": "#e6e8eb", "text_soft": "#d6d9dd", "muted": "#a3adb9", "disabled": "#6f7782",
        "border": "#3e444d", "border_strong": "#59606a", "edge": "#949fac",
        "highlight": "#2f6db0", "highlight_text": "#ffffff", "link": "#86b6ff", "link_visited": "#c3a5f0",
        "tooltip_bg": "#353a42", "tooltip_text": "#e6e8eb",
        "accent": "#a5c8f0",
        "ok": "#62cc7d", "warn": "#f2a35c", "alarm": "#ff7d74", "staining": "#ff6f63", "required": "#ff7d74",
        "expired": "#e8bb5a", "inactive": "#98a2ae", "info": "#86b6ff", "suggestion": "#74d391",
        "spell": "#ff6b63",
        "note_link": "#86b6ff", "excluded": "#868f99",
        "state_proposed": "#e8bb5a", "state_ordered": "#dcd06a", "state_working": "#86b6ff",
        "state_done": "#62cc7d", "state_impossible": "#ff7d74", "state_rejected": "#ff7d74",
        "state_cancelled": "#a3adb9",
        "group_bg": "#24282e", "missing_border": "#e8903f", "missing_bg": "#33281c", "note_bg": "#2a2e35",
        "banner_bg": "#1c3324", "banner_text": "#8fe0a5", "banner_warn_bg": "#3a2d16", "banner_warn_text": "#f2c674",
        "strip_bg": "#1e2632", "strip_border": "#3f5a7d", "track_bg": "#2a2e35",
        "card_bg": "#272b32", "card_border": "#4a515b",
        "card_ordered_bg": "#433c17", "card_ordered_border": "#a8933a",
        "card_working_bg": "#272b32", "card_working_border": "#6f7a88",
        "card_sent_bg": "#1c2e4a", "card_sent_border": "#4d6e9c",
        "card_done_bg": "#1a3522", "card_done_border": "#4f9a5e",
        "card_hitno_bg": "#3b2426", "card_hitno_border": "#9a5a5c",
        "card_impossible_bg": "#353a42", "card_impossible_border": "#59606a",
        "card_tag": "#aab4bf",
        "mic_border": "#4a90d0", "mic_bg": "#1e2a3a",
        "mic_off_border": "#4a4f57", "mic_off_bg": "#2a2d33", "mic_off_text": "#7c838d",
        "mic_rec_border": "#ff6f63", "mic_rec_bg": "#3d2224", "mic_rec_text": "#ff8f86",
        "live_text": "#a3adb9",
        "diff_wrong_bg": "#4a2224", "diff_wrong_text": "#ffb4ad", "diff_right_text": "#74d391",
        "diff_missing_text": "#ff8f86", "diff_extra_bg": "#463b12", "diff_extra_text": "#f5d670",
        "ruler_text": "#a3adb9",
        "map_skin": "#3a312d", "map_line": "#cdb9ae", "map_grid": "#7c6e67", "map_areola": "#8a5a48",
        "map_node": "#24364d", "map_node_line": "#86a8d6", "map_select": "#86b6ff",
        "mk_benign": "#4cb866", "mk_probably": "#d1a52a", "mk_suspicious": "#ee8a42", "mk_malignant": "#f0726a",
        "mk_known": "#b591ee", "mk_none": "#a3adb9", "mk_text": "#111111",
        "ic_tissue": "#8c8c8c", "ic_muscle": "#555555", "ic_dark": "#0b0b0b", "ic_bright": "#f2f2f2",
        "ic_line": "#d2d2d2",
        "bt_unsure": "#8fb0d0", "bt_benign": "#4cb866", "bt_suspicious": "#ee8a42", "bt_malignant": "#f0726a",
        "bt_none": "#a3adb9", "bt_text": "#111111",
        "draw_red": "#e53935", "draw_yellow": "#fdd835", "draw_green": "#43a047", "draw_blue": "#1e88e5",
        "draw_white": "#ffffff", "draw_halo": "#000000",
    },
}

# ------------------------------------------------------------------------------------------------ workplace looks
# v0.64.2: a PC whose workplace role has a look of its own shows it to everyone signed in there, in both Svetla and
# Tamna. Only the surfaces and the accent change (toolbar band, selected rows, primary buttons, focus rings, the
# underline of the open tab, group titles); every colour that carries a meaning (ok / warn / alarm, order states,
# lab cards) stays as in TOKENS, so a warning means the same on every PC. Keys missing here come from TOKENS.
# The extra keys (band_*, primary_*, focus, tab_line) exist only in a workplace look: without one the program is
# drawn exactly as before.
WORKPLACE_LOOKS: dict[str, dict[str, dict[str, str]]] = {
    "scanner": {                         # „Skener”: pink
        LIGHT: {
            "window": "#ffe8f4", "base": "#fff6fb", "alt_base": "#fff0f7", "button": "#fad6e7", "group_bg": "#fff2f8",
            "border": "#e8aac8", "edge": "#ffe8f4",
            "highlight": "#b0306a", "highlight_text": "#ffffff", "link": "#a3205e",
            "accent": "#8c1d52",
            "strip_bg": "#ffeaf5", "strip_border": "#de98bb",
            "band_bg": "#ad1457", "band_text": "#ffffff", "band_hover": "#8e0f47",
            "primary_bg": "#c2185b", "primary_text": "#ffffff", "primary_hover": "#ad1457",
            "focus": "#d81b60", "tab_line": "#d81b60",
        },
        DARK: {
            "window": "#2b1622", "base": "#361d2c", "alt_base": "#3e2233", "button": "#47273a", "group_bg": "#311a27",
            "border": "#5a3349", "border_strong": "#7a4b66", "edge": "#b08aa0",
            "highlight": "#a8326a", "highlight_text": "#ffffff", "link": "#ff9cc8",
            "accent": "#f4a6c8", "tooltip_bg": "#47273a",
            "strip_bg": "#3a1d2e", "strip_border": "#8a4570", "track_bg": "#361d2c",
            "band_bg": "#7a1f4b", "band_text": "#ffe6f1", "band_hover": "#952a5e",
            "primary_bg": "#a8326a", "primary_text": "#ffffff", "primary_hover": "#bd3f7a",
            "focus": "#f06ba5", "tab_line": "#f06ba5",
        },
    },
}
LOOK_PAIRS = (("band_text", "band_bg"), ("band_text", "band_hover"), ("primary_text", "primary_bg"),
              ("primary_text", "primary_hover"))       # checked for AA like PAIRS
LOOK_EDGES = (("focus", "window"), ("focus", "base"), ("tab_line", "window"))   # visible (3:1)
LOOK_QSS = """
QToolBar { background: {band_bg}; border: none; padding: 2px; spacing: 4px; }
QToolBar QLabel, QToolBar QToolButton { color: {band_text}; }
QToolBar QToolButton { background: transparent; border: 1px solid transparent; border-radius: 4px; padding: 3px 8px; }
QToolBar QToolButton:hover { background: {band_hover}; }
QToolBar QToolButton:pressed, QToolBar QToolButton:checked { background: {band_hover}; border-color: {band_text}; }
QPushButton[primary="true"], QPushButton:default { background: {primary_bg}; color: {primary_text};
    border: 1px solid {primary_hover}; border-radius: 4px; padding: 3px 10px; }
QPushButton[primary="true"] { font-weight: 600; min-width: 64px; }
QPushButton[primary="true"]:hover, QPushButton:default:hover { background: {primary_hover}; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QListView:focus,
QListWidget:focus, QTreeView:focus, QTableView:focus { border: 2px solid {focus}; border-radius: 3px; }
QTabBar::tab:selected { border-bottom: 3px solid {tab_line}; color: {accent}; }
QMenuBar { background: {band_bg}; color: {band_text}; }
QMenuBar::item:selected { background: {band_hover}; }
"""

# Text tokens that carry a meaning, with the surfaces they are shown on: tests/test_theme.py checks WCAG AA (4.5:1)
# for every pair in both palettes.
STATUS_TEXT = ("text", "text_soft", "muted", "ok", "warn", "alarm", "staining", "required", "expired", "inactive",
               "info", "suggestion", "note_link", "accent", "link", "live_text",
               "state_proposed", "state_ordered", "state_working", "state_done", "state_impossible",
               "state_rejected", "state_cancelled")
SURFACES = ("window", "base", "alt_base", "group_bg")
PAIRS = (  # (text, background) pairs that appear together outside the general surfaces
    ("text", "missing_bg"), ("muted", "missing_bg"), ("text", "note_bg"),
    ("banner_text", "banner_bg"), ("banner_warn_text", "banner_warn_bg"),
    ("text", "strip_bg"), ("accent", "strip_bg"), ("warn", "strip_bg"), ("expired", "strip_bg"), ("muted", "strip_bg"),
    ("text", "track_bg"), ("tooltip_text", "tooltip_bg"), ("highlight_text", "highlight"),
    ("text", "mic_bg"), ("mic_rec_text", "mic_rec_bg"),
    ("diff_wrong_text", "diff_wrong_bg"), ("diff_extra_text", "diff_extra_bg"),
    ("diff_right_text", "base"), ("diff_missing_text", "base"),
    ("text", "map_skin"), ("muted", "map_skin"), ("text_soft", "map_node"),
) + tuple(("mk_text", f"mk_{k}") for k in ("benign", "probably", "suspicious", "malignant", "known", "none")) + tuple((t, f"card{s}_bg") for s in ("", "_ordered", "_working", "_sent", "_done", "_impossible")
          for t in ("text", "text_soft", "card_tag", "expired", "accent"))
VISIBLE_ONLY = (("disabled", "window"), ("disabled", "base"), ("mic_off_text", "mic_off_bg"),
                ("excluded", "window"), ("excluded", "group_bg"))  # dimmed on purpose: visible (3:1), not AA
EDGES = (("border", "window"), ("missing_border", "missing_bg"), ("strip_border", "strip_bg"),
         ("mic_border", "mic_bg"), ("mic_rec_border", "mic_rec_bg"), ("map_line", "map_skin"),
         ("map_line", "base"), ("map_node_line", "map_node"), ("map_select", "map_skin"), ("ic_line", "base"),
         ("ic_bright", "ic_tissue"), ("ic_tissue", "ic_dark"))


# ------------------------------------------------------------------------------------------------ state
class _Notifier(QObject):
    changed = Signal(str)                # the scheme now shown: "light" or "dark"


_state = {"mode": DEFAULT_MODE, "scheme": LIGHT, "notifier": None, "watching": False, "look": None}
_bound: dict = {}                        # id(widget) -> (widget, html function) of rich-text labels
_limit = {"prune_at": 500}


def notifier() -> _Notifier:
    if _state["notifier"] is None:
        _state["notifier"] = _Notifier()
    return _state["notifier"]


def started() -> bool:
    """Whether the program has put a look on screen (main.py does at start; tests and helper windows may not)."""
    return bool(_state.get("shown"))


def mode() -> str:
    return _state["mode"]


def scheme() -> str:
    return _state["scheme"]


def look() -> str | None:
    """The workplace look on screen (None = the normal one)."""
    return _state["look"]


def set_look(role: str | None) -> bool:
    """The look of this PC's workplace role (workplace.current_role()); a role without a look of its own: the normal
    one. Takes effect at the next apply(); returns whether this PC has a look of its own."""
    new = role if role in WORKPLACE_LOOKS else None
    if new != _state["look"]:
        _state["look"] = new
        _state.pop("shown", None)            # repaint at the next apply()
    return new is not None


def merged(which: str, look_name: str | None = None) -> dict[str, str]:
    """TOKENS of the scheme with a workplace look on top (look_name None = the one set for this PC)."""
    name = _state["look"] if look_name is None else look_name
    over = WORKPLACE_LOOKS.get(name or "", {}).get(which)
    return {**TOKENS[which], **over} if over else TOKENS[which]


def tokens(which: str | None = None) -> dict[str, str]:
    return merged(which or _state["scheme"])


def hex(token: str) -> str:  # noqa: A001 – the name reads well at the call sites: theme.hex("alarm")
    return tokens()[token]


def color(token: str) -> QColor:
    return QColor(hex(token))


def system_scheme() -> str:
    """What Windows shows now; Light when Qt cannot tell (older Qt, offscreen)."""
    app = QApplication.instance()
    try:
        cs = app.styleHints().colorScheme() if app is not None else None
    except AttributeError:               # Qt < 6.5
        return LIGHT
    return DARK if cs == Qt.ColorScheme.Dark else LIGHT


def resolve(m: str) -> str:
    return system_scheme() if m == SYSTEM else (DARK if m == DARK else LIGHT)


# ------------------------------------------------------------------------------------------------ palette, stylesheet
def palette(which: str) -> QPalette:
    t = merged(which)
    p = QPalette()
    c = lambda k: QColor(t[k])  # noqa: E731
    for group in (QPalette.Active, QPalette.Inactive):
        p.setColor(group, QPalette.Window, c("window"))
        p.setColor(group, QPalette.WindowText, c("text"))
        p.setColor(group, QPalette.Base, c("base"))
        p.setColor(group, QPalette.AlternateBase, c("alt_base"))
        p.setColor(group, QPalette.Text, c("text"))
        p.setColor(group, QPalette.Button, c("button"))
        p.setColor(group, QPalette.ButtonText, c("text"))
        p.setColor(group, QPalette.BrightText, c("alarm"))
        p.setColor(group, QPalette.ToolTipBase, c("tooltip_bg"))
        p.setColor(group, QPalette.ToolTipText, c("tooltip_text"))
        p.setColor(group, QPalette.PlaceholderText, c("muted"))
        p.setColor(group, QPalette.Highlight, c("highlight"))
        p.setColor(group, QPalette.HighlightedText, c("highlight_text"))
        p.setColor(group, QPalette.Link, c("link"))
        p.setColor(group, QPalette.LinkVisited, c("link_visited"))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText, QPalette.HighlightedText):
        p.setColor(QPalette.Disabled, role, c("disabled"))
    for role, key in ((QPalette.Window, "window"), (QPalette.Base, "window"), (QPalette.Button, "button"),
                      (QPalette.AlternateBase, "alt_base"), (QPalette.ToolTipBase, "tooltip_bg"),
                      (QPalette.ToolTipText, "tooltip_text"), (QPalette.PlaceholderText, "disabled"),
                      (QPalette.Highlight, "border_strong"), (QPalette.Link, "disabled")):
        p.setColor(QPalette.Disabled, role, c(key))
    # Fusion draws frames, bevels and scroll bars from these
    light, dark = QColor(t["button"]).lighter(150), QColor(t["button"]).darker(160)
    for group in (QPalette.Active, QPalette.Inactive, QPalette.Disabled):
        p.setColor(group, QPalette.Light, light)
        p.setColor(group, QPalette.Midlight, QColor(t["button"]).lighter(115))
        p.setColor(group, QPalette.Mid, QColor(t["border_strong"]))
        p.setColor(group, QPalette.Dark, dark)
        p.setColor(group, QPalette.Shadow, QColor(t["button"]).darker(250))
    return p


def stylesheet(which: str) -> str:
    """The whole program's style sheet (before v0.55 in main.py, lab_window.py, lab_orders.py and dictation.py)."""
    t = merged(which)
    qss = """
QWidget { font-size: 10pt; }
QToolTip { color: {tooltip_text}; background: {tooltip_bg}; border: 1px solid {border_strong}; padding: 3px; }
QGroupBox { font-weight: bold; color: {accent}; border: 1px solid {border}; border-radius: 6px;
            margin-top: 14px; padding-top: 8px; background: {group_bg}; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
QFrame#item { border-left: 3px solid transparent; border-radius: 3px; }
QFrame#item[missing="true"] { border-left: 3px solid {missing_border}; background: {missing_bg}; }
QLabel#itemTitle { font-weight: 600; color: {text_soft}; }
QLabel#subHeader { font-weight: 600; color: {accent}; border-bottom: 1px solid {border}; }
QLabel#itemTitle[excluded="true"] { color: {excluded}; text-decoration: line-through; }
QCheckBox#inReport { color: {muted}; font-size: 9pt; }
QLabel#hint { color: {muted}; font-size: 9pt; font-style: italic; }
QLabel#suggestion { color: {suggestion}; }
QToolButton#noteButton { color: {note_link}; font-size: 9pt; }
QToolButton#noteButton:hover { text-decoration: underline; }
QWidget#notePanel QTextBrowser { background: {note_bg}; border: 1px solid {border}; border-radius: 4px; padding: 6px; }
QLabel#suggestion[conflict="true"] { color: {warn}; }
QLabel#checkWarning { color: {warn}; }
QLabel#stagingNote { color: {ok}; font-size: 9pt; }
QLabel#whoNote { color: {info}; font-size: 9pt; }
QLabel#banner { background: {banner_bg}; color: {banner_text}; padding: 6px; border-radius: 4px; }
QLabel#banner[warn="true"] { background: {banner_warn_bg}; color: {banner_warn_text}; }
QListWidget::item { padding: 4px; }
QLabel#codeBox { padding: 12px; border: 1px solid {border_strong}; background: {base}; }

/* laboratory board (lab_window) */
QFrame#labCard { border: 1px solid {card_border}; border-radius: 6px; background: {card_bg}; }
QFrame#labCard[state="ordered"] { background: {card_ordered_bg}; border-color: {card_ordered_border}; }
/* „U radu” (Bojan 2 Dec: "From yellow to green colour blending of already existing colors", the gradient): from the
   yellow of „Naručene” on the left to the green of „Završeni” on the right */
QFrame#labCard[state="working"] { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {card_ordered_bg},
                                                              stop:1 {card_done_bg});
                                  border-color: {card_working_border}; }
QFrame#labCard[state="sent"] { background: {card_sent_bg}; border-color: {card_sent_border}; }
QFrame#labCard[state="done"] { background: {card_done_bg}; border-color: {card_done_border}; }
QFrame#labCard[state="impossible"] { background: {card_impossible_bg}; border-color: {card_impossible_border}; }
QFrame#labCard[hitno="true"] { background: {card_hitno_bg}; border: 2px solid {card_hitno_border}; }
QFrame#labCard[found="true"] { border: 3px solid {map_select}; }   /* P9: the card of a scanned label */
QLabel#labColumn { font-size: 12pt; font-weight: 600; color: {accent}; padding: 4px 2px; }
QLabel#labEmpty { color: {muted}; font-style: italic; padding: 14px 6px; }
QLabel#labNumber { font-size: 15pt; font-weight: 600; color: {text}; }
QLabel#labTag { color: {card_tag}; font-size: 9pt; }
QLabel#labPatient { color: {text_soft}; }
QLabel#labEta { font-weight: 600; }
QLabel#labEta[missing="true"] { font-weight: normal; color: {expired}; }
QLabel#labStainer { color: {text_soft}; }
QLabel#labStock { color: {expired}; padding: 2px 6px; }
QLabel#labExpired { color: {expired}; }
QLabel#labPaper { font-weight: bold; }

/* „Hitno” (schema 21, ui/hitno.py): the red mark of an urgent order on every card and row (an open urgent card is
   red as a whole, see labCard[hitno] above; „Nije moguće” cards are grey, so red means only Hitno) */
QLabel#hitnoBadge { color: {alarm}; font-weight: bold; border: 1px solid {alarm}; border-radius: 3px;
                    padding: 0px 5px; }
QCheckBox#hitnoBox { color: {alarm}; font-weight: bold; }
QLabel#holdBadge { color: {warn}; font-weight: bold; border: 1px solid {warn}; border-radius: 3px; padding: 0px 5px; }

/* laboratory strip under the toolbar (lab_orders) */
QLabel#labStale { color: {warn}; font-weight: 600; }
QFrame#labStrip { background: {strip_bg}; border: 1px solid {strip_border}; border-radius: 6px; }
QFrame#labTrack { background: {track_bg}; border: 1px solid {border}; border-radius: 4px; }
QToolButton#labToggle { font-weight: 600; color: {accent}; border: none; padding: 1px 2px; }
QPushButton#labSend { font-weight: 600; padding: 3px 14px; }
QPushButton#labSmall { padding: 1px 8px; }
QLabel#labNumberTag { font-weight: 600; color: {accent}; }

/* dictation button (dictation) */
QToolButton#micButton { padding: 4px 10px; border: 1px solid {mic_border}; border-radius: 4px;
                        background: {mic_bg}; color: {text}; font-weight: bold; }
QToolButton#micButton:disabled { border-color: {mic_off_border}; background: {mic_off_bg}; color: {mic_off_text}; }
QToolButton#micButton[recording="true"] { border-color: {mic_rec_border}; background: {mic_rec_bg};
                                          color: {mic_rec_text}; }

/* imaging centre (imaging_window): the BI-RADS category of a finding and of the report */
QLabel#biradsBadge { border-radius: 4px; padding: 2px 8px; font-weight: 600; color: {mk_text}; background: {mk_none}; }
QLabel#biradsBadge[cat="benign"] { background: {mk_benign}; }
QLabel#biradsBadge[cat="probably"] { background: {mk_probably}; }
QLabel#biradsBadge[cat="suspicious"] { background: {mk_suspicious}; }
QLabel#biradsBadge[cat="malignant"] { background: {mk_malignant}; }
QLabel#biradsBadge[cat="known"] { background: {mk_known}; }
QLabel#bethesdaBadge { border-radius: 4px; padding: 2px 8px; font-weight: 600; color: {bt_text}; background: {bt_none}; }
QLabel#bethesdaBadge[cat="unsure"] { background: {bt_unsure}; }
QLabel#bethesdaBadge[cat="benign"] { background: {bt_benign}; }
QLabel#bethesdaBadge[cat="suspicious"] { background: {bt_suspicious}; }
QLabel#bethesdaBadge[cat="malignant"] { background: {bt_malignant}; }

/* meanings for single labels: set_tone(widget, "ok" | "warn" | …) */
"""
    for k, v in t.items():
        qss = qss.replace("{" + k + "}", v)
    tones = "".join(f'*[tone="{k}"] {{ color: {t[k]}; }}\n' for k in TONES)
    extra = ""
    if "band_bg" in t:                   # a workplace look: its band, primary buttons, focus rings, tab underline
        extra = LOOK_QSS
        for k, v in t.items():
            extra = extra.replace("{" + k + "}", v)
    return qss + tones + extra


TONES = ("ok", "warn", "alarm", "staining", "expired", "inactive", "muted", "info", "suggestion", "required")


# ------------------------------------------------------------------------------------------------ helpers for windows
def _repolish(w) -> None:
    st = w.style()
    st.unpolish(w)
    st.polish(w)
    w.update()


def set_tone(widget, tone: str | None) -> None:
    """A label (or any widget) in the colour of a meaning; None/"" = the normal text colour. Follows a switch."""
    if tone and tone not in TONES:
        raise KeyError(tone)
    if (widget.property("tone") or "") == (tone or ""):
        return
    widget.setProperty("tone", tone or "")
    _repolish(widget)


def set_item_tone(item, tone: str | None) -> None:
    """A QListWidgetItem / QTableWidgetItem / QTreeWidgetItem / QStandardItem in the colour of a meaning
    (any token); it is repainted on a switch. None = the item's tone is dropped (its colour stays until set)."""
    from PySide6.QtGui import QBrush, QStandardItem
    from PySide6.QtWidgets import QTreeWidgetItem
    value = tone or None
    if isinstance(item, QStandardItem):
        item.setData(value, TONE_ROLE)
    elif isinstance(item, QTreeWidgetItem):
        item.setData(0, TONE_ROLE, value)
    else:
        item.setData(TONE_ROLE, value)
    if not tone:
        return
    if isinstance(item, QTreeWidgetItem):
        for c in range(max(1, item.columnCount())):
            item.setForeground(c, QBrush(color(tone)))
    else:
        item.setForeground(QBrush(color(tone)))


def bind_html(widget, html) -> None:
    """A rich-text label whose text has colours: html(t) gets the tokens of the scheme shown and returns the text;
    the text is made again on a switch."""
    widget.setText(html(tokens()))
    _bound[id(widget)] = (widget, html)
    if len(_bound) > _limit["prune_at"]:     # labels of closed forms: dropped now and then, not on every call
        _prune()
        _limit["prune_at"] = max(500, 2 * len(_bound))


def _alive(w) -> bool:
    try:
        import shiboken6
        return shiboken6.isValid(w)
    except ImportError:                  # pragma: no cover
        return True


def _prune() -> None:
    for k in [k for k, (w, _f) in _bound.items() if not _alive(w)]:
        del _bound[k]


def _retone_items(app) -> None:
    from PySide6.QtGui import QBrush, QStandardItemModel
    from PySide6.QtWidgets import QAbstractItemView, QComboBox, QListWidget, QTableWidget, QTreeWidget, \
        QTreeWidgetItemIterator
    seen = set()

    def brush(tone):
        return QBrush(color(tone))

    def standard(model):
        if id(model) in seen:
            return
        seen.add(id(model))
        stack = [model.invisibleRootItem()]
        while stack:
            parent = stack.pop()
            for r in range(parent.rowCount()):
                for c in range(parent.columnCount()):
                    it = parent.child(r, c)
                    if it is None:
                        continue
                    tone = it.data(TONE_ROLE)
                    if tone:
                        it.setForeground(brush(tone))
                    if it.hasChildren():
                        stack.append(it)

    for w in app.allWidgets():
        if isinstance(w, QListWidget):
            for i in range(w.count()):
                it = w.item(i)
                if it.data(TONE_ROLE):
                    it.setForeground(brush(it.data(TONE_ROLE)))
        elif isinstance(w, QTableWidget):
            for r in range(w.rowCount()):
                for c in range(w.columnCount()):
                    it = w.item(r, c)
                    if it is not None and it.data(TONE_ROLE):
                        it.setForeground(brush(it.data(TONE_ROLE)))
        elif isinstance(w, QTreeWidget):
            itr = QTreeWidgetItemIterator(w)
            while itr.value():
                it = itr.value()
                tone = it.data(0, TONE_ROLE)
                if tone:
                    for c in range(max(1, it.columnCount())):
                        it.setForeground(c, brush(tone))
                itr += 1
        elif isinstance(w, (QAbstractItemView, QComboBox)):
            m = w.model()
            if isinstance(m, QStandardItemModel):
                standard(m)


class _Style:
    """Built on first use (it needs a QApplication): Fusion, with visible edges of fields, boxes and frames in the
    dark look. Fusion draws those edges from the window colour made darker, which on a dark window is nearly black
    on black; here they are drawn from the token "edge" instead. The light look is plain Fusion."""
    cls = None

    @classmethod
    def make(cls):
        if cls.cls is None:
            from PySide6.QtWidgets import QProxyStyle, QStyle, QStyleFactory

            prims = {QStyle.PE_IndicatorCheckBox, QStyle.PE_IndicatorRadioButton, QStyle.PE_FrameLineEdit,
                     QStyle.PE_PanelLineEdit, QStyle.PE_Frame, QStyle.PE_FrameGroupBox, QStyle.PE_FrameTabWidget,
                     QStyle.PE_PanelButtonCommand, QStyle.PE_PanelButtonTool, QStyle.PE_IndicatorItemViewItemCheck,
                     QStyle.PE_FrameMenu, QStyle.PE_FrameWindow}
            complexes = {QStyle.CC_ComboBox, QStyle.CC_SpinBox, QStyle.CC_ScrollBar, QStyle.CC_Slider,
                         QStyle.CC_ToolButton}

            class ThemeStyle(QProxyStyle):
                def _edged(self, opt):
                    if _state["scheme"] != DARK or opt is None:
                        return opt
                    try:
                        o = type(opt)(opt)
                    except TypeError:        # pragma: no cover – an option type without a copy constructor
                        return opt
                    pal = QPalette(opt.palette)
                    pal.setColor(QPalette.Window, _edge_color())
                    o.palette = pal
                    return o

                def drawPrimitive(self, el, opt, p, w=None):
                    super().drawPrimitive(el, self._edged(opt) if el in prims else opt, p, w)

                def drawComplexControl(self, cc, opt, p, w=None):
                    super().drawComplexControl(cc, self._edged(opt) if cc in complexes else opt, p, w)

            cls.cls = ThemeStyle
            cls.base = lambda: QStyleFactory.create("Fusion")
        return cls.cls(cls.base())


def _edge_color() -> QColor:
    """The edge colour of the dark look, made once per look (TH2: the style asks for it at every drawing step)."""
    key = _state["look"]
    cached = _state.get("edge_color")
    if cached is None or cached[0] != key:
        cached = (key, QColor(merged(DARK)["edge"]))
        _state["edge_color"] = cached
    return cached[1]


def _note_base_style(app) -> None:
    """Remember, at the first look put on this application, whether it runs on Fusion. TH3: once a style sheet is set,
    app.style() is Qt's style-sheet wrapper and no longer says its name, so it is asked before the first sheet."""
    if _state.get("base_of") == id(app):
        return
    st = app.style()
    _state["base_of"] = id(app)
    _state["fusion"] = type(st).__name__ == "ThemeStyle" or (st.name() or "").lower() == "fusion"
    _state["styled"] = type(st).__name__ == "ThemeStyle"


def _ensure_style(app) -> None:
    """The dark look's style with visible edges (_Style), installed once on a Fusion application – also when the
    program started light and the user switches to dark later (TH3)."""
    _note_base_style(app)
    if _state.get("styled") or not _state.get("fusion"):     # the program always runs on Fusion (main.py)
        return
    app.setStyle(_Style.make())
    _state["styled"] = True


def apply(m: str | None = None, app=None) -> str:
    """Show the look m (light / dark / system; None = the current one again). Returns the scheme shown."""
    app = app or QApplication.instance()
    if m is not None:
        _state["mode"] = m if m in MODES else DEFAULT_MODE
    which = resolve(_state["mode"])
    _state["scheme"] = which
    if app is None:
        return which
    _watch_system(app)
    _note_base_style(app)
    if _state.get("shown") == (id(app), which, _state["look"]):   # already on screen: nothing to repaint
        return which
    _state["shown"] = (id(app), which, _state["look"])
    if which == DARK:
        _ensure_style(app)                           # the light look is plain Fusion
    app.setPalette(palette(which))
    app.setStyleSheet(stylesheet(which))
    _prune()
    for w, f in list(_bound.values()):
        w.setText(f(tokens()))
    _retone_items(app)
    notifier().changed.emit(which)
    return which


def _watch_system(app) -> None:
    if _state["watching"]:
        return
    _state["watching"] = True
    try:
        app.styleHints().colorSchemeChanged.connect(lambda *_: _state["mode"] == SYSTEM and apply())
    except AttributeError:               # Qt < 6.5: „Kao sistem” is read at start and at every choice
        pass


# ------------------------------------------------------------------------------------------------ the choice
def _settings(settings=None) -> QSettings:
    return settings if settings is not None else QSettings("IOV", "Sinoptik")


def _key(user) -> str:
    name = getattr(user, "username", None) or str(user)
    return f"{SETTINGS_PREFIX}/{name}"


def saved_mode(user=None, settings=None) -> str:
    """The user's choice on this computer; without a user (the sign-in window): the look of the last user here."""
    s = _settings(settings)
    v = s.value(_key(user) if user is not None else LAST_KEY, "") or ""
    return v if v in MODES else DEFAULT_MODE             # a user who never chose: Svetla


def save_mode(user, m: str, settings=None) -> None:
    s = _settings(settings)
    if user is not None:
        s.setValue(_key(user), m)
    s.setValue(LAST_KEY, m)
    s.sync()


def apply_for(user, settings=None) -> str:
    """After a sign-in: that user's look (it is also remembered for the next sign-in window)."""
    m = saved_mode(user, settings)
    s = _settings(settings)
    if user is not None and s.value(_key(user), "") in MODES and s.value(LAST_KEY, "") != m:
        s.setValue(LAST_KEY, m)                      # the next sign-in window: the look of this user
    return apply(m)


def add_menu(menu, user_fn, settings=None):
    """The submenu „Izgled” with Svetla / Tamna / Kao sistem in a user's menu. user_fn() gives the signed-in user."""
    from PySide6.QtGui import QAction, QActionGroup
    sub = menu.addMenu("Izgled")
    group = QActionGroup(sub)
    group.setExclusive(True)
    actions = {}
    for m in MODES:
        a = QAction(MODE_LABELS[m], sub, checkable=True)
        a.setData(m)
        group.addAction(a)
        sub.addAction(a)
        actions[m] = a

    def choose(a):
        m = a.data()
        save_mode(user_fn(), m, settings)
        apply(m)

    def sync():
        actions.get(_state["mode"], actions[DEFAULT_MODE]).setChecked(True)

    group.triggered.connect(choose)
    sub.aboutToShow.connect(sync)
    sync()
    sub.setProperty("modes", list(MODES))
    sub.actions_by_mode = actions        # for the tests
    return sub


# ------------------------------------------------------------------------------------------------ contrast (WCAG 2.x)
def luminance(hex_color: str) -> float:
    c = QColor(hex_color)
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c.red()) + 0.7152 * ch(c.green()) + 0.0722 * ch(c.blue())


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)
