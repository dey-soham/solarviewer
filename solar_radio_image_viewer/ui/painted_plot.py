"""
A plot that is painted by itself, small on a card or large in a window, and is gone along on
its one axis as every plot of the program is moved (plot_moves.AxisMoves).
"""

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFontMetricsF, QPen
from PyQt5.QtWidgets import QSizePolicy, QWidget

from .plot_moves import AxisMoves
from .styles import RADIUS, SPACE_S, SPACE_XS

ROW = 16  # pixels of a line of small text


class PaintedPlot(QWidget):
    """``whole`` is what its axis goes over and ``view`` what is seen of it, both (from, to).
    A subclass has ``ground()``, the QRectF that the curves are painted on (an empty one while
    there are none), and paints them where ``across`` says; ``name`` is what a reader of the
    screen calls it. ``wheel``: whether that zooms by itself, or with Ctrl, on a page that it
    moves."""

    whole = view = 0.0, 1.0

    def __init__(self, name, height, wheel=True, parent=None):
        super().__init__(parent)
        self.moves = AxisMoves(self, self)
        self.moves.listen(self, self.ground, self.place_at, painted=True, wheel=wheel)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMinimumHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName(name)

    def ground(self):
        raise NotImplementedError

    def look_at(self, low, high):
        self.view = low, high
        self.moves.follow()
        self.update()

    # ----------------------------------------------------------- the places
    def place_at(self, x):
        """Where on the axis the column ``x`` of the widget is."""
        box, (low, high) = self.ground(), self.view
        return low + (x - box.left()) / max(box.width(), 1) * (high - low)

    def across(self, places, box=None):
        """The columns of the widget where these ``places`` on the axis are (on its ``box``,
        for who has asked for the ground already)."""
        box, (low, high) = box or self.ground(), self.view
        return box.left() + (np.asarray(places, float) - low) / (high - low) * box.width()

    # ----------------------------------------------------------- the painting
    def paint_part(self, painter, palette, box):
        """The part of the axis that a drag is taking, over all else."""
        if self.moves.part is None:
            return
        first, last = self.across(self.moves.part, box)
        colour = QColor(palette["accent_text"])
        painter.setPen(QPen(colour, 1))
        for x in (first, last):
            painter.drawLine(QPointF(round(x) + 0.5, box.top()), QPointF(round(x) + 0.5, box.bottom()))
        colour.setAlphaF(0.16)
        painter.fillRect(QRectF(first, box.top(), last - first, box.height()), colour)

    def paint_reading(self, painter, palette, rows, x, away, middle):
        """What is under the pointer: ``rows`` of text, the first the brightest, in a box
        ``away`` pixels beside the column ``x``, on the side that has room, and its ``middle``
        at that height."""
        letters = QFontMetricsF(painter.font(), self)
        width, height = max(map(letters.horizontalAdvance, rows)) + 2 * SPACE_S, len(rows) * ROW + 2 * SPACE_XS
        left = x + away if x + away + width <= self.width() else x - away - width
        top = min(max(middle - height / 2, 0.5), self.height() - height - 0.5)
        reading = QRectF(max(left, 0.5), top, width, height)
        painter.setPen(QPen(QColor(palette["line"]), 1))
        painter.setBrush(QColor(palette["overlay"]))
        painter.drawRoundedRect(reading, RADIUS, RADIUS)
        for number, text in enumerate(rows):
            painter.setPen(QColor(palette["text" if number == 0 else "text_2"]))
            painter.drawText(
                QRectF(reading.left() + SPACE_S, reading.top() + SPACE_XS + number * ROW, width, ROW),
                Qt.AlignLeft | Qt.AlignVCenter, text,
            )

    def mousePressEvent(self, event):
        """(A card that it stands on is dragged by what is round it.)"""
        event.setAccepted(self.ground().contains(event.localPos()))
