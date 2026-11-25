"""Reading the printed case number from a slide label (v0.31), offline.

Uses RapidOCR (ONNX models shipped inside the package, run by onnxruntime which dictation already uses).
Nothing leaves the computer. Handwriting is not reliable: such labels give no case number and the slide goes
to the list of unassigned slides.
"""
from __future__ import annotations

import threading

MIN_SCORE = 0.6           # lines read with less confidence are ignored

_engine = None
_lock = threading.Lock()


def available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except Exception:
        return False


def read_lines(jpeg: bytes, upside_down: bool = False) -> list[str]:
    """Text lines on the label, top to bottom (of the image turned by 180° if `upside_down`).
    Empty list if OCR is not installed or nothing was read."""
    global _engine
    try:
        import numpy as np
        import cv2
        from rapidocr_onnxruntime import RapidOCR
    except Exception:
        return []
    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return []
    if upside_down:
        img = cv2.rotate(img, cv2.ROTATE_180)
    h, w = img.shape[:2]
    if max(h, w) > 1200:                       # labels are 1711×1281: smaller is faster and reads as well
        f = 1200 / max(h, w)
        img = cv2.resize(img, (int(w * f), int(h * f)), interpolation=cv2.INTER_AREA)
    with _lock:
        if _engine is None:
            _engine = RapidOCR()
        result, _ = _engine(img)
    lines = []
    for box, text, score in result or []:
        try:
            if float(score) >= MIN_SCORE:
                top = min(p[1] for p in box)
                lines.append((top, str(text)))
        except (TypeError, ValueError):
            continue
    return [t for _, t in sorted(lines)]
