"""Labels for cassettes (kasetice) and slides (pločice) – v0.37.

The printed text keeps the layout the slide scanner already reads (slides.parse_label_text): the case number
"10926/26" on the first line and the cassette code below it ("000001" = kalup 1, "EXT1" = ex tempore 1). Each
label also carries a DataMatrix code (datamatrix.py) with the same numbers, for barcode readers that come later.

What goes into the code, and why:  "10926/26-000001" (cassette)  /  "10926/26-000001-2" (second slide of that
cassette). Only digits, letters E X T and separators: a reader in keyboard mode types with the US layout, so on a
Serbian keyboard '/' or '-' may come out as another sign. parse_payload() therefore accepts any non-digit
separator, and the letters used do not move between the US and Serbian layouts (unlike Y and Z).

No patient name, patient ID or admission number is printed (see search-and-privacy in the project notes).

Printers are not known yet, so output goes through small drivers chosen per label kind and per computer:
    windows   – any printer with a Windows driver (QPrinter, one label = one page of the label's size); the default
    zpl_raw   – ZPL sent RAW through the Windows spooler (Zebra and compatible label printers)
    zpl_net   – ZPL sent over the network to port 9100
    zpl_file  – ZPL written to a file
    folder    – one text file per job in a folder watched by the printer's own program (cassette printers
                usually work that way; the exact columns are set once the model is known)

Labels are never saved as PDF (Bojan, 5 Dec 2026): the „PDF datoteka (proba)” driver and „Sačuvaj kao PDF…” were
removed; a computer whose saved setting was the PDF driver gets the Windows printer driver (load_output).
"""
from __future__ import annotations

import csv
import io
import re
import socket
import sys
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

from . import datamatrix

CASSETTE = "kasetica"
SLIDE = "plocica"
KIND_TITLES = {CASSETTE: "Kasetice", SLIDE: "Pločice"}
CODE_DIGITS = 6                               # '000001' as on the labels read by the scanner
DEFAULT_STAINS = ("HE", "PAS", "PAS-D", "Giemsa", "Gomori", "Masson", "Alcian", "Kongo", "Perls", "Van Gieson",
                  "Retikulin", "Elastika", "Ziehl-Neelsen", "Grocott")


# ---------------------------------------------------------------- codes and payload

_EXT_RE = re.compile(r"^0*EXT(\d+)$", re.I)


def cassette_code(n: int | str) -> str:
    """1 -> '000001'; 'EXT2' / 'e2' / '0EXT2' -> 'EXT2' (ex tempore, frozen section; printed and indexed without
    0s in front, as slides.clean_code stores it – v0.38.1)."""
    if isinstance(n, int):
        if n < 0:
            raise ValueError("Broj kalupa ne može biti negativan")
        return str(n).zfill(CODE_DIGITS)
    t = str(n).strip().upper().replace(" ", "")
    if t.isdigit():
        return cassette_code(int(t))
    m = _EXT_RE.match(t) or re.fullmatch(r"E(?:XT)?(\d+)", t)
    if m:
        return f"EXT{int(m.group(1))}"
    raise ValueError(f"Nepoznata oznaka kalupa: {n!r}")


def describe(code: str) -> str:
    """'000002' -> 'Kalup 2', 'EXT1' (also old '0EXT1') -> 'EXT1' (as slides.describe_code)."""
    m = _EXT_RE.match(code or "")
    if m:
        return f"EXT{int(m.group(1))}"
    return f"Kalup {int(code)}" if (code or "").isdigit() else (code or "")


def parse_cassettes(text: str) -> list[str]:
    """'1-5, 8, EXT1-2' -> ['000001' … '000005', '000008', 'EXT1', 'EXT2'] (order kept, no repeats)."""
    out: list[str] = []
    for part in re.split(r"[,;\s]+", (text or "").strip()):
        if not part:
            continue
        p = part.upper()
        ext = p.startswith(("EXT", "0EXT", "E"))
        p = re.sub(r"^0*EXT|^E", "", p)
        m = re.fullmatch(r"(\d+)(?:-(?:0*EXT|E)?(\d+))?", p)
        if not m:
            raise ValueError(f"Ne razumem „{part}”; primer: 1-5, 8, EXT1")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if b < a:
            a, b = b, a
        if b - a > 500:
            raise ValueError(f"Previše kalupa u „{part}”")
        for i in range(a, b + 1):
            code = cassette_code(f"EXT{i}" if ext else i)
            if code not in out:
                out.append(code)
    return out


def normalise_case(text: str) -> str | None:
    """'01234/26', '1234/2026', '1234-26' -> '1234/26'; anything else -> None."""
    from .photos import parse_case_number
    k = parse_case_number(text)
    return f"{k.number}/{k.yy}" if k else None


_PAYLOAD_RE = re.compile(r"^\s*0*(\d{1,6})\D{1,3}(\d{2})\D{1,3}(0*EXT\d+|\d{1,6})(?:\D{1,3}(\d{1,3}))?\s*$", re.I)


def parse_payload(text: str) -> tuple[str, str, int] | None:
    """What a barcode reader typed -> ('10926/26', '000001', slide number or 0); None if it is not our label."""
    m = _PAYLOAD_RE.match(text or "")
    if not m:
        return None
    try:
        code = cassette_code(m.group(3))
    except ValueError:
        return None
    return f"{int(m.group(1))}/{m.group(2)}", code, int(m.group(4) or 0)


@dataclass
class Label:
    kind: str                  # CASSETTE | SLIDE
    case_number: str           # '10926/26'
    code: str                  # '000001' | 'EXT1'
    slide: int = 0             # 1, 2 … for slides of one cassette; 0 = cassette label
    stain: str = ""            # slides: 'HE', 'Ki-67' …
    note: str = ""             # slides: level, depth or any short remark ('N2', 'rez 2')

    def payload(self) -> str:
        p = f"{self.case_number}-{self.code}"
        return f"{p}-{self.slide}" if self.kind == SLIDE and self.slide else p

    def detail(self) -> str:
        return " ".join(t for t in (self.stain, self.note) if t)

    def title(self) -> str:
        t = f"{self.case_number}  {describe(self.code)}"
        if self.kind == SLIDE:
            t += f"  pl. {self.slide}" if self.slide else ""
            t += f"  {self.detail()}" if self.detail() else ""
        return t


@dataclass
class SlideSpec:
    """What to cut from one cassette: `count` slides stained with `stain`."""
    code: str
    stain: str = "HE"
    count: int = 1
    note: str = ""


def cassette_labels(case_number: str, codes: list[str]) -> list[Label]:
    case = normalise_case(case_number)
    if not case:
        raise ValueError("Upišite broj slučaja u obliku 1234/26")
    return [Label(CASSETTE, case, cassette_code(c)) for c in codes]


def slide_labels(case_number: str, specs: list[SlideSpec], first: dict[str, int] | None = None) -> list[Label]:
    """Slides numbered per cassette in the order given: 1, 2, 3 … (`first` = next free number per cassette)."""
    case = normalise_case(case_number)
    if not case:
        raise ValueError("Upišite broj slučaja u obliku 1234/26")
    nxt = dict(first or {})
    out = []
    for s in specs:
        code = cassette_code(s.code)
        for _ in range(max(0, int(s.count))):
            n = nxt.get(code, 1)
            nxt[code] = n + 1
            out.append(Label(SLIDE, case, code, n, s.stain.strip(), s.note.strip()))
    return out


# ---------------------------------------------------------------- slide numbers across print sessions (LB1)
# v0.154.0 (review finding LB1): slide numbers of a block used to start at 1 in every print session, so an HE slide
# printed on day 1 and a PAS slide of the same block printed later both carried '…-000001-1'; the archive, loans,
# sample tracking and RFZO identify a slide by exactly these numbers. Now a new slide of a block continues from the
# highest number ever printed for that block (table label_prints, RFZO 4b, written after every print), and a
# reprint is a separate, explicit action that repeats numbers already printed and is recorded as a reprint.

REPRINT_SCHEMA = """
CREATE TABLE IF NOT EXISTS label_reprints (           -- LB1: every reprint of a label (label_prints keeps the first)
    number  TEXT NOT NULL,
    kind    TEXT NOT NULL,
    code    TEXT NOT NULL,
    slide   INTEGER NOT NULL DEFAULT 0,
    stain   TEXT NOT NULL DEFAULT '',
    by_user TEXT,
    host    TEXT,
    at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_label_reprints_number ON label_reprints(number);
"""


def _has_table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def next_slide_numbers(conn, case_number: str) -> dict[str, int]:
    """{cassette code: the next free slide number} of the slides already printed for this PH number (one number of
    a range, as on the label); a block with no printed slide is not in it (it starts at 1)."""
    case = normalise_case(case_number)
    if not case or conn is None or not _has_table(conn, "label_prints"):
        return {}
    return {code: int(top) + 1 for code, top in conn.execute(
        "SELECT code, MAX(slide) FROM label_prints WHERE number=? AND kind=? GROUP BY code", (case, SLIDE))}


def printed_slides(conn, case_number: str) -> list[Label]:
    """Every slide label printed for this PH number, by block and slide number (what „Ponovna štampa” offers)."""
    case = normalise_case(case_number)
    if not case or conn is None or not _has_table(conn, "label_prints"):
        return []
    rows = conn.execute("SELECT code, slide, stain FROM label_prints WHERE number=? AND kind=? AND slide > 0",
                        (case, SLIDE)).fetchall()
    out = [Label(SLIDE, case, str(code), int(slide), str(stain or "")) for code, slide, stain in rows]
    return sorted(out, key=lambda lb: (lb.code.startswith("EXT"), lb.code, lb.slide, lb.stain))


def record_reprint(conn, user, labels: list[Label], host: str | None = None) -> int:
    """LB1: a reprint is written down (who, where, when) and never counted as a new block or slide."""
    from .storage import hostname
    host = host or hostname()
    now = datetime.now().isoformat(timespec="seconds")
    conn.executescript(REPRINT_SCHEMA)
    with conn:
        conn.executemany(
            "INSERT INTO label_reprints (number, kind, code, slide, stain, by_user, host, at) VALUES (?,?,?,?,?,?,?,?)",
            [(lb.case_number, lb.kind, lb.code, lb.slide if lb.kind == SLIDE else 0,
              (lb.stain or "").strip() if lb.kind == SLIDE else "", getattr(user, "username", None), host, now)
             for lb in labels])
    return len(labels)


def reprints(conn, case_number: str) -> list[dict]:
    case = normalise_case(case_number)
    if not case or conn is None or not _has_table(conn, "label_reprints"):
        return []
    cur = conn.execute("SELECT number, kind, code, slide, stain, by_user, host, at FROM label_reprints "
                       "WHERE number=? ORDER BY at, code, slide", (case,))
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


# ---------------------------------------------------------------- label size and settings

@dataclass
class Template:
    width_mm: float
    height_mm: float
    margin_mm: float = 1.0
    barcode: bool = True
    dpi: int = 300                       # ZPL only: printer resolution (203, 300 or 600)
    rotate: int = 0                      # 0 or 180 (some printers feed the label upside down)

    def dots(self, mm: float) -> int:
        return round(mm / 25.4 * self.dpi)


DEFAULT_TEMPLATES = {
    CASSETTE: Template(26.0, 12.0, 0.8),
    SLIDE: Template(25.0, 25.0, 1.0),
}

DRIVERS = {
    "windows": "Windows štampač (drajver)",
    "zpl_raw": "ZPL na Windows štampač (Zebra i slični)",
    "zpl_net": "ZPL preko mreže (IP, port 9100)",
    "zpl_file": "ZPL datoteka",
    "folder": "Datoteka u folderu programa štampača",
}


@dataclass
class Output:
    driver: str = "windows"
    printer: str = ""                    # Windows printer name (windows, zpl_raw)
    host: str = ""                       # zpl_net
    port: int = 9100
    path: str = ""                       # zpl_file: file; folder: folder
    template: Template = field(default_factory=lambda: replace(DEFAULT_TEMPLATES[SLIDE]))


# ---------------------------------------------------------------- drawing (any QPaintDevice: printer, image)

def _fit_font(painter, family: str, bold: bool, text: str, max_w: float, max_h: float):
    from PySide6.QtGui import QFont, QFontMetricsF
    f = QFont(family)
    f.setBold(bold)
    size = max(1.0, max_h)
    f.setPixelSize(max(1, int(size)))
    while size > 1:
        f.setPixelSize(max(1, int(size)))
        fm = QFontMetricsF(f, painter.device())
        if fm.horizontalAdvance(text) <= max_w and fm.height() <= max_h * 1.25:
            break
        size *= 0.92
    return f


def _longer(label: Label) -> str:
    """Both lines get one font size, the one the longer line fits."""
    return max((label.case_number, label.code), key=len)


def _draw_matrix(painter, payload: str, x: float, y: float, side: float, shape: str = "square") -> float:
    """Draws the DataMatrix with its top-left at (x, y), at most `side` high; returns the width used."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor
    m = datamatrix.encode(payload, shape)
    rows, cols = len(m), len(m[0])
    mod = side / rows
    painter.save()
    painter.setPen(QColor(0, 0, 0, 0))   # paper
    painter.setBrush(QColor(0, 0, 0))   # paper
    for r, row in enumerate(m):
        for c, v in enumerate(row):
            if v:
                painter.drawRect(QRectF(x + c * mod, y + r * mod, mod * 1.001, mod * 1.001))
    painter.restore()
    return cols * mod


def draw(painter, label: Label, tpl: Template, x0: float = 0.0, y0: float = 0.0, px_per_mm: float | None = None):
    """Draws one label at (x0, y0) in the painter's device units (`px_per_mm` from the device if not given)."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor
    if px_per_mm is None:
        px_per_mm = painter.device().logicalDpiX() / 25.4
    k = px_per_mm
    w, h, mg = tpl.width_mm * k, tpl.height_mm * k, tpl.margin_mm * k
    painter.save()
    painter.translate(x0, y0)
    if tpl.rotate == 180:
        painter.translate(w, h)
        painter.rotate(180)
    painter.fillRect(QRectF(0, 0, w, h), QColor(255, 255, 255))   # paper
    painter.setPen(QColor(0, 0, 0))   # paper
    iw, ih = w - 2 * mg, h - 2 * mg
    family = "Arial"
    if label.kind == CASSETTE or w >= 1.6 * h:
        # wide: code on the left, two lines of text on the right
        used = 0.0
        if tpl.barcode:
            used = _draw_matrix(painter, label.payload(), mg, mg, ih) + 1.2 * k
        tx, tw = mg + used, iw - used
        line_h = ih / 2
        painter.setFont(_fit_font(painter, family, True, _longer(label), tw, line_h * 0.9))
        for i, text in enumerate((label.case_number, label.code)):
            painter.drawText(QRectF(tx, mg + i * line_h, tw, line_h), Qt.AlignLeft | Qt.AlignVCenter, text)
        if label.kind == SLIDE and label.detail():
            painter.setFont(_fit_font(painter, family, False, label.detail(), tw, line_h * 0.45))
            painter.drawText(QRectF(tx, mg + ih - line_h * 0.45, tw, line_h * 0.45),
                             Qt.AlignRight | Qt.AlignBottom, label.detail())
    else:
        # tall / square: case number, code below, then the DataMatrix with stain and slide number beside it
        line_h = ih * (0.22 if tpl.barcode else 0.33)
        painter.setFont(_fit_font(painter, family, True, _longer(label), iw, line_h * 0.9))
        for i, text in enumerate((label.case_number, label.code)):
            painter.drawText(QRectF(mg, mg + i * line_h, iw, line_h), Qt.AlignHCenter | Qt.AlignVCenter, text)
        top = mg + 2 * line_h + 0.6 * k
        rest = mg + ih - top
        tx = mg
        if tpl.barcode and rest > 3 * k:
            tx += _draw_matrix(painter, label.payload(), mg, top, rest) + 1.0 * k
        tw = mg + iw - tx
        extra = [t for t in (label.stain, label.note, f"pl. {label.slide}" if label.slide else "") if t]
        if label.kind == CASSETTE:
            extra = []
        if extra and tw > 2 * k:
            lh = min(rest / max(1, len(extra)), line_h)
            for i, text in enumerate(extra):
                painter.setFont(_fit_font(painter, family, i == 0, text, tw, lh * 0.85))
                painter.drawText(QRectF(tx, top + i * lh, tw, lh), Qt.AlignLeft | Qt.AlignVCenter, text)
    painter.restore()


def render_image(label: Label, tpl: Template, px_per_mm: float = 12.0):
    """The label as a QImage (preview, tests)."""
    from PySide6.QtGui import QColor, QImage, QPainter
    img = QImage(max(1, round(tpl.width_mm * px_per_mm)), max(1, round(tpl.height_mm * px_per_mm)),
                 QImage.Format_RGB32)
    img.fill(QColor(255, 255, 255))   # paper
    p = QPainter(img)
    p.setRenderHint(QPainter.TextAntialiasing)
    draw(p, label, tpl, 0, 0, px_per_mm)
    p.end()
    return img


def _paint_pages(device, labels: list[Label], tpl: Template, new_page) -> None:
    from PySide6.QtGui import QPainter
    p = QPainter(device)
    if not p.isActive():
        raise PrintError("Štampač nije moguće otvoriti")
    try:
        k = device.logicalDpiX() / 25.4
        for i, lab in enumerate(labels):
            if i:
                new_page()
            draw(p, lab, tpl, 0, 0, k)
    finally:
        p.end()


def _page_size(tpl: Template):
    from PySide6.QtCore import QMarginsF, QSizeF
    from PySide6.QtGui import QPageLayout, QPageSize
    size = QPageSize(QSizeF(tpl.width_mm, tpl.height_mm), QPageSize.Millimeter, "Nalepnica",
                     QPageSize.ExactMatch)
    return QPageLayout(size, QPageLayout.Portrait, QMarginsF(0, 0, 0, 0), QPageLayout.Millimeter)


def print_windows(labels: list[Label], tpl: Template, printer_name: str) -> None:
    from PySide6.QtPrintSupport import QPrinter, QPrinterInfo
    if printer_name and printer_name not in QPrinterInfo.availablePrinterNames():
        raise PrintError(f"Štampač „{printer_name}” nije pronađen na ovom računaru")
    pr = QPrinter(QPrinter.HighResolution)
    if printer_name:
        pr.setPrinterName(printer_name)
    pr.setDocName("BRPIS nalepnice")
    pr.setFullPage(True)
    layout = _page_size(tpl)
    pr.setPageLayout(layout)
    _paint_pages(pr, labels, tpl, pr.newPage)


# ---------------------------------------------------------------- ZPL (Zebra and compatible printers)

def _zpl_text(t: str) -> str:
    return t.replace("^", " ").replace("~", " ").replace("\\", "/")


def zpl(labels: list[Label], tpl: Template) -> str:
    """ZPL II, one ^XA…^XZ per label; the DataMatrix is drawn by the printer itself (^BX)."""
    d = tpl.dots
    W, H, M = d(tpl.width_mm), d(tpl.height_mm), d(tpl.margin_mm)
    iw, ih = W - 2 * M, H - 2 * M
    out = []
    for lab in labels:
        z = ["^XA", "^CI28", f"^PW{W}", f"^LL{H}", "^LH0,0", "^POI" if tpl.rotate == 180 else "^PON"]
        payload = datamatrix.plain(lab.payload())
        wide = lab.kind == CASSETTE or tpl.width_mm >= 1.6 * tpl.height_mm
        if wide:
            used = 0
            if tpl.barcode:
                rows = len(datamatrix.encode(payload))
                mod = max(1, ih // rows)
                z += [f"^FO{M},{M}^BXN,{mod},200^FD{payload}^FS"]
                used = mod * rows + d(1.2)
            lh = ih // 2
            z += [f"^FO{M + used},{M}^A0N,{int(lh * 0.85)},{int(lh * 0.7)}^FD{_zpl_text(lab.case_number)}^FS",
                  f"^FO{M + used},{M + lh}^A0N,{int(lh * 0.85)},{int(lh * 0.7)}^FD{lab.code}^FS"]
            if lab.kind == SLIDE and lab.detail():
                sh = int(lh * 0.4)
                z += [f"^FO{M + used},{M + ih - sh}^FB{iw - used},1,0,R^A0N,{sh},{sh}^FD{_zpl_text(lab.detail())}^FS"]
        else:
            lh = int(ih * (0.22 if tpl.barcode else 0.33))
            for i, text in enumerate((lab.case_number, lab.code)):
                z.append(f"^FO{M},{M + i * lh}^FB{iw},1,0,C^A0N,{int(lh * 0.85)},{int(lh * 0.75)}"
                         f"^FD{_zpl_text(text)}^FS")
            top = M + 2 * lh + d(0.6)
            rest = M + ih - top
            tx = M
            if tpl.barcode:
                rows = len(datamatrix.encode(payload))
                mod = max(1, rest // rows)
                z.append(f"^FO{M},{top}^BXN,{mod},200^FD{payload}^FS")
                tx += mod * rows + d(1.0)
            extra = [t for t in (lab.stain, lab.note, f"pl. {lab.slide}" if lab.slide else "") if t]
            if lab.kind == SLIDE and extra:
                eh = min(rest // max(1, len(extra)), lh)
                for i, text in enumerate(extra):
                    z.append(f"^FO{tx},{top + i * eh}^A0N,{int(eh * 0.8)},{int(eh * 0.7)}^FD{_zpl_text(text)}^FS")
        z.append("^XZ")
        out.append("\n".join(z))
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- sending

class PrintError(RuntimeError):
    pass


def send_raw_windows(data: bytes, printer_name: str, doc_name: str = "BRPIS nalepnice") -> None:
    """Bytes to a Windows printer as they are (RAW), the way Zebra printers take ZPL."""
    if sys.platform != "win32":
        raise PrintError("Slanje ZPL-a preko Windows štampača radi samo na Windowsu")
    import ctypes
    from ctypes import wintypes
    winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)

    class DOC_INFO_1(ctypes.Structure):
        _fields_ = [("pDocName", wintypes.LPWSTR), ("pOutputFile", wintypes.LPWSTR), ("pDatatype", wintypes.LPWSTR)]

    h = wintypes.HANDLE()
    if not winspool.OpenPrinterW(printer_name, ctypes.byref(h), None):
        raise PrintError(f"Štampač „{printer_name}” nije moguće otvoriti (greška {ctypes.get_last_error()})")
    try:
        info = DOC_INFO_1(doc_name, None, "RAW")
        if not winspool.StartDocPrinterW(h, 1, ctypes.byref(info)):
            raise PrintError(f"Štampač ne prima posao (greška {ctypes.get_last_error()})")
        try:
            winspool.StartPagePrinter(h)
            written = wintypes.DWORD()
            buf = ctypes.create_string_buffer(data, len(data))
            if not winspool.WritePrinter(h, buf, len(data), ctypes.byref(written)) or written.value != len(data):
                raise PrintError("Slanje na štampač nije uspelo")
            winspool.EndPagePrinter(h)
        finally:
            winspool.EndDocPrinter(h)
    finally:
        winspool.ClosePrinter(h)


def send_network(data: bytes, host: str, port: int = 9100, timeout: float = 5.0) -> None:
    if not host:
        raise PrintError("Upišite IP adresu štampača")
    try:
        with socket.create_connection((host, int(port)), timeout=timeout) as s:
            s.sendall(data)
    except OSError as e:
        raise PrintError(f"Štampač {host}:{port} se ne javlja ({e})") from e


def folder_job(labels: list[Label], folder: str | Path, now: datetime | None = None) -> Path:
    """One semicolon-separated UTF-8 file per job (header line included) for a printer program that watches a
    folder. Columns: vrsta;slucaj;kalup;oznaka;plocica;bojenje;napomena;kod."""
    folder = Path(folder)
    if not str(folder) or not folder.is_dir():
        raise PrintError(f"Folder „{folder}” ne postoji")
    now = now or datetime.now()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(["vrsta", "slucaj", "kalup", "oznaka", "plocica", "bojenje", "napomena", "kod"])
    for lab in labels:
        w.writerow([lab.kind, lab.case_number, lab.code, describe(lab.code), lab.slide or "", lab.stain, lab.note,
                    lab.payload()])
    base = f"sinoptik_{now:%Y%m%d_%H%M%S_%f}"
    tmp = folder / (base + ".tmp")
    tmp.write_bytes(buf.getvalue().encode("utf-8-sig"))
    final = folder / (base + ".csv")
    tmp.replace(final)                      # the printer program never sees a half-written file
    return final


def send(labels: list[Label], out: Output) -> str:
    """Prints the labels through the chosen driver; returns a short Serbian description of what was done."""
    if not labels:
        raise PrintError("Nema nalepnica za štampu")
    n = len(labels)
    tpl = out.template
    if out.driver == "windows":
        print_windows(labels, tpl, out.printer)
        return f"Poslato {n} nalepnica na štampač {out.printer or '(podrazumevani)'}"
    if out.driver in ("zpl_raw", "zpl_net", "zpl_file"):
        data = zpl(labels, tpl).encode("utf-8")
        if out.driver == "zpl_raw":
            if not out.printer:
                raise PrintError("Izaberite štampač")
            send_raw_windows(data, out.printer)
            return f"Poslato {n} nalepnica (ZPL) na {out.printer}"
        if out.driver == "zpl_net":
            send_network(data, out.host, out.port)
            return f"Poslato {n} nalepnica (ZPL) na {out.host}:{out.port}"
        if not out.path:
            raise PrintError("Izaberite datoteku za ZPL")
        Path(out.path).write_bytes(data)
        return f"Sačuvano {n} nalepnica (ZPL) u {out.path}"
    if out.driver == "folder":
        p = folder_job(labels, out.path)
        return f"Predato {n} nalepnica programu štampača ({p.name})"
    raise PrintError(f"Nepoznat način štampe: {out.driver}")


# ---------------------------------------------------------------- settings per computer (QSettings)

def load_output(settings, kind: str) -> Output:
    g = f"labels/{kind}/"
    d = DEFAULT_TEMPLATES[kind]

    def val(key, default, typ):
        v = settings.value(g + key, default)
        try:
            return typ(v) if typ is not bool else (v in (True, "true", "1", 1))
        except (TypeError, ValueError):
            return default

    tpl = Template(val("width_mm", d.width_mm, float), val("height_mm", d.height_mm, float),
                   val("margin_mm", d.margin_mm, float), val("barcode", d.barcode, bool),
                   val("dpi", d.dpi, int), val("rotate", d.rotate, int))
    drv = val("driver", "windows", str)       # the removed PDF driver (or anything unknown): the Windows printer
    return Output(drv if drv in DRIVERS else "windows", val("printer", "", str), val("host", "", str),
                  val("port", 9100, int), val("path", "", str), tpl)


def save_output(settings, kind: str, out: Output) -> None:
    g = f"labels/{kind}/"
    t = out.template
    for key, v in (("driver", out.driver), ("printer", out.printer), ("host", out.host), ("port", out.port),
                   ("path", out.path), ("width_mm", t.width_mm), ("height_mm", t.height_mm),
                   ("margin_mm", t.margin_mm), ("barcode", t.barcode), ("dpi", t.dpi), ("rotate", t.rotate)):
        settings.setValue(g + key, v)
