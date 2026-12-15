"""Markers of the uterus diagram of the Ginekologija window (v0.151.0, Bojan 15 Dec 2026: „Generate me gynaecology
environment with orads and uterus diagram”). No Qt here.

Where a marker lives (coordinator, 15 Dec 2026): on its O-RADS lesion, in the same record the O-RADS window already
keeps, the lesion dict inside orads_reports.data. No new table and no schema change:
  lesion["site"] = one of SITES (uterus_fundus … cul_de_sac)
  lesion["map"]  = {"id": "…", "x": 0..1, "y": 0..1}   the place on the uterus diagram (fractions of the drawing)
  lesion["pos"]  = [x, y] in the drawing units of the O-RADS window's diagram (ui/orads_map.py), DERIVED from site,
                   x and y with uterus_map.to_orads_position, so that radiologists opening the same report in the
                   imaging window see the marker where it was put. "site" and "map" are the truth.
A lesion that only has "pos" (placed in the imaging window) shows on the uterus diagram through
uterus_map.from_orads_position. So a marker always belongs to one lesion (lesion_no = the lesion's number n); a marker
not linked to a lesion is on screen only and is not saved.

A marker as the window and the print see it: {id, site, x, y, lesion_no, group, signed}; group = the category group
of the lesion (the colour of the badges), signed = the lesion's order to pathology has a signed case.

The side of a lesion and its marker: link_marker() proposes the side from the site (right/left/middle, via
uterus_map.site_side); side_warnings() lists a lesion whose recorded side differs from its marker as a warning text
only. Neither ever blocks a save or a signature, and neither changes the O-RADS category or its rules.

Markers of a signed report never change: OradsStore refuses to save a signed report, and so does everything here.
The diagram module (sinoptik/ui/uterus_map.py, Qt) is imported only when it is needed.
"""
from __future__ import annotations

import copy
import math
import uuid

from . import orads as O

SITES = ("uterus_fundus", "uterus_corpus", "cervix", "tube_r", "tube_l", "ovary_r", "ovary_l", "adnexa_r", "adnexa_l",
         "cul_de_sac")
SIDES = ("R", "L", "mid")
SIGNED_TEXT = "Potpisan nalaz se ne menja – oznake na šemi ostaju kakve su bile."


class GynMapError(O.OradsError):
    pass


def _um():
    """The uterus diagram module (third B, Qt), imported only when it is needed."""
    from .ui import uterus_map
    return uterus_map


def site_side(site: str | None) -> str | None:
    """R, L or mid for a site of the diagram (uterus_map.site_side); None for an unknown site."""
    if site not in SITES:
        return None
    side = _um().site_side(site)
    return side if side in SIDES else None


def site_label(site: str | None) -> str:
    return _um().site_label(site) if site in SITES else ""


def _frac(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(f):
        return None
    return round(min(1.0, max(0.0, f)), 4)


def _clean(marker: dict) -> dict | None:
    """A marker with a known site and a place on the drawing (x, y in 0..1), or None."""
    if not isinstance(marker, dict) or marker.get("site") not in SITES:
        return None
    x, y = _frac(marker.get("x")), _frac(marker.get("y"))
    if x is None or y is None:
        return None
    mid = str(marker.get("id") or "") or uuid.uuid4().hex[:10]
    n = marker.get("lesion_no")
    return {"id": mid, "site": marker["site"], "x": x, "y": y, "lesion_no": n if isinstance(n, int) else None}


def _lesions(report: dict | None) -> list[dict]:
    return [x for x in (report or {}).get("lesions") or [] if isinstance(x, dict)]


def _from_pos(lesion: dict) -> dict | None:
    """A lesion placed only in the O-RADS window's diagram, shown on the uterus diagram."""
    pos = lesion.get("pos")
    try:
        x, y = float(pos[0]), float(pos[1])
    except (TypeError, ValueError, IndexError):
        return None
    try:
        site, fx, fy = _um().from_orads_position(x, y)
    except (TypeError, ValueError):
        return None
    return _clean({"id": f"pos-{lesion.get('n')}", "site": site, "x": fx, "y": fy, "lesion_no": lesion.get("n")})


def markers_of(report: dict | None, results: dict | None = None) -> list[dict]:
    """The markers of a report, in the order of its lesions. results: {lesion n: [result lines]} of the report's
    orders to pathology (orads_orders.results_of_report); a lesion with a line is marked signed."""
    out = []
    for lesion in _lesions(report):
        m = lesion.get("map") if isinstance(lesion.get("map"), dict) else None
        marker = _clean(dict(m, site=lesion.get("site"), lesion_no=lesion.get("n"))) if m else None
        if marker is None:
            marker = _from_pos(lesion)
        if marker is None:
            continue
        marker["group"] = O.group(O.final_category(lesion, report))
        marker["signed"] = bool((results or {}).get(lesion.get("n")))
        out.append(marker)
    return out


def apply_markers(report: dict, markers: list[dict]) -> dict:
    """The report with these markers written into its lesions (a copy; the report given is not changed). The list
    is the whole truth: a lesion without a marker in it loses its marker. A marker without a lesion (lesion_no None
    or a number the report has not got) is not saved. Two markers for one lesion: the last one counts."""
    if (report or {}).get("status") == "final":
        raise GynMapError(SIGNED_TEXT)
    out = copy.deepcopy(report)
    by_n = {}
    for m in markers or []:
        c = _clean(m)
        if c is not None and c["lesion_no"] is not None:
            by_n[c["lesion_no"]] = c
    um = _um() if by_n else None
    for lesion in _lesions(out):
        c = by_n.get(lesion.get("n"))
        if c is None:
            for k in ("site", "map", "pos"):
                lesion.pop(k, None)
            continue
        lesion["site"] = c["site"]
        lesion["map"] = {"id": c["id"], "x": c["x"], "y": c["y"]}
        try:
            x, y = um.to_orads_position(c["site"], c["x"], c["y"])
            lesion["pos"] = [round(float(x)), round(float(y))]      # drawing units, whole numbers (as orads_window)
        except (TypeError, ValueError):
            lesion.pop("pos", None)
    return out


def link_marker(report: dict, marker: dict, selected_lesion_no: int | None) -> tuple[dict, str | None]:
    """A marker just placed or moved: linked to the lesion selected in the form (or to the lesion it already had).
    Returns (marker with lesion_no filled, the side to set on that lesion: R / L / mid), or (marker, None) while it
    has no lesion of this report."""
    out = dict(marker or {})
    numbers = {x.get("n") for x in _lesions(report)}
    n = selected_lesion_no if selected_lesion_no in numbers else out.get("lesion_no")
    out["lesion_no"] = n if isinstance(n, int) and n in numbers else None
    if out["lesion_no"] is None:
        return out, None
    return out, site_side(out.get("site"))


def side_warnings(report: dict | None) -> list[str]:
    """Lesions whose side in the form (Desno / Levo) differs from the side of their marker. A warning text only:
    it never blocks and changes nothing. A lesion recorded as „Središnje / nejasno” gives no warning."""
    out = []
    for m in markers_of(report):
        lesion = next((x for x in _lesions(report) if x.get("n") == m["lesion_no"]), None)
        side = ((lesion or {}).get("values") or {}).get("side")
        where = site_side(m["site"])
        if side in ("R", "L") and where and where != side:
            out.append(f"Promena {m['lesion_no']}: u obrascu je strana „{O.SIDE_WORD[side]}”, a oznaka na šemi je "
                       f"na mestu „{site_label(m['site'])}” – proverite stranu.")
    return out


def legend_lines(markers: list[dict]) -> list[str]:
    """„1 – Desni jajnik”, by the lesion number; markers without a lesion are left out."""
    rows = sorted((m for m in markers or [] if isinstance(m.get("lesion_no"), int) and m.get("site") in SITES),
                  key=lambda m: m["lesion_no"])
    return [f"{m['lesion_no']} – {site_label(m['site'])}" for m in rows]


# ------------------------------------------------------------------------------------------------ the database
def _results(conn, report_id: int) -> dict:
    from . import orads_orders as RO
    from . import storage
    try:
        return RO.results_of_report(conn, report_id)
    except storage.Errors:
        return {}


def load_markers(conn, report_id: int) -> list[dict]:
    """The markers of a stored report ([] when it does not exist)."""
    r = O.OradsStore(conn).get(report_id)
    return markers_of(r, _results(conn, r["id"])) if r else []


def save_markers(conn, report_id: int, markers: list[dict], user=None) -> dict:
    """Writes the markers into the stored report (a normal save: version + 1, logged „saved”) and returns the stored
    report. A window that holds the report open must load() what this returns, or its next save is refused as a
    conflict; inside the window, apply_markers() before its own save is the better way. Refused for a signed
    report."""
    store = O.OradsStore(conn)
    r = store.get(report_id)
    if r is None:
        raise GynMapError("Nalaz više ne postoji.")
    return store.save(apply_markers(r, markers), user)
