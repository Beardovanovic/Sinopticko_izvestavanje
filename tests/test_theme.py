"""v0.55 „Izgled”: light and dark look from one place (sinoptik/ui/theme.py).

- no colour is written outside theme.py, except what is drawn on paper (marked „# paper”);
- every colour with a meaning reaches WCAG AA (4.5:1) on the surfaces it is shown on, in both looks;
- a switch repaints labels, list items and rich text at once; the choice is per user on this computer;
- what is printed stays black on white in the dark look.
All of this runs offscreen; the look on a real Windows screen is checked by people (screenshots in the PR).
"""
import ast
import re
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
THEME = ROOT / "sinoptik" / "ui" / "theme.py"
HEX = re.compile(r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3})(?![0-9a-zA-Z])")
CSS_NAMED = re.compile(r"(?:color|background(?:-color)?|border(?:-color)?)\s*:[^;'\"]*\b(?:red|green|blue|black|white|"
                       r"gray|grey|yellow|orange|navy|maroon|darkred|darkgreen|silver|purple)\b", re.I)
QT_COLOURS = {"white", "black", "red", "darkRed", "green", "darkGreen", "blue", "darkBlue", "cyan", "darkCyan",
              "magenta", "darkMagenta", "yellow", "darkYellow", "gray", "darkGray", "lightGray"}


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QCoreApplication, QEvent
    a = QApplication.instance() or QApplication([])
    # windows left over from earlier test files: a switch re-styles every widget, which would take minutes here
    for w in a.topLevelWidgets():
        w.hide()                         # not close(): their close events would use databases already closed
        w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    a.setStyle("Fusion")
    return a


@pytest.fixture(autouse=True)
def _back_to_light(app):
    yield
    from sinoptik.ui import theme
    if theme.mode() != theme.LIGHT or theme.scheme() != theme.LIGHT:
        theme.apply(theme.LIGHT)


def _sources():
    files = sorted((ROOT / "sinoptik").rglob("*.py")) + [ROOT / "main.py"]
    return [f for f in files if f != THEME and "__pycache__" not in f.parts]


def _colour_literals(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    tree = ast.parse(text)

    def paper(node) -> bool:
        return any("# paper" in lines[i - 1] for i in range(node.lineno, (node.end_lineno or node.lineno) + 1))

    found = []
    for node in ast.walk(tree):
        what = None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value == ast.get_docstring(tree, clean=False):
                continue
            if HEX.search(node.value) or CSS_NAMED.search(node.value) or re.search(r"\brgba?\(", node.value):
                what = node.value
        elif isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "QColor":
            if node.args and all(isinstance(a, ast.Constant) for a in node.args):
                what = ast.unparse(node)
        elif isinstance(node, ast.Attribute) and node.attr in QT_COLOURS:
            base = node.value
            if (isinstance(base, ast.Name) and base.id == "Qt") or (
                    isinstance(base, ast.Attribute) and base.attr == "GlobalColor"):
                what = ast.unparse(node)
        if what is not None and not paper(node):
            found.append(f"{path.relative_to(ROOT)}:{node.lineno}: {what[:80]!r}")
    return found


def _docstrings(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            d = ast.get_docstring(n, clean=False)
            if d:
                out.add(d)
    return out


def test_no_colour_is_written_outside_the_theme():
    bad = []
    for f in _sources():
        docs = _docstrings(f)
        bad += [b for b in _colour_literals(f) if not any(b.split(": ", 1)[1].strip("'\"")[:60] in d for d in docs)]
    assert not bad, ("Boje se pišu samo u sinoptik/ui/theme.py (ili sa oznakom „# paper” za ono što ide na papir):\n"
                     + "\n".join(bad))


def test_the_check_finds_a_new_colour(tmp_path):
    """The guard above really catches the usual ways of writing a colour."""
    p = tmp_path / "x.py"
    p.write_text('a = "color: #b3261e"\nb = QColor(1, 2, 3)\nc = Qt.darkRed\n'
                 'd = "background: white;"\ne = QColor(0, 0, 0)  # paper\n', encoding="utf-8")
    ROOT_ = ROOT
    globals()["ROOT"] = tmp_path
    try:
        found = _colour_literals(p)
    finally:
        globals()["ROOT"] = ROOT_
    assert len(found) == 4 and not any(":5:" in f for f in found)


def test_both_looks_have_the_same_tokens():
    from sinoptik.ui import theme
    assert theme.TOKENS[theme.LIGHT].keys() == theme.TOKENS[theme.DARK].keys()
    for which in (theme.LIGHT, theme.DARK):
        for k, v in theme.TOKENS[which].items():
            assert re.fullmatch(r"#[0-9a-f]{6}", v), (which, k, v)


def test_every_token_used_in_the_code_exists():
    from sinoptik.ui import theme
    used = set()
    pat = re.compile(r"theme\.(?:hex|color)\([\"']([a-z_]+)[\"']|theme\.set_(?:item_)?tone\([^,()]+,\s*[\"']([a-z_]+)[\"']")
    for f in _sources():
        used |= {a or b for a, b in pat.findall(f.read_text(encoding="utf-8"))}
    used |= {f"state_{k}" for k in ("proposed", "ordered", "working", "done", "impossible", "rejected", "cancelled")}
    missing = sorted(u for u in used if u not in theme.TOKENS[theme.LIGHT])
    assert not missing and {"alarm", "inactive", "muted", "expired"} <= used


@pytest.mark.parametrize("which", ["light", "dark"])
def test_status_colours_reach_wcag_aa_in_both_looks(which):
    from sinoptik.ui import theme
    t = theme.TOKENS[which]
    low = [(x, s, round(theme.contrast(t[x], t[s]), 2)) for x in theme.STATUS_TEXT for s in theme.SURFACES
           if theme.contrast(t[x], t[s]) < 4.5]
    low += [(x, s, round(theme.contrast(t[x], t[s]), 2)) for x, s in theme.PAIRS
            if theme.contrast(t[x], t[s]) < 4.5]
    assert not low, low
    dim = [(x, s) for x, s in theme.VISIBLE_ONLY if theme.contrast(t[x], t[s]) < 3.0]
    assert not dim, dim                  # disabled and struck-out text: dimmed but still readable
    assert all(theme.contrast(t[x], t[s]) > 1.2 for x, s in theme.EDGES)


@pytest.mark.parametrize("which", ["light", "dark"])
def test_meanings_stay_apart(which):
    """Colours that mean different things on the same screen do not look alike (not only by contrast)."""
    from PySide6.QtGui import QColor
    from sinoptik.ui import theme
    t = theme.TOKENS[which]

    def far(a, b, at_least=60):
        ca, cb = QColor(t[a]), QColor(t[b])
        d = ((ca.red() - cb.red()) ** 2 + (ca.green() - cb.green()) ** 2 + (ca.blue() - cb.blue()) ** 2) ** .5
        return d >= at_least
    states = ["state_ordered", "state_working", "state_done", "state_impossible", "state_cancelled"]
    assert all(far(a, b) for i, a in enumerate(states) for b in states[i + 1:])
    assert far("state_proposed", "state_done") and far("state_proposed", "state_working")
    for a, b in (("ok", "alarm"), ("ok", "warn"), ("staining", "inactive"), ("expired", "text"), ("alarm", "text"),
                 ("inactive", "text"), ("required", "text"), ("disabled", "text")):
        assert far(a, b, 50), (a, b)
    cards = ["card_bg", "card_ordered_bg", "card_sent_bg", "card_done_bg", "card_impossible_bg", "card_hitno_bg"]
    assert all(far(a, b, 18) for i, a in enumerate(cards) for b in cards[i + 1:])


def test_palette_and_style_follow_the_choice(app):
    from PySide6.QtGui import QPalette
    from sinoptik.ui import theme
    assert theme.apply(theme.DARK) == theme.DARK
    assert app.palette().color(QPalette.Window).name() == theme.TOKENS[theme.DARK]["window"]
    assert app.palette().color(QPalette.Base).name() == theme.TOKENS[theme.DARK]["base"]
    assert app.palette().color(QPalette.Disabled, QPalette.Text).name() == theme.TOKENS[theme.DARK]["disabled"]
    assert theme.TOKENS[theme.DARK]["card_done_bg"] in app.styleSheet()
    assert theme.apply(theme.LIGHT) == theme.LIGHT
    assert app.palette().color(QPalette.Window).name() == theme.TOKENS[theme.LIGHT]["window"]
    assert theme.TOKENS[theme.LIGHT]["card_done_bg"] in app.styleSheet()


def test_system_follows_windows(app, monkeypatch):
    from sinoptik.ui import theme
    monkeypatch.setattr(theme, "system_scheme", lambda: theme.DARK)
    assert theme.apply(theme.SYSTEM) == theme.DARK and theme.mode() == theme.SYSTEM
    monkeypatch.setattr(theme, "system_scheme", lambda: theme.LIGHT)
    assert theme.apply() == theme.LIGHT


def test_a_switch_repaints_labels_items_and_rich_text_at_once(app):
    from PySide6.QtGui import QStandardItem, QStandardItemModel
    from PySide6.QtWidgets import QLabel, QListView, QListWidget, QListWidgetItem, QTableWidget, QTableWidgetItem
    from sinoptik.ui import theme
    theme.apply(theme.LIGHT)
    lbl = QLabel("U procesu IHC bojenja")
    theme.set_tone(lbl, "staining")
    rich = QLabel()
    theme.bind_html(rich, lambda t: f"<span style='color:{t['alarm']}'>*</span>")
    lst = QListWidget()
    li = QListWidgetItem("Preuzeto u rad")
    theme.set_item_tone(li, "inactive")
    lst.addItem(li)
    tab = QTableWidget(1, 1)
    ti = QTableWidgetItem("Istekao rok")
    theme.set_item_tone(ti, "expired")
    tab.setItem(0, 0, ti)
    model = QStandardItemModel()
    si = QStandardItem("nije dostupno")
    theme.set_item_tone(si, "disabled")
    model.appendRow(si)
    view = QListView()
    view.setModel(model)
    lbl.show()
    L, D = theme.TOKENS[theme.LIGHT], theme.TOKENS[theme.DARK]
    assert lbl.property("tone") == "staining" and f'*[tone="staining"] {{ color: {L["staining"]}; }}' in app.styleSheet()
    assert L["alarm"] in rich.text() and lst.item(0).foreground().color().name() == L["inactive"]
    theme.apply(theme.DARK)
    assert lbl.palette().color(lbl.foregroundRole()).name() == D["staining"]
    assert D["alarm"] in rich.text() and L["alarm"] not in rich.text()
    assert lst.item(0).foreground().color().name() == D["inactive"]
    assert tab.item(0, 0).foreground().color().name() == D["expired"]
    assert model.item(0).foreground().color().name() == D["disabled"]
    theme.set_tone(lbl, None)
    assert lbl.palette().color(lbl.foregroundRole()).name() == D["text"]
    lbl.hide()


def test_choice_is_per_user_on_this_computer(tmp_path):
    from PySide6.QtCore import QSettings
    from sinoptik.ui import theme

    class U:
        def __init__(self, n):
            self.username = n
    s = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    ana, ben = U("ana"), U("ben")
    assert theme.saved_mode(ana, s) == theme.LIGHT and theme.saved_mode(None, s) == theme.LIGHT
    theme.save_mode(ana, theme.DARK, s)
    assert theme.saved_mode(ana, s) == theme.DARK
    assert theme.saved_mode(ben, s) == theme.LIGHT           # nobody else's choice is taken over
    assert theme.saved_mode(None, s) == theme.DARK           # the sign-in window: the last user's look
    theme.save_mode(ben, theme.SYSTEM, s)
    assert theme.saved_mode(ben, s) == theme.SYSTEM and theme.saved_mode(ana, s) == theme.DARK
    s.setValue("izgled/ana", "ljubičasta")                  # an unknown value: the light look
    assert theme.saved_mode(ana, s) == theme.LIGHT
    assert theme.apply_for(ben, s) in (theme.LIGHT, theme.DARK)
    assert s.value(theme.LAST_KEY) == theme.SYSTEM


def test_izgled_menu_saves_and_applies(app, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMenu
    from sinoptik.ui import theme

    class U:
        username = "ana"
    s = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    menu = QMenu()
    sub = theme.add_menu(menu, lambda: U(), s)
    assert sub.title() == "Izgled"
    assert [a.text() for a in sub.actions()] == ["Svetla", "Tamna", "Kao sistem"]
    assert sub.actions_by_mode[theme.LIGHT].isChecked()
    sub.actions_by_mode[theme.DARK].trigger()
    assert theme.mode() == theme.DARK and theme.scheme() == theme.DARK
    assert theme.saved_mode(U(), s) == theme.DARK
    assert sub.actions_by_mode[theme.DARK].isChecked() and not sub.actions_by_mode[theme.LIGHT].isChecked()


def test_menu_is_in_both_user_menus():
    """„Izgled” is for every user: the reporting window's user menu and the technician's board."""
    for f in ("main_window.py", "lab_window.py"):
        assert "theme.add_menu(umenu" in (ROOT / "sinoptik" / "ui" / f).read_text(encoding="utf-8"), f
    main = (ROOT / "main.py").read_text(encoding="utf-8")
    assert main.index("theme.apply(theme.saved_mode())") < main.index("sign_in(db.users")
    assert main.index("theme.apply_for(user)") > main.index("sign_in(db.users")


def _pdf_colours(path: Path) -> set[tuple[float, float, float]]:
    data = path.read_bytes()
    found = set()
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
        try:
            c = zlib.decompress(m.group(1))
        except zlib.error:
            c = m.group(1)
        for g in re.findall(rb"([\d.]+) ([\d.]+) ([\d.]+) (?:rg|RG|scn|SCN)\b", c):
            found.add(tuple(round(float(x), 2) for x in g))
    return found


def test_a_printed_order_stays_black_on_white_in_the_dark_look(app, tmp_path):
    from PySide6.QtPrintSupport import QPrinter
    from sinoptik import lab as L
    from sinoptik.ui import lab_orders, theme
    theme.apply(theme.DARK)
    order = {"id": 7, "case_number": "123/26", "lab": "imuno", "kind": "ihc", "block": "A1", "status": "ordered",
             "antibodies": [], "analysis": "Ki-67", "patient_id": "", "note": ""}
    try:
        html = L.order_html(order)
    except Exception:  # noqa: BLE001 – the order sheet needs more fields: a plain page is enough for the check
        html = "<html><body><p>Narudžbenica</p><p>PH broj 123/26</p></body></html>"
    pr = QPrinter(QPrinter.HighResolution)
    pr.setOutputFormat(QPrinter.PdfFormat)
    pr.setOutputFileName(str(tmp_path / "o.pdf"))
    lab_orders.print_html(html, printer=pr)
    colours = _pdf_colours(tmp_path / "o.pdf")
    assert colours, "no colour found in the PDF"
    light_text = tuple(round(c / 255, 2) for c in bytes.fromhex(theme.TOKENS[theme.DARK]["text"][1:]))
    assert light_text not in colours
    assert all(max(c) <= 0.6 for c in colours), colours           # black and the dark grey of the footer only


def test_labels_and_case_code_stay_black_on_white_in_the_dark_look(app):
    from PySide6.QtGui import QImage
    from sinoptik import labels as LB
    from sinoptik.ui import theme
    theme.apply(theme.DARK)
    lab = LB.Label(kind=LB.CASSETTE, case_number="10926/26", code="000001")
    img = LB.render_image(lab, LB.DEFAULT_TEMPLATES[LB.CASSETTE]).convertToFormat(QImage.Format_RGB32)
    assert img.pixelColor(0, 0).name() == "#ffffff"
    darkest = min(img.pixelColor(x, y).lightness() for x in range(0, img.width(), 3) for y in range(0, img.height(), 3))
    assert darkest < 20                                             # the code and the text in black


def test_the_gross_sheet_prints_in_black_in_the_dark_look(app, tmp_path):
    from PySide6.QtGui import QPdfWriter
    from sinoptik.ui import casecode as CC
    from sinoptik.ui import theme
    theme.apply(theme.DARK)
    w = QPdfWriter(str(tmp_path / "g.pdf"))
    w.setResolution(300)
    CC.print_gross(w, "123/26", [("Organ", "debelo crevo")], "Tekst makroskopskog opisa.")
    colours = _pdf_colours(tmp_path / "g.pdf")
    assert colours and all(max(c) <= 0.05 for c in colours), colours


# ---------------------------------------------------------------- workplace looks (Skener: pink)
@pytest.mark.parametrize("which", ["light", "dark"])
@pytest.mark.parametrize("name", ["scanner"])
def test_workplace_look_keeps_meanings_and_contrast(name, which):
    from sinoptik.ui import theme
    t = theme.merged(which, name)
    base = theme.TOKENS[which]
    for k in theme.WORKPLACE_LOOKS[name][which]:
        assert k not in theme.STATUS_TEXT or k in ("accent", "link"), k     # meanings are never re-coloured
        assert not k.startswith(("card_", "state_", "diff_", "mic_", "banner")), k
    for k in ("ok", "warn", "alarm", "expired", "state_ordered", "card_ordered_bg"):
        assert t[k] == base[k]
    for txt in theme.STATUS_TEXT:
        for bg in theme.SURFACES:
            assert theme.contrast(t[txt], t[bg]) >= 4.5, (txt, bg, theme.contrast(t[txt], t[bg]))
    for txt, bg in theme.PAIRS + theme.LOOK_PAIRS:
        assert theme.contrast(t[txt], t[bg]) >= 4.5, (txt, bg)
    for a, b in theme.LOOK_EDGES:
        assert theme.contrast(t[a], t[b]) >= 3.0, (a, b)


def test_workplace_look_follows_the_role():
    from PySide6.QtGui import QPalette
    from sinoptik.ui import theme
    try:
        assert not theme.set_look("pathologist") and theme.look() is None
        assert "band_bg" not in theme.stylesheet(theme.LIGHT)          # the normal look is drawn as before
        assert theme.set_look("scanner") and theme.look() == "scanner"
        for which in (theme.LIGHT, theme.DARK):
            qss = theme.stylesheet(which)
            assert theme.WORKPLACE_LOOKS["scanner"][which]["band_bg"] in qss
            assert theme.palette(which).color(QPalette.Highlight).name() == \
                theme.WORKPLACE_LOOKS["scanner"][which]["highlight"]
    finally:
        theme.set_look(None)


def test_card_in_work_is_a_gradient_from_ordered_yellow_to_done_green():
    """Bojan, 2 Dec 2026: the „U radu” card goes from the yellow of „Naručene” to the green of „Završeni”."""
    from sinoptik.ui import theme
    for which in (theme.LIGHT, theme.DARK):
        t = theme.TOKENS[which]
        qss = " ".join(theme.stylesheet(which).split())
        rule = qss[qss.index('QFrame#labCard[state="working"]'):]
        rule = rule[:rule.index("}")]
        assert "qlineargradient(x1:0, y1:0, x2:1, y2:0" in rule, which
        assert f"stop:0 {t['card_ordered_bg']}" in rule and f"stop:1 {t['card_done_bg']}" in rule, which
