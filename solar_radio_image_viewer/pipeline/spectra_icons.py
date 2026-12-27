"""
The dynamic spectrum viewer's icons, by the names its buttons have for them
(ui/icons.py draws them), and the strips of its colormaps.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QIcon, QPainter, QPixmap

from ..ui.icons import icon as drawn_icon

_NAMES = {
    "pan": "hand", "mask": "region-blank", "keep": "region-keep", "sun": "image", "zoom_in": "zoom-in", "zoom_out": "zoom-out",
    "reset": "maximize", "refresh": "refresh-cw", "first": "chevron-first", "prev": "chevron-left", "next": "chevron-right",
    "last": "chevron-last", "up": "chevron-up", "down": "chevron-down", "top": "chevron-top", "bottom": "chevron-bottom",
}


def icon(name, palette, size=16):
    """The icon ``name`` in the theme's colours."""
    return drawn_icon(_NAMES.get(name, name), size)


def colormap_swatch(name, width=36, height=8):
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
