"""
The strips of colour that stand before the names of the spectrum viewer's colormaps.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QIcon, QPainter, QPixmap


def colormap_strip(name, width=36, height=8):
    """A small gradient of the colormap ``name`` (left: low), rounded."""
    import matplotlib.pyplot as plt
    import numpy as np
    from PyQt5.QtCore import QRectF
    from PyQt5.QtGui import QColor, QLinearGradient, QPainterPath

    colours = plt.get_cmap(name)(np.linspace(0, 1, 9))
    scale = 2
    pixmap = QPixmap(width * scale, height * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    gradient = QLinearGradient(0, 0, width, 0)
    for i, (r, g, b, _a) in enumerate(colours):
        gradient.setColorAt(i / (len(colours) - 1), QColor.fromRgbF(r, g, b))
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, width, height), 2, 2)
    painter.fillPath(path, gradient)
    painter.end()
    return QIcon(pixmap)
