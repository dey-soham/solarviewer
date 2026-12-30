"""
What lies over the pictures of a page: the card of the tool in the hand, the plot
of a profile. It has the ground of a card, can be dragged by it, and stays within
the panes and where the picture under it is to be seen.
"""

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QPoint, QRect, QRectF, Qt
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import QFrame, QWidget

from ..ui.geometry import uncovered
from ..ui.styles import RADIUS_LG, SPACE_S, theme_manager


MIDDLE = 8  # the part of a picture either way of its middle that is left in sight
LEAST_FOOT = 2  # as near as a floating thing comes to the lower edge of the page, where the axis has its name


def covered(box, other):
    """How many pixels of ``other`` lie under ``box``."""
    both = box & other
    return max(both.width(), 0) * max(both.height(), 0)


def middle_of(picture):
    """What stays in sight of a ``picture``, where there is a choice: there the Sun is."""
    middle = QRect(0, 0, picture.width() // MIDDLE * 2, picture.height() // MIDDLE * 2)
    middle.moveCenter(picture.center())
    return middle


class Ground(QWidget):
    """The ground of something that floats, inside its border, with all that is on it. The
    picture is painted anew with each step of what is dragged over it, and what lies on it
    too, but for this: nothing under it can be seen."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setMouseTracking(True)  # (what it is on follows the pointer)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor(theme_manager.palette["overlay"]))
        painter.end()


class Floating(QFrame):
    """Over the panes of ``page``, with one of them (``follow``) that it is about.
    ``picture_changed()`` is called when the canvas of that has another size, or
    comes and goes."""

    def __init__(self, page):
        super().__init__(page._grid_host)
        self.pane = None
        self._free = None  # where it was dragged to: parts of the room there is for it
        self._held = None  # by the mouse: where, on it
        self._dragged = False
        self.setCursor(Qt.ArrowCursor)
        self.hide()

    def follow(self, pane):
        if pane is self.pane:
            return
        if self.pane is not None and not sip.isdeleted(self.pane.canvas):
            self.pane.canvas.removeEventFilter(self)
        self.pane = pane
        pane.canvas.installEventFilter(self)

    def picture_changed(self):
        pass

    def picture_seen(self):
        """Whether there is a picture, and it is not behind another page."""
        return self.pane.canvas.isVisibleTo(self.parentWidget()) and self.pane.current_image_data is not None

    # --------------------------------------------------------------- places
    def over_canvas(self, box):
        """``box`` on the pane's canvas, in the places of what this is on."""
        return box.translated(self.pane.canvas.mapTo(self.parentWidget(), QPoint(0, 0)))

    def picture_area(self):
        """The picture in the pane, in the places of what this is on."""
        canvas = self.pane.canvas
        area = canvas.rect()
        if self.pane._nav_axes() is not None:
            area = self.pane._region_layer.axes_rect().toAlignedRect() & area
        return self.over_canvas(area) & uncovered(self.parentWidget())

    def kept_in(self, corner, size=None):
        """The upper left ``corner``, or the nearest with all of it in the page, in
        its size or in another ``size``."""
        host, size = uncovered(self.parentWidget()), size or self.size()
        right, foot = host.width() - SPACE_S - size.width(), host.height() - LEAST_FOOT - size.height()
        return QPoint(max(SPACE_S, min(corner.x(), right)), max(SPACE_S, min(corner.y(), foot)))

    def free_place(self):
        """Where it was dragged to, in the page as large as it is now."""
        host, (across, down) = self.parentWidget(), self._free
        return self.kept_in(QPoint(
            round(across * (host.width() - self.width())), round(down * (host.height() - self.height()))
        ))

    def put(self, corner):
        """There, with the canvas painted again as a whole: of a part of it the
        edges would show on a screen with a fractional scale."""
        self.move(corner)
        self.repaint_picture()

    def repaint_picture(self):
        if self.pane is not None and not sip.isdeleted(self.pane.canvas):
            self.pane.canvas.update()
            self.pane.place_notes()  # (what is said on the picture goes out of the way of a tool's card)

    def put_back(self):
        """A double-click on its ground: to where it stands of itself."""

    # --------------------------------------------------------------- events
    def eventFilter(self, _canvas, event):
        if event.type() in (QEvent.Resize, QEvent.Show, QEvent.Hide):
            self.picture_changed()
        return False

    def mousePressEvent(self, event):
        self.raise_()
        if event.button() == Qt.LeftButton:
            self._held, self._dragged = event.pos(), False

    def mouseMoveEvent(self, event):
        if self._held is not None and event.buttons() & Qt.LeftButton:
            self._dragged = True
            self.put(self.kept_in(self.mapToParent(event.pos() - self._held)))

    def mouseReleaseEvent(self, event):
        self._held = None
        if self._dragged:
            self._dragged = False
            self.stay_here()

    def stay_here(self):
        """It is where it is wanted: it goes nowhere of itself any more."""
        host = self.parentWidget()
        self._free = self.x() / max(1, host.width() - self.width()), self.y() / max(1, host.height() - self.height())

    def mouseDoubleClickEvent(self, event):
        self._free = self._held = None
        self.put_back()

    def wheelEvent(self, event):
        event.accept()  # (it zooms no picture under it)

    def hideEvent(self, event):
        super().hideEvent(event)
        self._held = None
        self.repaint_picture()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(theme_manager.palette["line"]), 1))
        painter.setBrush(QColor(theme_manager.palette["overlay"]))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), RADIUS_LG, RADIUS_LG)
        painter.end()
