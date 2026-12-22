"""The workplace window „Ginekologija” (v0.151.0; Bojan, 15 Dec 2026: „Generate me gynaecology environment with orads
and uterus diagram”).

The gynaecologist (level „Ginekolog”, specialists only) signs in to this window; it is the whole program of that level
(main.py, workplace.opens_gynecology). The Administrator opens it from the reporting window („Ginekologija…”).
Radiologists keep the O-RADS window of the imaging centre unchanged (OradsWindow with its side-level diagram OradsMap).

The window IS the O-RADS ultrasound window (GynWindow is a subclass of OradsWindow, so the list of examinations, the
form and its rules, signing, printing, the orders to pathology and the „Patologija” tab are the same code, not a copy).
What differs is the diagram: in the tab „Šema” beside the form the uterus, tubes and ovaries at site level
(UterusMap, sinoptik/ui/uterus_map.py) take the place of OradsMap. A click places a marker; the marker is linked to the
selected lesion of the form (a new lesion when none is selected) and proposes that lesion's side
(gyn_map_store.link_marker). The markers live in the report's own lesions (gyn_map_store.apply_markers in collect(),
lesion["site"] and lesion["map"]), so the normal save and signing store them with the report and its version check;
gyn_map_store.markers_of reads them back. Print and PDF add the diagram (sinoptik/ui/gyn_print.py).

The parts of the other two thirds are imported lazily: without uterus_map.py the slot shows a note, without
gyn_map_store.py the markers stay on screen only (the link falls back to the selected lesion and
UterusMap.site_side), without gyn_print.py the report prints as in the O-RADS window.
"""
from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..auth import User, ui_visible
from .orads_window import OradsWindow

TITLE = "Ginekologija"
SUBTITLE = "Ginekologija – O-RADS ultrazvuk"
MAP_OPTION = "gyn_uterus_map"         # auth.UI_OPTIONS: the diagram of this window
UTERUS_SLOT = "uterusSlot"            # objectName of the slot that holds UterusMap
NO_MAP = "Šema materice, jajovoda i jajnika nije dostupna u ovoj verziji programa."
NO_ACCESS = "Šemu materice, jajovoda i jajnika koriste ginekolog i administrator."
MAP_HINT = ("Šema je pogled spreda: desna strana pacijentkinje je levo. Klik na mesto (telo, dno ili grlić materice, "
            "jajovod, jajnik, adneks, Daglasov prostor) postavlja oznaku izabrane promene i predlaže njenu stranu; bez "
            "izabrane promene dodaje se nova. Klik na oznaku bira promenu u obrascu.")
SIDES = ("R", "L", "mid")


def uterus_map_class():
    """UterusMap of sinoptik/ui/uterus_map.py, or None while that part is not in the program."""
    try:
        from .uterus_map import UterusMap
    except ImportError:
        return None
    return UterusMap


def map_function(widget, name: str):
    """A helper of the diagram: a method of the widget, else the function of its module (uterus_map.site_side,
    uterus_map.from_orads_position); None when there is none."""
    if widget is None:
        return None
    f = getattr(widget, name, None)
    if f is None:
        import sys
        f = getattr(sys.modules.get(type(widget).__module__), name, None)
    return f


def map_store():
    """sinoptik/gyn_map_store.py (save_markers, load_markers, link_marker), or None while it is not in the program."""
    try:
        from .. import gyn_map_store
    except ImportError:
        return None
    return gyn_map_store


class GynWindow(OradsWindow):
    """The Ginekologija window: OradsWindow with UterusMap in the place of OradsMap."""
    RESCUE_KIND = "gyn"                         # U2: its own kind of kept draft (its program opens no O-RADS window)

    def __init__(self, db, user: User | None, standalone: bool = True, parent=None, backups=None):
        self.uterus_map = None                  # UterusMap, or None (no file, or the level has no access)
        self.uterus_slot: QWidget | None = None
        self._markers: list[dict] = []          # the markers of the open report as last set on the diagram
        self._loading_markers = False           # while a report loads, the old markers are not written into it
        super().__init__(db, user, standalone=standalone, parent=parent, backups=backups)
        self.setWindowTitle(f"BRPIS – {TITLE}")
        for lab in self.toolbar.findChildren(QLabel):
            if lab.objectName() == "itemTitle":
                lab.setText(f" {SUBTITLE} ")
                break

    # ---------------------------------------------------------------- the diagram slot
    def _build_map_panel(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        self.place_btn = QPushButton("Postavi klikom")
        self.place_btn.setCheckable(True)
        self.place_btn.setChecked(True)
        self.place_btn.setToolTip("Klik na šemu postavlja oznaku izabrane promene; klik na oznaku bira promenu")
        self.place_btn.toggled.connect(lambda _on: self._placing())
        top.addWidget(self.place_btn)
        self.map_new_btn = QPushButton("Nova promena")
        self.map_new_btn.setToolTip("Dodaje novu promenu; sledeći klik na šemu postavlja njenu oznaku")
        self.map_new_btn.clicked.connect(self._map_new)
        top.addWidget(self.map_new_btn)
        self.map_pick_label = QLabel()
        self.map_pick_label.setObjectName("hint")
        top.addWidget(self.map_pick_label, 1)
        v.addLayout(top)
        self.uterus_slot = QWidget()
        self.uterus_slot.setObjectName(UTERUS_SLOT)
        sv = QVBoxLayout(self.uterus_slot)
        sv.setContentsMargins(0, 0, 0, 0)
        cls = uterus_map_class() if ui_visible(self.user, MAP_OPTION) else None
        if cls is not None:
            self.uterus_map = cls()
            self.uterus_map.markerPlaced.connect(self._marker_placed)
            self.uterus_map.markerSelected.connect(self._marker_selected)
            for name, slot in (("markerMoved", self._marker_moved), ("markerRemoved", self._marker_removed)):
                sig = getattr(self.uterus_map, name, None)
                if sig is not None:
                    sig.connect(slot)
            sv.addWidget(self.uterus_map, 1)
        else:
            note = QLabel(NO_MAP if ui_visible(self.user, MAP_OPTION) else NO_ACCESS)
            note.setObjectName("hint")
            note.setWordWrap(True)
            sv.addWidget(note)
            sv.addStretch(1)
        v.addWidget(self.uterus_slot, 1)
        self.map = self.uterus_map              # OradsWindow's name for the diagram
        self.map_legend = []
        hint = QLabel(MAP_HINT)
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        return w

    def _placing(self):
        if self.uterus_map is not None:
            self.uterus_map.set_read_only(not (self.place_btn.isChecked() and self._editable()))

    # ---------------------------------------------------------------- markers
    def _set_markers(self, markers: list[dict]):
        self._markers = [dict(m) for m in markers]
        if self.uterus_map is not None:
            self.uterus_map.set_markers([dict(m) for m in self._markers])

    def markers(self) -> list[dict]:
        """The markers of the open report as the diagram has them now."""
        if self.uterus_map is not None:
            return [dict(m) for m in self.uterus_map.markers()]
        return [dict(m) for m in self._markers]

    def _side_of(self, site) -> str | None:
        f = map_function(self.uterus_map, "site_side")
        side = f(site) if f is not None else None
        return side if side in SIDES else None

    def _link(self, marker: dict) -> tuple[dict, str | None]:
        """The marker linked to a lesion of the form (third C's rule), and the side to propose for that lesion."""
        store = map_store()
        link = getattr(store, "link_marker", None) if store is not None else None
        if link is not None:
            return link(self.collect(), dict(marker), self.selected)
        m = dict(marker)
        if self.selected is not None:                 # the selected lesion takes the place
            m["lesion_no"] = self.selected
        return m, self._side_of(m.get("site"))

    def _marker_placed(self, marker: dict):
        """A click on the diagram placed a marker: it belongs to the selected lesion (a new lesion when none is
        selected), whose side the site proposes."""
        if not self._editable():
            self._set_markers(self._markers)          # a signed report: the diagram does not change
            return
        linked, side = self._link(marker)
        card = self.form.card(linked.get("lesion_no"))
        if card is None:
            card = self.form.add_lesion()
            linked["lesion_no"] = card.lesion["n"]
        if side in SIDES and (card.lesion.get("values") or {}).get("side") != side:
            card.rows["side"].set_value(side)
            card.collect()
        mid = linked.get("id")
        n = linked["lesion_no"]                       # one place per lesion: a new click moves the lesion's marker
        others = [m for m in self.markers() if (mid is None or m.get("id") != mid) and m.get("lesion_no") != n]
        self._set_markers(others + [linked])
        self.select_lesion(n, show_map=False)
        self._changed()

    def _marker_moved(self, marker: dict):
        """A marker dragged to another place: its site, and the side its lesion is proposed, follow."""
        if not self._editable():
            self._set_markers(self._markers)
            return
        moved = dict(marker)
        card = self.form.card(moved.get("lesion_no"))
        side = self._side_of(moved.get("site"))
        if card is not None and side in SIDES and (card.lesion.get("values") or {}).get("side") != side:
            card.rows["side"].set_value(side)
            card.collect()
        self._set_markers([moved if m.get("id") == moved.get("id") else m for m in self.markers()])
        self._changed()

    def _marker_removed(self, _marker_id):
        """Delete on the diagram removes the place only; the lesion stays in the form."""
        if not self._editable():
            self._set_markers(self._markers)
            return
        self._markers = self.markers()
        self._changed()

    def select_lesion(self, n: int | None, show_map: bool = True):
        super().select_lesion(n, show_map=show_map)
        pick = getattr(self.uterus_map, "set_selected", None)
        if pick is not None:
            m = next((m for m in self.markers() if n is not None and m.get("lesion_no") == n), None)
            pick(m.get("id") if m else None)

    def _marker_selected(self, marker_id):
        m = next((m for m in self.markers() if m.get("id") == marker_id), None)
        if m is not None and m.get("lesion_no") is not None:
            self.select_lesion(m["lesion_no"], show_map=False)

    def _refresh_map(self, r: dict):
        """The markers take the colour group of their lesion's category and the „P” tag of a signed pathology
        result; a marker whose lesion was removed is no longer linked."""
        from .. import orads as O
        lesions = {x.get("n"): x for x in r.get("lesions") or []}
        res = getattr(self, "_results", {}) or {}
        now = self.markers()
        new = []
        for m in now:
            m = dict(m)
            lesion = lesions.get(m.get("lesion_no"))
            if lesion is None:
                m["lesion_no"] = None
                m.pop("group", None)
                m.pop("signed", None)
            else:
                m["group"] = O.group(O.final_category(lesion, r))
                if res.get(lesion.get("n")):
                    m["signed"] = True
                else:
                    m.pop("signed", None)
            new.append(m)
        if new != now:
            self._set_markers(new)
        on_map = {m.get("lesion_no") for m in new}
        without = [str(n) for n in lesions if n not in on_map]
        text = f"Izabrana: promena {self.selected}" if self.selected else "Nijedna promena nije izabrana – klik dodaje novu"
        if not self._editable():
            text = "Nalaz se ne menja – klik na oznaku bira promenu"
        if without and self.uterus_map is not None:
            text += f" · bez oznake na šemi: {', '.join(without)}"
        store = map_store()
        warn = getattr(store, "side_warnings", None) if store is not None else None
        lines = list(warn(r) or []) if warn is not None and r.get("status") != "final" else []
        self.map_pick_label.setText("\n".join([text] + lines))

    def _stored_markers(self, report: dict) -> list[dict]:
        """The markers kept in the report itself (gyn_map_store.markers_of); for a lesion placed only on the old
        diagram (lesion["pos"], before v0.151.0) the place carried over by UterusMap.from_orads_position."""
        store = map_store()
        markers = list(store.markers_of(report) or []) if store is not None else []
        conv = map_function(self.uterus_map, "from_orads_position")
        if conv is None:
            return markers
        placed = {m.get("lesion_no") for m in markers}
        for x in report.get("lesions") or []:
            if x.get("n") in placed:
                continue
            pos = x.get("pos")
            try:
                px, py = float(pos[0]), float(pos[1])
            except (TypeError, ValueError, IndexError):
                continue
            m = conv(px, py)
            if isinstance(m, (tuple, list)) and len(m) == 3:          # (site, fx, fy)
                m = {"site": m[0], "x": m[1], "y": m[2]}
            if m:
                m = dict(m)
                m.setdefault("id", f"orads-{x.get('n')}")
                m["lesion_no"] = x.get("n")
                markers.append(m)
        return markers

    # ---------------------------------------------------------------- the report and its markers together
    def collect(self) -> dict:
        """The report as on screen, its markers included (gyn_map_store.apply_markers: lesion["site"] and
        lesion["map"] in the report's own data), so save and finalize store them with the report."""
        r = super().collect()
        store = map_store()
        if store is not None and self.uterus_map is not None and r.get("status") != "final" \
                and not self._loading_markers:            # a report being loaded keeps its own markers
            done = store.apply_markers(r, self.markers())          # a copy: its marker keys go back into r
            for lesion, new in zip(r.get("lesions") or [], (done or {}).get("lesions") or []):
                if lesion is new:
                    continue
                for k in ("site", "map", "pos"):
                    if k in new:
                        lesion[k] = new[k]
                    else:
                        lesion.pop(k, None)
        return r

    def load(self, report: dict):
        self._loading_markers = True
        try:
            super().load(report)
        finally:
            self._loading_markers = False
        self._set_markers(self._stored_markers(self.report))
        self._placing()
        self._refresh_map(self.report)

    # ---------------------------------------------------------------- print: the report with the diagram
    def _html(self) -> str:
        """Print and PDF (OradsWindow.print_report / save_pdf go through this) with the diagram and its legend
        (sinoptik/ui/gyn_print.py); without that file, the O-RADS report as before."""
        try:
            from . import gyn_print
        except ImportError:
            return super()._html()
        return gyn_print.report_html(self.collect(), self._names())
