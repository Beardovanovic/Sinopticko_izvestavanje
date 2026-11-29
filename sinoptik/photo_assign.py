"""Grossing photos given to cases by more than their names (v0.59.0).

Until v0.58 a photo belonged to a case only when its file name or one of its folders carried the case number.
Now every photo gets a case from the strongest evidence there is, with its source and a status:

A  the name or a folder carries the number (photos.keys_for)               -> filed, source 'ime'
B  a case was open on a Grossing PC when the photo was taken              -> filed, source 'aktivan'
   (only when the camera's clock offset to the PC is known and stable; otherwise only a suggestion)
C  a printed Sinoptik code (Code 128, QR or DataMatrix) is in the photo    -> filed, source 'kod';
   it also files the photos of the same burst without a number            -> filed, source 'kod u nizu'
   (label text read by OCR comes later through the slide readers          -> source 'ocr')
D  time and sequence: a burst with no evidence between bursts of two known numbers taken in ascending order
   is OFFERED the numbers in between, or an ex tempore case opened at that time  -> suggestion only
E  a person confirms, changes or rejects (table photo_assign in the department database) -> wins over all.

Conflicts between filing sources are never resolved here: the photo stays where the strongest source puts it
(the name first) and is listed as 'sukob' with both numbers until a person picks one. Nothing in this module
touches the photo folder or a database: it reads plain values and returns what each photo should be.
"""
from __future__ import annotations

import os
import re
import struct
import time
from dataclasses import dataclass, field
from datetime import datetime

from .photos import CaseKey

BURST_GAP = 180                 # s between two photos of one burst (one specimen at the grossing table)
IDLE_SECONDS = 20 * 60          # an open case without input for this long no longer counts as active
OFFSET_RANGE = 3 * 3600         # the camera's clock may be this far from the PC's (either way)
OFFSET_STEP = 60
MIN_ANCHORS = 5                 # photos with a known number (and an interval of that case) for a stable offset
AGREE = 0.9                     # … and the share of them the chosen offset has to put in their own case
ANCHOR_DAYS = 14                # only anchors this recent count (a camera clock drifts, is set again)
ET_WINDOW = 15 * 60             # an ex tempore case opened this close to a burst is offered for it

FILED, SUGGESTED, CONFLICT, NONE, REJECTED = "filed", "predlog", "sukob", "none", "odbijen"
SRC_NAME, SRC_ACTIVE, SRC_CODE, SRC_CODE_BURST, SRC_OCR, SRC_PERSON, SRC_TIME, SRC_ET, SRC_BURST = (
    "ime", "aktivan", "kod", "kod u nizu", "ocr", "potvrda", "vreme", "ex tempore", "niz")
SOURCE_LABEL = {SRC_NAME: "ime fajla ili foldera", SRC_ACTIVE: "aktivan slučaj", SRC_CODE: "kod na fotografiji",
                SRC_CODE_BURST: "kod u istom nizu", SRC_OCR: "tekst nalepnice", SRC_PERSON: "potvrđeno",
                SRC_TIME: "po vremenu", SRC_ET: "ex tempore", SRC_BURST: "isti niz"}
_PRIORITY = (SRC_NAME, SRC_CODE, SRC_OCR, SRC_ACTIVE)     # the first that has a number files the photo

Keys = tuple  # tuple[CaseKey, ...]: every number of a case (a range 110-112/26 has three)


def keys_text(keys) -> str:
    return ",".join(f"{k.number}/{k.year}" for k in keys or ())


def keys_parse(text: str | None) -> Keys:
    out = []
    for part in (text or "").split(","):
        if "/" in part:
            n, y = part.split("/")
            out.append(CaseKey(int(n), int(y)))
    return tuple(out)


def show(keys) -> str:
    """'1234/26' (a range: '110-112/26') for the person reading a suggestion."""
    keys = tuple(keys or ())
    if not keys:
        return ""
    a, b = keys[0], keys[-1]
    return f"{a.number}/{a.yy}" if len(keys) == 1 else f"{a.number}-{b.number}/{a.yy}"


def case_keys(case_number: str | None) -> Keys:
    """'1234/26' -> (1234/2026,); a range -> every number; not a case number -> ()."""
    from .casenum import case_numbers
    out = []
    for k in case_numbers(case_number or ""):
        n, yy = k.split("/")
        out.append(CaseKey(int(n), 2000 + int(yy)))
    return tuple(out)


def _hm(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M")


# ---------------------------------------------------------------- when the photo was taken
_TAG_DATETIME, _TAG_EXIF_IFD, _TAG_ORIGINAL, _TAG_DIGITIZED = 0x0132, 0x8769, 0x9003, 0x9004


def exif_datetime(head: bytes) -> datetime | None:
    """DateTimeOriginal (else DateTimeDigitized, else DateTime) from the EXIF block of a JPEG or a TIFF; None
    when there is none. `head` = the first bytes of the file (the EXIF block is in the first 64 KB)."""
    tiff = None
    if head[:2] == b"\xff\xd8":                        # JPEG: look for the APP1 'Exif' segment
        i = 2
        while i + 4 <= len(head) and head[i] == 0xFF:
            marker = head[i + 1]
            if marker in (0xD9, 0xDA):                   # end of image / start of the picture data
                break
            if marker == 0x01 or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            size = struct.unpack(">H", head[i + 2:i + 4])[0]
            if marker == 0xE1 and head[i + 4:i + 10] == b"Exif\x00\x00":
                tiff = head[i + 10:i + 2 + size]
                break
            i += 2 + size
    elif head[:4] in (b"II*\x00", b"MM\x00*"):
        tiff = head
    if not tiff or len(tiff) < 8:
        return None
    end = "<" if tiff[:2] == b"II" else ">"

    def ifd(offset: int) -> dict[int, tuple[int, int, bytes]]:
        out = {}
        if offset + 2 > len(tiff):
            return out
        n = struct.unpack(end + "H", tiff[offset:offset + 2])[0]
        for j in range(n):
            e = offset + 2 + 12 * j
            if e + 12 > len(tiff):
                break
            tag, typ, count = struct.unpack(end + "HHI", tiff[e:e + 8])
            out[tag] = (typ, count, tiff[e + 8:e + 12])
        return out

    def text(entry) -> str | None:
        typ, count, raw = entry
        if typ != 2:
            return None
        if count <= 4:
            data = raw[:count]
        else:
            off = struct.unpack(end + "I", raw)[0]
            data = tiff[off:off + count]
        return data.split(b"\x00")[0].decode("ascii", "replace").strip()

    try:
        first = struct.unpack(end + "I", tiff[4:8])[0]
        ifd0 = ifd(first)
        found = []
        if _TAG_EXIF_IFD in ifd0:
            sub = ifd(struct.unpack(end + "I", ifd0[_TAG_EXIF_IFD][2])[0])
            found += [sub.get(_TAG_ORIGINAL), sub.get(_TAG_DIGITIZED)]
        found.append(ifd0.get(_TAG_DATETIME))
        for entry in found:
            if entry is None:
                continue
            t = text(entry)
            if t:
                try:
                    return datetime.strptime(t[:19], "%Y:%m:%d %H:%M:%S")
                except ValueError:
                    continue
    except struct.error:
        return None
    return None


def capture_time(path: str, created: float | None = None) -> tuple[float, str]:
    """(when the photo was taken, 'exif' | 'datoteka'): the camera's date taken, else the file's creation time
    (what the index already has), else its modified time."""
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
        dt = exif_datetime(head)
        if dt is not None:
            return time.mktime(dt.timetuple()), "exif"
    except (OSError, OverflowError, ValueError):
        pass
    if created:
        return float(created), "datoteka"
    try:
        st = os.stat(path)
        born = getattr(st, "st_birthtime", None) or (st.st_ctime if os.name == "nt" else None)
        return float(born or st.st_mtime), "datoteka"
    except OSError:
        return 0.0, "datoteka"


# ---------------------------------------------------------------- printed codes in the photo
_CODE_CASE = re.compile(r"(?<!\d)0*(\d{1,6})\s*/\s*(\d{2})(?!\d)")
CODE_SIDES = (2400, 0)          # read at this longest side first, then at full size (0) when nothing was found


def code_case(text: str) -> Keys:
    """The case a decoded code stands for: the case code 'n/yy' (Code 128 or QR on the grossing sheet) or a
    cassette / slide label 'n/yy-000002[-1]' (DataMatrix). Only a valid case number counts."""
    from .casenum import check
    m = _CODE_CASE.search(text or "")
    if not m:
        return ()
    number, _why = check(f"{int(m.group(1))}/{m.group(2)}")
    return case_keys(number.text()) if number else ()


def _gray(img):
    import numpy as np
    from PySide6.QtGui import QImage
    g = img.convertToFormat(QImage.Format_Grayscale8)
    w, h, bpl = g.width(), g.height(), g.bytesPerLine()
    return np.frombuffer(bytes(g.constBits()), dtype=np.uint8).reshape(h, bpl)[:, :w].copy()


def decoder_available() -> bool:
    try:
        import zxingcpp  # noqa: F401
        return True
    except Exception:
        return False


def _zxing(gray) -> list[str]:
    import zxingcpp
    F = zxingcpp.BarcodeFormat
    try:
        found = zxingcpp.read_barcodes(gray, formats=(F.Code128, F.QRCode, F.DataMatrix))
    except TypeError:                                     # an older zxing-cpp: formats as flags
        found = zxingcpp.read_barcodes(gray, formats=F.Code128 | F.QRCode | F.DataMatrix)
    return [r.text for r in found]


DMTX_TIMEOUT_MS = 1500


def _dmtx(gray) -> list[str]:
    """libdmtx (pylibdmtx), the second reader of DataMatrix only, tried when zxing-cpp finds nothing."""
    try:
        from pylibdmtx import pylibdmtx
    except Exception:                                     # not installed, or its library is missing
        return []
    try:
        h, w = gray.shape[:2]
        found = pylibdmtx.decode((gray.tobytes(), w, h), timeout=DMTX_TIMEOUT_MS, max_count=4)
    except Exception:
        return []
    return [r.data.decode("latin-1", "replace") for r in found]


def read_codes(path: str) -> list[Keys]:
    """Every case whose printed code can be decoded anywhere in the photo (distinct, in the order found).
    [] when there is none or the decoder is missing. Reads the photo only."""
    try:
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QImageReader
    except Exception:
        return []
    zx = decoder_available()
    small = None
    for side in CODE_SIDES:
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        size = reader.size()
        if side and size.isValid() and max(size.width(), size.height()) > side:
            f = side / max(size.width(), size.height())
            reader.setScaledSize(QSize(max(1, int(size.width() * f)), max(1, int(size.height() * f))))
        elif side and size.isValid():
            continue                                      # already small: the full-size reading below does it
        img = reader.read()
        if img.isNull():
            return []
        gray = _gray(img)
        small = gray if small is None else small
        try:
            texts = _zxing(gray) if zx else []
        except Exception:
            texts = []
        out = _cases(texts)
        if out:
            return out
    return _cases(_dmtx(small)) if small is not None else []


def _cases(texts) -> list[Keys]:
    out: list[Keys] = []
    for t in texts:
        keys = code_case(t)
        if keys and keys not in out:
            out.append(keys)
    return out


# ---------------------------------------------------------------- the evidence and the result
@dataclass
class Interval:
    """A case open on a Grossing PC (department database table gross_activity); `end` None = still open."""
    keys: Keys
    host: str
    start: float
    end: float | None


@dataclass
class Item:
    rel: str
    capture: float
    name: Keys = ()                       # A
    codes: list = field(default_factory=list)   # C: every case decoded in the photo
    ocr: Keys = ()                        # C: label text both (or two of three) readers agree on
    person: tuple | None = None           # E: ('confirmed' | 'changed', keys) or ('rejected', ())


@dataclass
class Result:
    status: str = NONE
    source: str = ""
    keys: Keys = ()                       # the case the photo is filed under (shown in the case)
    suggest: Keys = ()                    # offered, shown only in the Predlozi list
    reason: str = ""
    conflict: list = field(default_factory=list)   # [(source, keys)] that disagree with `keys`
    burst: int = 0


def estimate_offset(anchors: list[tuple[float, Keys]], intervals: list[Interval], now: float | None = None
                    ) -> tuple[float, bool, int]:
    """(offset, stable, anchors used): PC time = capture + offset. Tries every offset from -OFFSET_RANGE to
    +OFFSET_RANGE in OFFSET_STEP steps and takes the one that puts the most anchors (photos with a known number
    whose case was open on a Grossing PC) inside an interval of their own case; on a tie the smallest. Stable =
    at least MIN_ANCHORS such anchors from the last ANCHOR_DAYS and at least AGREE of them in their case."""
    now = time.time() if now is None else now
    by_case: dict[CaseKey, list[Interval]] = {}
    for iv in intervals:
        for k in iv.keys:
            by_case.setdefault(k, []).append(iv)
    steps = 2 * OFFSET_RANGE // OFFSET_STEP + 1
    score = [0] * (steps + 1)
    used = 0
    for capture, keys in anchors:
        if capture < now - ANCHOR_DAYS * 86400:
            continue
        ivs = [iv for k in keys for iv in by_case.get(k, [])]
        if not ivs:
            continue
        used += 1
        hit = set()
        for iv in ivs:
            end = iv.end if iv.end is not None else now
            lo = (iv.start - capture + OFFSET_RANGE) / OFFSET_STEP
            hi = (end - capture + OFFSET_RANGE) / OFFSET_STEP
            a, b = max(0, int(-(-lo // 1))), min(steps - 1, int(hi // 1))
            hit.update(range(a, b + 1)) if a <= b else None
        for s in hit:
            score[s] += 1
    if not used:
        return 0.0, False, 0
    mid = OFFSET_RANGE // OFFSET_STEP
    top = max(score[:steps])
    near = min((s for s in range(steps) if score[s] == top), key=lambda s: abs(s - mid))
    lo = hi = near                                       # the middle of that best stretch, not its edge
    while lo > 0 and score[lo - 1] == top:
        lo -= 1
    while hi < steps - 1 and score[hi + 1] == top:
        hi += 1
    best = (lo + hi) // 2
    stable = used >= MIN_ANCHORS and top >= AGREE * used
    return float((best - mid) * OFFSET_STEP), stable, used


def active_at(t: float, intervals: list[Interval], now: float) -> list[Interval]:
    return [iv for iv in intervals if iv.start <= t <= (iv.end if iv.end is not None else now)]


def bursts(items: list[Item], gap: float = BURST_GAP) -> list[list[Item]]:
    """Photos in the order taken, cut where more than `gap` seconds pass between two of them."""
    out: list[list[Item]] = []
    for it in sorted(items, key=lambda i: (i.capture, i.rel)):
        if out and it.capture - out[-1][-1].capture <= gap:
            out[-1].append(it)
        else:
            out.append([it])
    return out


def assign(items: list[Item], intervals: list[Interval], et_cases: list[tuple[Keys, float]] | None = None,
           now: float | None = None) -> tuple[dict[str, Result], dict]:
    """What each photo is: ({rel: Result}, {'offset', 'stable', 'anchors'}). `et_cases` = (keys, when it was
    opened, PC time) of ex tempore cases. Everything given is used together: pass the photos of one period
    (a few weeks) at once."""
    now = time.time() if now is None else now
    et_cases = et_cases or []
    anchors = []
    for it in items:
        k = _strong_keys(it)
        if k:
            anchors.append((it.capture, k))
    offset, stable, used = estimate_offset(anchors, intervals, now)
    info = {"offset": offset, "stable": stable, "anchors": used}
    res: dict[str, Result] = {}

    # --- each photo on its own: A, B, C and what a person said
    for it in items:
        r = res[it.rel] = Result()
        if it.person is not None:
            action, keys = it.person
            if action == "rejected":
                r.status, r.source, r.reason = REJECTED, SRC_PERSON, "odbačen predlog"
            else:
                r.status, r.source, r.keys = FILED, SRC_PERSON, tuple(keys)
            continue
        evidence: list[tuple[str, Keys]] = []
        if it.name:
            evidence.append((SRC_NAME, tuple(it.name)))
        for c in it.codes:
            evidence.append((SRC_CODE, tuple(c)))
        if it.ocr:
            evidence.append((SRC_OCR, tuple(it.ocr)))
        pc_time = it.capture + offset
        live = active_at(pc_time, intervals, now)
        cases = {iv.keys for iv in live}
        weak = ""
        if len(cases) == 1 and stable:
            evidence.append((SRC_ACTIVE, next(iter(cases))))
        elif len(cases) == 1:
            weak = "sat kamere još nije usklađen sa računarom" if used < MIN_ANCHORS else \
                "sat kamere i računara se ne slažu pouzdano"
        elif len(cases) > 1:
            weak = "više računara za makroskopiju je tada imalo otvoren slučaj"
        if evidence:
            evidence.sort(key=lambda e: _PRIORITY.index(e[0]))
            src, keys = evidence[0]
            r.status, r.source, r.keys = FILED, src, keys
            others = []
            for s, k in evidence[1:]:
                if k != keys and (s, k) not in others:
                    others.append((s, k))
            if others:
                r.status, r.conflict = CONFLICT, others
                r.reason = "; ".join(f"{SOURCE_LABEL[s]}: {show(k)}" for s, k in [(src, keys)] + others)
        elif cases:
            ivs = sorted(live, key=lambda iv: iv.start)
            r.status, r.source = SUGGESTED, SRC_ACTIVE
            r.suggest = ivs[-1].keys
            names = ", ".join(f"{show(iv.keys)} ({iv.host}, od {_hm(iv.start)})" for iv in ivs)
            r.reason = f"aktivan slučaj u vreme snimanja: {names}; {weak}"

    # --- bursts: a printed code files its burst, other evidence offers it
    groups = bursts(items)
    for n, group in enumerate(groups, 1):
        for it in group:
            res[it.rel].burst = n
        codes = {k for it in group for k in map(tuple, it.codes)}
        labels = {res[it.rel].keys for it in group if res[it.rel].status in (FILED, CONFLICT) and res[it.rel].keys}
        empty = [it for it in group if res[it.rel].status in (NONE, SUGGESTED)]
        if not empty:
            continue
        if len(codes) == 1 and labels <= codes:
            code = next(iter(codes))
            for it in empty:
                r = res[it.rel]
                r.status, r.source, r.keys, r.suggest = FILED, SRC_CODE_BURST, code, ()
                r.reason = f"u istom nizu kao fotografija sa kodom {show(code)}"
            continue
        if len(labels) == 1:
            keys = next(iter(labels))
            for it in empty:
                r = res[it.rel]
                if r.status == SUGGESTED and r.suggest != keys:
                    r.reason += f"; u istom nizu su fotografije slučaja {show(keys)}"
                    continue
                same = r.status == SUGGESTED
                r.status, r.source, r.suggest = SUGGESTED, SRC_BURST, keys
                r.reason = f"u istom nizu kao fotografije slučaja {show(keys)}" + (
                    "; i aktivan slučaj je isti" if same else "")

    # --- sequence and ex tempore, for bursts nobody knows anything about
    _sequence(groups, res, et_cases, offset if stable else 0.0)
    return res, info


def _strong_keys(it: Item) -> Keys:
    if it.person is not None:
        return tuple(it.person[1]) if it.person[0] != "rejected" else ()
    if it.name:
        return tuple(it.name)
    if it.codes:
        return tuple(it.codes[0])
    return tuple(it.ocr)


def _burst_label(group, res) -> Keys | None:
    """The one case a burst is filed under (None: nothing, or several cases)."""
    labels = {res[it.rel].keys for it in group if res[it.rel].status in (FILED, CONFLICT) and res[it.rel].keys}
    return next(iter(labels)) if len(labels) == 1 else (() if len(labels) > 1 else None)


def _sequence(groups, res, et_cases, offset: float) -> None:
    labels = [_burst_label(g, res) for g in groups]
    unknown = [i for i, g in enumerate(groups)
               if labels[i] is None and all(res[it.rel].status == NONE for it in g)]
    if not unknown:
        return
    filed_numbers = {(k.year, k.number) for r in res.values() if r.status in (FILED, CONFLICT) for k in r.keys}
    et_numbers = {(k.year, k.number) for keys, _t in et_cases for k in keys}
    taken: set = set()
    # ex tempore first: a case opened right then is the best guess, and its number is out of the sequence
    # (each ex tempore case to the one burst nearest to when it was opened)
    offered: set[int] = set()
    for keys, t in sorted(et_cases, key=lambda e: e[1]):
        near = [(abs(groups[i][0].capture + offset - t), i) for i in unknown
                if i not in offered and abs(groups[i][0].capture + offset - t) <= ET_WINDOW]
        if near:
            _d, i = min(near)
            offered.add(i)
            _offer(groups[i], res, keys, SRC_ET, f"ex tempore slučaj {show(keys)} otvoren u {_hm(t)}")
    left = [i for i in unknown if i not in offered]
    # unknown bursts between two known ones of the same day and year, numbers going up
    known = [i for i, lab in enumerate(labels) if lab]
    left_set = set(left)
    for bi, ai in zip(known, known[1:]):
        if any(labels[k] == () for k in range(bi + 1, ai)):
            continue                                     # a burst of several cases in between: not clear
        between = [k for k in range(bi + 1, ai) if k in left_set]
        if not between:
            continue
        p, q = labels[bi][0], labels[ai][0]
        day = datetime.fromtimestamp(groups[bi][-1].capture).date()
        if datetime.fromtimestamp(groups[ai][0].capture).date() != day or p.year != q.year or q.number <= p.number:
            continue
        cands = [n for n in range(p.number + 1, q.number)
                 if (p.year, n) not in filed_numbers and (p.year, n) not in et_numbers and (p.year, n) not in taken]
        if not cands:
            continue
        where = f"između {show((p,))} i {show((q,))}"
        note = "" if len(cands) == len(between) else f" (nesigurno: {len(between)} niza, {len(cands)} slobodnih brojeva)"
        for gi, n in zip(between, cands):
            taken.add((p.year, n))
            _offer(groups[gi], res, (CaseKey(n, p.year),), SRC_TIME, f"po vremenu, {where}{note}")


def _offer(group, res, keys: Keys, source: str, reason: str) -> None:
    for it in group:
        r = res[it.rel]
        r.status, r.source, r.suggest, r.reason = SUGGESTED, source, tuple(keys), reason
