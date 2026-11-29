"""The label tests paint their pictures with Qt (tests/test_slides._jpeg, labels.render_image). On the Windows
runner Qt's offscreen platform had no fonts and drew every character as the same empty box, so all labels were
alike and unreadable and the OCR tests failed as if the reading were broken (v0.60.2; conftest.py now points
Qt to the Windows fonts). This test says it plainly."""


def _draw(text: str):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter
    img = QImage(320, 120, QImage.Format_RGB32)
    img.fill(QColor(255, 255, 255))
    p = QPainter(img)
    f = QFont("Arial")
    f.setPixelSize(40)
    p.setFont(f)
    p.setPen(QColor(0, 0, 0))
    p.drawText(0, 20, 320, 60, Qt.AlignHCenter, text)
    p.end()
    return img


def test_qt_has_fonts_and_draws_different_text_differently():
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    assert QFontDatabase.families(), f"Qt ({app.platformName()}) nema nijedan font: tekst na slikama je prazan"
    a, b = _draw("10741/26"), _draw("10742/26")
    assert a != _draw(""), f"Qt ({app.platformName()}) ne crta tekst"
    assert a != b, f"Qt ({app.platformName()}) crta svaki znak isto (prazni kvadrati): slike nalepnica su iste"
