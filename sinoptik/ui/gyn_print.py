"""The printed O-RADS ultrasound report of the Ginekologija window with the uterus diagram (v0.151.0).

report_html(report, names) is the page of orads.report_html with, when the report has markers, the diagram with its
numbered markers and a short legend („1 – Desni jajnik”) under the text. A report without markers prints exactly as
before. The diagram is painted by uterus_map.render(…, printing=True): light-scheme colours on white, whatever the
look of the screen, like every printed page of the program. It goes into the page as a PNG data URI, so the same
html serves the printer and the PDF (lab_orders._document / html_to_pdf) without any extra resource.

The Ginekologija window uses it by giving its _html() this page; printing and „Sačuvaj kao PDF” of the O-RADS window
already go through _html(). Markers of a signed report never change (gyn_map_store), so its printed diagram neither.
"""
from __future__ import annotations

import base64
from html import escape

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import QImage, QPainter

from .. import gyn_map_store as M
from .. import orads as O

IMAGE_W, IMAGE_H = 880, 760       # pixels of the painted diagram (440 x 380, the proportions of the drawing)
PRINT_W = 360                     # its width on the page (the document's pixels)
HEADING = "Šema – mesto promena"


def diagram_image(markers: list[dict], w: int = IMAGE_W, h: int = IMAGE_H) -> QImage:
    """The diagram with these markers, painted for paper on white."""
    from . import uterus_map
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(Qt.white)  # paper
    p = QPainter(img)
    try:
        p.setRenderHint(QPainter.Antialiasing, True)
        uterus_map.render(p, QRectF(0, 0, w, h), markers, printing=True)
    finally:
        p.end()
    return img


def _png_uri(img: QImage) -> str:
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return "data:image/png;base64," + base64.b64encode(bytes(data)).decode("ascii")


def diagram_html(markers: list[dict]) -> str:
    """The block under the report text: heading, picture and legend ('' without markers)."""
    linked = [m for m in markers or [] if isinstance(m.get("lesion_no"), int)]
    if not linked:
        return ""
    uri = _png_uri(diagram_image(linked))
    legend = "".join(f"<p>{escape(line)}</p>" for line in M.legend_lines(linked))
    return (f"<p>&nbsp;</p><p><b>{escape(HEADING)}</b></p>"
            f"<p><img src=\"{uri}\" width=\"{PRINT_W}\"></p>{legend}")


def report_html(report: dict, names: dict | None = None) -> str:
    """The O-RADS page (orads.report_html) with the diagram and the legend when the report has markers."""
    html = O.report_html(report, names)
    block = diagram_html(M.markers_of(report))
    if not block:
        return html
    tail = "</body></html>"
    return html[:-len(tail)] + block + tail if html.endswith(tail) else html + block
