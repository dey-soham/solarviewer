"""
What of a dynamic spectrum is in view. It is zoomed and moved as every plot of the program
(ui/plot_moves.py): the wheel, or a pinch, zooms about the pointer, a double-click goes
closer, a drag moves it, and one with the right button takes a box. Over an axis all of
that goes along this axis alone.

pyqtgraph draws and moves it, but it takes no box unless that is all a drag does, and keeps
none of the views gone from.
"""

import pyqtgraph as pg
from PyQt5.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QCursor
from PyQt5.QtWidgets import QGraphicsRectItem

from ..ui.plot_moves import (
    DOUBLE_CLICK_ZOOM,
    KEY_PAN_FRACTION,
    MIN_ZOOM_BOX,
    SETTLE_MS,
    STEP_ZOOM,
    WHEEL_ZOOM,
    Views,
    within,
)


class SpectrumView(pg.ViewBox):
    """A view is ((from, to) along the time, (from, to) along the frequency).

    ``changed`` is sent when another part is in view and stays, or when there is another to go
    back to; ``menuRequested`` for a click with the right button, with its place in the scene."""

    changed = pyqtSignal()
    menuRequested = pyqtSignal(QPointF)

    def __init__(self):
        super().__init__(enableMenu=False)
        self._whole = None  # the view of all that there is
        self._least = 0, 0  # so much is in view at least, along both
        self._views = Views()
        self._seen = None  # what was in view last
        self._drag = None  # while one goes on: whether it has moved the spectrum
        self._box = QGraphicsRectItem()  # that a drag with the right button draws
        self._box.setZValue(60)
        self._box.hide()
        self.addItem(self._box, ignoreBounds=True)
        self._settle = QTimer(self, singleShot=True, interval=SETTLE_MS)
        self._settle.timeout.connect(self.changed)
        self.sigRangeChanged.connect(lambda *_: self._follow())

    def set_whole(self, whole, least):
        """The view of all that there is, and how much is in view at ``least``. If there is something
        else now, all of it is shown."""
        (x0, x1), (y0, y1) = whole
        self._least = least
        self.setLimits(xMin=x0, xMax=x1, yMin=y0, yMax=y1, minXRange=least[0], minYRange=least[1])
        if whole != self._whole:
            self._whole = whole
            self._show(whole)
            self._views.clear()
            self._seen = self._now()
            self._come_to_rest()

    def set_ink(self, colour):
        """Of the box: one to be seen on the spectrum."""
        ground = QColor(colour)
        ground.setAlphaF(0.25)
        self._box.setPen(pg.mkPen(colour, width=1))
        self._box.setBrush(pg.mkBrush(ground))

    # -------------------------------------------------------- what is in view
    def _now(self):
        return tuple((float(low), float(high)) for low, high in self.viewRange())

    def _place(self, at):
        """(along the time, along the frequency) of the place ``at`` of the scene."""
        point = self.mapSceneToView(at)
        return point.x(), point.y()

    def _show(self, view):
        self.setRange(xRange=view[0], yRange=view[1], padding=0)

    def _go(self, view):
        """Show that part, which is a step of its own."""
        self._settle.stop()
        self._show(view)
        self._come_to_rest()

    def _follow(self):
        """Another part is in view, whoever has chosen it: what was there before can be gone
        back to. A turn of the wheel is one step, and so is a drag."""
        now = self._now()
        if self._whole is None or now == self._seen:
            return
        if self._seen is not None and not self._settle.isActive() and not self._drag:
            self._views.leave(self._seen)
        if self._drag is not None:
            self._drag = True
        self._seen = now
        self._settle.start()

    def _come_to_rest(self):
        self._settle.stop()
        self.changed.emit()

    def is_whole(self):
        return self._whole is None or all(
            abs(end - last) <= 1e-9 * abs(side[1] - side[0])
            for now, side in zip(self._now(), self._whole) for end, last in zip(now, side)
        )

    def has_before(self):
        return self._views.has_before(self._seen)

    def has_after(self):
        return self._views.has_after(self._seen)

    # -------------------------------------------------------- the ways to move
    def show_whole(self):
        if not self.is_whole():
            self._go(self._whole)

    def go_back(self):
        """To the view before."""
        self._go_to(self._views.back(self._seen))

    def go_forward(self):
        """To the one that was gone back from."""
        self._go_to(self._views.forward(self._seen))

    def _go_to(self, view):
        if view is not None:
            self._seen = None  # (that one is not left for another: it is kept already)
            self._go(view)

    def zoom_in(self):
        self._go(self._zoomed(1 / STEP_ZOOM, self._pointed_at()))

    def zoom_out(self):
        self._go(self._zoomed(STEP_ZOOM, self._pointed_at()))

    def go_closer(self, at, farther=False):
        """About the place ``at`` of the scene."""
        self._go(self._zoomed(DOUBLE_CLICK_ZOOM if farther else 1 / DOUBLE_CLICK_ZOOM, self._place(at)))

    def move(self, *steps):
        """Along both axes by so many tenths of what is in view."""
        self._go(tuple(
            within(whole, tuple(end + KEY_PAN_FRACTION * step * (now[1] - now[0]) for end in now), least)
            for whole, now, step, least in zip(self._whole, self._now(), steps, self._least)
        ))

    def _zoomed(self, factor, about=None, axis=None):
        """The view with ``factor`` times as much of the spectrum, or of what goes along
        ``axis``, and the place ``about`` where it is (None: the middle)."""
        view = list(self._now())
        for number, (low, high) in enumerate(view):
            if axis in (None, number):
                middle, least = (low + high) / 2 if about is None else about[number], self._least[number]
                by = max(factor, min(1, least / (high - low)))
                view[number] = within(self._whole[number], tuple(middle + (end - middle) * by for end in (low, high)), least)
        return tuple(view)

    def _pointed_at(self):
        """The place under the pointer, None if that is not over the spectrum."""
        widget = self.getViewWidget()
        at = widget.mapToScene(widget.mapFromGlobal(QCursor.pos()))
        return self._place(at) if widget.underMouse() and self.sceneBoundingRect().contains(at) else None

    # -------------------------------------------------------- the mouse
    def wheelEvent(self, ev, axis=None):
        ev.accept()
        if self._whole is not None and self._drag is None:
            self._show(self._zoomed(WHEEL_ZOOM ** (-ev.delta() / 120), self._place(ev.scenePos()), axis))

    def pinch(self, factor, at):
        """Two fingers on a touchpad, about the place ``at`` of the scene."""
        if self._whole is not None and self._drag is None and self.sceneBoundingRect().contains(at):
            self._show(self._zoomed(factor, self._place(at)))

    def mouseClickEvent(self, ev):
        if ev.button() == Qt.RightButton:
            ev.accept()
            self.menuRequested.emit(ev.scenePos())

    def mouseDragEvent(self, ev, axis=None):
        ev.accept()
        port, box = self.getViewWidget().viewport(), ev.button() == Qt.RightButton
        if ev.isStart() and self._whole is not None:
            self._settle.stop()
            self._drag = False
            if not box:
                port.setCursor(Qt.ClosedHandCursor)
        if self._drag is None:
            return  # (it was given up)
        part = self._in_box(ev, axis) if box else None
        if not box:
            super().mouseDragEvent(ev, axis)
        elif part is not None:
            (x0, x1), (y0, y1) = part
            self._box.setRect(QRectF(x0, y0, x1 - x0, y1 - y0))
        self._box.setVisible(part is not None)
        if ev.isFinish():
            self.cancel()
            if part is not None:
                self._go(tuple(within(*side) for side in zip(self._whole, part, self._least)))

    def _in_box(self, ev, axis):
        """The view of what is in the box drawn. Along an axis that this hardly goes along, or if it was
        drawn over the other one, that is all that is in view already; None if it is that along both."""
        begun = ev.buttonDownScenePos(Qt.RightButton)
        ends, way = (self._place(begun), self._place(ev.scenePos())), ev.scenePos() - begun
        view, goes = list(self._now()), False
        for number, pixels in enumerate((way.x(), way.y())):
            if abs(pixels) >= MIN_ZOOM_BOX and axis != 1 - number:
                low, high = view[number]
                view[number] = tuple(sorted(min(max(end[number], low), high) for end in ends))
                goes = True
        return tuple(view) if goes else None

    def cancel(self):
        """The drag is over, or given up; True if there was one."""
        there, self._drag = self._drag is not None, None
        if there:
            self._box.hide()
            self.getViewWidget().viewport().unsetCursor()
            self._come_to_rest()
        return there

    def of_the_viewport(self, event):
        """What the scene does not tell of, among the events of the widget it is in: a pinch, and
        the key for the menu. Whether it was one of them."""
        widget = self.getViewWidget()
        if event.type() == QEvent.NativeGesture and event.gestureType() == Qt.ZoomNativeGesture:
            self.pinch(1 / max(0.1, 1 + event.value()), widget.mapToScene(event.pos()))
            return True
        if event.type() == QEvent.ContextMenu and event.reason() == event.Keyboard:
            self.menuRequested.emit(widget.mapToScene(event.pos()))
            return True
        return False
