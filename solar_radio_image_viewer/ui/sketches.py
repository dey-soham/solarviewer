"""
What small drawn pictures are made of: the sky, the Sun in it and a radio source, for
the rows of the Combine card (ui/combine_rows.py) and for What's new
(dialogs/news_pictures.py).
"""

from PyQt5.QtCore import QPointF
from PyQt5.QtGui import QColor, QPainter, QRadialGradient

SKY = "#06070c"


def disk(painter, x, y, radius, *stops):
    """A disk whose colours are ``stops``: (how far from its middle, colour)."""
    gradient = QRadialGradient(QPointF(x, y), radius)
    for at, colour in stops:
        gradient.setColorAt(at, QColor(colour))
    painter.setBrush(gradient)
    painter.drawEllipse(QPointF(x, y), radius, radius)


def glow(painter, x, y, radius, colour, strength=1.0):
    """A radio source: its light is added to what is there."""
    full, none = QColor(colour), QColor(colour)
    full.setAlphaF(strength)
    none.setAlphaF(0)
    painter.setCompositionMode(QPainter.CompositionMode_Screen)
    disk(painter, x, y, radius, (0, full), (0.45, full), (1, none))
    painter.setCompositionMode(QPainter.CompositionMode_SourceOver)


def sun(painter, x, y, radius):
    """The Sun in the extreme ultraviolet."""
    disk(painter, x, y, radius, (0, "#5a5a62"), (0.86, "#74747c"), (1, "#b4b4bb"))
