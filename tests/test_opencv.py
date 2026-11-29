"""OpenCV reads and turns every slide label and grossing photo (ocr.py, orient.py, ocr3.py). Those modules treat a
picture OpenCV cannot open as "no reading", so a broken OpenCV only shows as labels never filed. This test says
it plainly (v0.60.1: on the Windows runner the OCR tests failed this way and the check stayed green)."""


def test_opencv_encodes_decodes_and_turns_a_jpeg():
    import cv2
    import numpy as np
    img = np.zeros((8, 16, 3), np.uint8)
    img[:, :8] = 255
    ok, jpg = cv2.imencode(".jpg", img)
    assert ok, f"OpenCV {cv2.__version__} ne pravi JPEG"
    back = cv2.imdecode(np.frombuffer(jpg.tobytes(), np.uint8), cv2.IMREAD_COLOR)
    assert back is not None, f"OpenCV {cv2.__version__} ({cv2.__file__}) ne otvara JPEG"
    assert back.shape == (8, 16, 3)
    turned = cv2.rotate(back, cv2.ROTATE_180)
    assert turned[:, 8:].mean() > 200 and turned[:, :8].mean() < 50


def test_label_pictures_open_through_the_program():
    import cv2
    import numpy as np
    from sinoptik import ocr, orient
    ok, jpg = cv2.imencode(".jpg", np.full((20, 40, 3), 200, np.uint8))
    assert ocr._image(jpg.tobytes(), False) is not None
    assert orient.turn_jpeg(jpg.tobytes(), 90) is not None
