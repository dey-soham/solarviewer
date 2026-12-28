"""
The Sun of an image and its place, for "Move the Sun to its place"
(dialogs/phase_shift.py).

A ring stands where the Sun was in truth, as large as its disk, and does not move. The
image slides under it: as it is, with the Sun beside the ring, or as it will be, with the
Sun in it. The mouse drags it, and the arrow keys move it by a pixel of its own.
"""

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetricsF, QImage, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QSizePolicy, QWidget

from .controls import Glide
from .styles import FONT_CAPTION, RADIUS, SPACE_S

SLIDE_MS = 450  # the image under the ring: slow enough to be seen to move
LEAST, USUAL = QSize(200, 96), QSize(560, 320)
IN_VIEW = 1.7  # solar radii above and below the ring's middle that are seen at least
ROUND_SUN = 1.25  # solar radii round the Sun where it is now that are seen, too
KEYS = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, 1), Qt.Key_Down: (0, -1)}  # (to the right, up)
CROSS = 5  # px: half of the one in the middle of the ring
HALO = QColor(0, 0, 0, 150)  # round what is white, to be seen on any colours


class SunPreview(QWidget):
    """``show_sun()`` gives it an image, ``go_to()`` the pixel of it that lies under the
    middle of the ring. ``dragged`` says which one the user has moved there."""

    dragged = pyqtSignal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._seen = self._picture = None
        self._at = None  # the pixel under the middle of the ring
        self._way = None  # from which to which, while it slides
        self._apart = 0.0, 0.0  # how far the Sun is from the ring in the image as it is, in pixels
        self._held = None  # while the mouse drags it: where that was
        self._slide = Glide(self, self._go, SLIDE_MS)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(LEAST)
        self.setAccessibleName("The Sun and its place")
        self.setAccessibleDescription("The ring is the Sun's disk at its place. The arrow keys move the image under it")

    def sizeHint(self):
        return USUAL

    # -------------------------------------------------------------- what is shown
    def show_sun(self, seen, colours):
        """Show the image of ``seen`` (processing.sun_shift.Seen; None: nothing), with
        its values in ``colours`` ([row, column, RGBA], the first row at the bottom)."""
        self._slide.stop()
        self._seen, self._at = seen, None
        self._picture = None
        if seen is not None:
            shown = np.ascontiguousarray(colours[::-1])
            rows, columns = shown.shape[:2]
            self._picture = QImage(shown.data, columns, rows, 4 * columns, QImage.Format_RGBA8888).copy()
        self.setFocusPolicy(Qt.StrongFocus if seen is not None else Qt.NoFocus)
        self.setCursor(Qt.OpenHandCursor if seen is not None else Qt.ArrowCursor)
        self.update()

    def leave_room(self, sun):
        """Both the ring and the Sun at the pixel ``sun`` are in sight in the image as it is."""
        place = self._seen.place
        self._apart = tuple(abs(a - b) for a, b in zip(sun, place)) if sun and place else (0.0, 0.0)
        self.update()

    def go_to(self, at, slide=True):
        """The pixel ``at`` lies under the middle of the ring."""
        self._slide.stop()
        self._way = self._at or at, at
        if slide:
            self._slide.go(0.0, 1.0)
        else:
            self._go(1.0)

    def _go(self, part):
        self._at = tuple(a + (b - a) * part for a, b in zip(*self._way))
        self.update()

    def _scale(self):
        """Pixels of the screen for one of the image, along x and y."""
        wide, high = self._seen.radius
        room = max(IN_VIEW, self._apart[1] / high + ROUND_SUN)
        aside = self._apart[0] / wide + ROUND_SUN
        radius = min(self.height() / 2 / room, self.width() / 2 / aside)
        return radius / wide, radius / high

    # -------------------------------------------------------------------- the mouse, the keys
    def _moved(self, right, up):
        """The user has moved the image by so many of its pixels."""
        self._slide.stop()
        self._at = self._at[0] - right, self._at[1] - up
        self.update()
        self.dragged.emit(*self._at)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._at is not None:
            self._held = event.localPos()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._held is not None:
            way, self._held = event.localPos() - self._held, event.localPos()
            x, y = self._scale()
            self._moved(way.x() / x, -way.y() / y)

    def mouseReleaseEvent(self, event):
        if self._held is not None:
            self._held = None
            self.setCursor(Qt.OpenHandCursor)

    def keyPressEvent(self, event):
        if event.key() in KEYS and self._at is not None:
            pixels = 10 if event.modifiers() & Qt.ShiftModifier else 1
            right, up = KEYS[event.key()]
            self._moved(right * pixels, up * pixels)
        else:
            super().keyPressEvent(event)

    # ------------------------------------------------------------------- to draw it
    def paintEvent(self, _event):
        if self._picture is None or self._at is None:
            return
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        frame = QPainterPath()
        frame.addRoundedRect(QRectF(self.rect()), RADIUS, RADIUS)
        painter.setClipPath(frame)
        painter.fillRect(self.rect(), Qt.black)  # (in either theme, as in every well with a picture)
        x_scale, y_scale = self._scale()
        middle = QPointF(self.width() / 2, self.height() / 2)
        left, bottom = (corner - 0.5 - at for corner, at in zip(self._seen.corner, self._at))
        wide, high = self._picture.width() * self._seen.step, self._picture.height() * self._seen.step
        painter.drawImage(
            QRectF(middle.x() + left * x_scale, middle.y() - (bottom + high) * y_scale, wide * x_scale, high * y_scale),
            self._picture)
        self._draw_ring(painter, middle, self._seen.radius[0] * x_scale)
        painter.end()

    def _draw_ring(self, painter, middle, radius):
        painter.setBrush(Qt.NoBrush)
        for colour, width in ((HALO, 3.5), (Qt.white, 1.5)):
            painter.setPen(QPen(colour, width))
            painter.drawEllipse(middle, radius, radius)
            painter.drawLine(middle - QPointF(CROSS, 0), middle + QPointF(CROSS, 0))
            painter.drawLine(middle - QPointF(0, CROSS), middle + QPointF(0, CROSS))
        if self._seen.place is not None:  # what it is stands at its lower right
            font = self.font()
            font.setPointSizeF(FONT_CAPTION)
            at = middle + QPointF(radius, radius) * 0.5**0.5 + QPointF(SPACE_S, QFontMetricsF(font).ascent())
            words = QPainterPath()
            words.addText(at, font, "its place")
            painter.strokePath(words, QPen(HALO, 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.fillPath(words, Qt.white)
