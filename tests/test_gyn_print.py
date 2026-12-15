"""The printed O-RADS ultrasound report of the Ginekologija window (v0.151.0): the uterus diagram with numbered markers
and a legend under the text, painted for paper; a report without markers prints exactly as before. Uses the stand-in
of ui/uterus_map.py from test_gyn_map_store when the diagram module is not there yet."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import gyn_map_store as M  # noqa: E402
from sinoptik import orads as O  # noqa: E402

from tests.test_gyn_map_store import mk, qapp, report, um  # noqa: E402,F401  (fixtures)


def _ink(img) -> int:
    """How many pixels of the picture are not white (sampled)."""
    n = 0
    for y in range(0, img.height(), 6):
        for x in range(0, img.width(), 6):
            c = img.pixelColor(x, y)
            n += (c.red(), c.green(), c.blue()) != (255, 255, 255)
    return n


def test_report_without_markers_prints_as_before(um):
    from sinoptik.ui import gyn_print as G
    r = report("R")
    assert G.report_html(r, {}) == O.report_html(r, {})
    # a marker not linked to a lesion is on screen only, so the page is the same too
    assert G.diagram_html([mk("ovary_r", n=None)]) == ""


def test_report_with_markers_has_the_diagram_and_the_legend(um, monkeypatch):
    from sinoptik.ui import gyn_print as G
    from sinoptik.ui import uterus_map
    calls = []
    real = uterus_map.render

    def spy(painter, rect, markers, printing=False):
        calls.append(printing)
        return real(painter, rect, markers, printing=printing)
    monkeypatch.setattr(uterus_map, "render", spy)
    r = M.apply_markers(report("R", "L"), [mk("ovary_r", 0.2, 0.5, 1), mk("ovary_l", 0.8, 0.5, 2, "b")])
    html = G.report_html(r, {})
    base = O.report_html(r, {})
    assert html.startswith(base[:-len("</body></html>")]) and html.endswith("</body></html>")
    assert "data:image/png;base64," in html and G.HEADING in html
    assert f"1 – {um.site_label('ovary_r')}" in html and f"2 – {um.site_label('ovary_l')}" in html
    assert calls == [True]                                   # painted for paper, whatever the look of the screen
    import re
    words = re.sub(r"data:image/png;base64,[A-Za-z0-9+/=]+", "", html)     # the picture's bytes are no text
    assert "%" not in words.split(G.HEADING)[1] and "MKB" not in words


def test_the_picture_reaches_the_page_and_the_pdf(um):
    from PySide6.QtCore import QSizeF
    from PySide6.QtGui import QImage, QPainter

    from sinoptik.ui import gyn_print as G
    from sinoptik.ui.lab_orders import _document, html_to_pdf
    img = G.diagram_image([dict(mk("ovary_r", 0.2, 0.5, 1))])
    assert (img.width(), img.height()) == (G.IMAGE_W, G.IMAGE_H) and _ink(img) > 0
    r = M.apply_markers(report("R"), [mk("ovary_r", 0.2, 0.5, 1)])

    def page(html):
        doc = _document(html)
        doc.setPageSize(QSizeF(800, 2400))
        out = QImage(800, 2400, QImage.Format_RGB32)
        out.fill(0xFFFFFF)
        p = QPainter(out)
        doc.drawContents(p)
        p.end()
        return out
    with_map, without = page(G.report_html(r, {})), page(O.report_html(r, {}))
    assert _ink(with_map) > _ink(without) + 50                 # the diagram is drawn on the page
    pdf = html_to_pdf(G.report_html(r, {}))
    plain = html_to_pdf(O.report_html(r, {}))
    assert pdf.startswith(b"%PDF") and pdf.count(b"/Subtype /Image") > plain.count(b"/Subtype /Image")


def test_a_signed_report_prints_its_markers(um, tmp_path):
    from sinoptik.db import CaseDB
    from sinoptik.ui import gyn_print as G
    db = CaseDB(tmp_path / "p.db", {})
    try:
        gin = db.users.create("gin", "Gina Ginić", "gynecologist", "lozinka12345", title="dr", must_change=False)
        s = O.OradsStore(db.conn)
        r = s.save(report("R"), gin)
        r = M.save_markers(db.conn, r["id"], [mk("ovary_r", 0.2, 0.5, 1)], gin)
        signed = s.finalize(r, gin)
        html = G.report_html(s.get(signed["id"]), {"gin": "dr Gina Ginić"})
        assert "Elektronski potpisao" in html and f"1 – {um.site_label('ovary_r')}" in html and "data:image/png" in html
    finally:
        db.conn.close()


@pytest.mark.parametrize("n", [0, 3])
def test_legend_has_one_line_per_marker(um, n):
    from sinoptik.ui import gyn_print as G
    sites = ("ovary_r", "ovary_l", "cul_de_sac")[:n]
    block = G.diagram_html([mk(s, 0.5, 0.5, i, f"m{i}") for i, s in enumerate(sites, 1)])
    assert block.count("<p>") - 3 == n if n else block == ""
