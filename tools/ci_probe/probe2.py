"""TEMPORARY CI probe 2: why RapidOCR reads nothing and the fake-OCR index test files nothing on Windows."""
import os, sys, sqlite3, tempfile, traceback
from pathlib import Path
sys.path[:0] = [".", "tests"]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
mode = sys.argv[1]

def raw(tag):
    import numpy as np, cv2
    from test_slides import _jpeg
    j = _jpeg("10741/26\n000001", (1711, 1281))
    img = cv2.imdecode(np.frombuffer(j, np.uint8), cv2.IMREAD_COLOR)
    import onnxruntime as ort, rapidocr
    print(tag, "onnxruntime", ort.__version__, ort.get_available_providers())
    mdir = Path(rapidocr.__file__).parent / "models"
    print(tag, "models", [(p.name, p.stat().st_size) for p in mdir.iterdir()])
    from rapidocr import RapidOCR
    eng = RapidOCR(params={"Global.log_level": "info"})
    out = eng(img)
    print(tag, "boxes", None if out.boxes is None else len(out.boxes), "txts", out.txts, "scores", out.scores)
    print(tag, "elapse", getattr(out, "elapse", None))

if mode == "noqt":
    raw("NOQT")
elif mode == "qt":
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    raw("QT")
elif mode == "index":
    from sinoptik import slides as S
    from test_slides import _slide
    root = Path(tempfile.mkdtemp()) / "Root directory"
    names = [f"slide-2026-11-04T07-{m:02d}-00-R1-S{i}" for i, m in enumerate((6, 12, 15, 20), 1)]
    for i, n in enumerate(names):
        _slide(root, n, f"slide {i}")
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    answers = {0: ["10741/26", "000001"], 1: ["10741/26", "000002"], 2: ["hut", "894413"], 3: ["10742/26", "000001"]}
    by_label = {S.read_image(root / n, "LABEL"): answers[i] for i, n in enumerate(names)}
    calls = []
    def fake_ocr(jpeg, upside_down=False):
        calls.append(jpeg)
        return by_label[jpeg]
    for n in names:
        try:
            print("read_label", n, S.read_label(S.read_image(root / n, "LABEL"), fake_ocr, str))
        except Exception:
            print("read_label RAISED", n); traceback.print_exc()
    calls.clear()
    print("index_new", S.index_new(idx, root, fake_ocr, second=str), "calls", len(calls))
    for row in idx.conn.execute("SELECT * FROM slide_index"):
        print("ROW", row)
