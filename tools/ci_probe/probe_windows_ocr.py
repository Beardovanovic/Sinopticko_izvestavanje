"""Run from the repo root on the Windows runner: python probe_windows_ocr.py
Prints the exceptions that the slide reading code catches silently."""
import sys, tempfile, traceback
from pathlib import Path
sys.path[:0] = [".", "tests"]
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from sinoptik import slides as S, ocr

def show(title, fn):
    try:
        print(title, "->", repr(fn())[:300])
    except Exception:
        print(title, "RAISED:"); traceback.print_exc()

import cv2, numpy as np
print("python", sys.version, "cv2", cv2.__version__, "numpy", np.__version__)
ok, b = cv2.imencode(".jpg", np.full((40, 120, 3), 255, np.uint8))
show("cv2 imdecode", lambda: cv2.imdecode(b, cv2.IMREAD_COLOR) is not None)

from test_slides import _slide, _jpeg
root = Path(tempfile.mkdtemp()) / "Root directory"
name = "slide-2026-11-04T07-06-00-R1-S1"
_slide(root, name, "slide 0")
label = S.read_image(root / name, "LABEL")
print("label bytes", len(label or b""), "starts", (label or b"")[:4])
show("cv2 imdecode label", lambda: cv2.imdecode(np.frombuffer(label, np.uint8), cv2.IMREAD_COLOR) is not None)
fake = lambda jpeg, upside_down=False: ["10741/26", "000001"]
show("read_label (fake OCR, no try)", lambda: S.read_label(label, fake, str))
show("read_slide (fake OCR)", lambda: S.read_slide(root / name, fake, str).reason)

j = _jpeg("10741/26\n000001", (1711, 1281))
show("ocr._image", lambda: None if ocr._image(j, False) is None else ocr._image(j, False).shape)
show("ENGINE_A.read_lines (no try)", lambda: [ln.text for ln in ocr.ENGINE_A.read_lines(ocr._image(j, False))])
