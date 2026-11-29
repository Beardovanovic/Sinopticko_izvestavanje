"""TEMPORARY CI probe 3: does Qt draw text under the platform/font settings in the environment?"""
import os, sys
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter
from PySide6.QtWidgets import QApplication
app = QApplication([])
img = QImage(320, 120, QImage.Format_RGB32)
img.fill(QColor(255, 255, 255))
p = QPainter(img)
f = QFont("Arial"); f.setPixelSize(40); p.setFont(f); p.setPen(QColor(0, 0, 0))
p.drawText(0, 20, 320, 60, Qt.AlignHCenter, "10741/26")
p.end()
dark = sum(1 for y in range(120) for x in range(320) if QColor(img.pixel(x, y)).lightness() < 128)
print(app.platformName(), "QT_QPA_FONTDIR=", os.environ.get("QT_QPA_FONTDIR"), "families", len(QFontDatabase.families()),
      "dark pixels", dark)
