"""
A plot of pyqtgraph that is gone along on its one axis, of times or of frequencies, as
every plot of the program is moved (plot_moves.AxisMoves). Its values are fitted to what
is in view.
"""

import pyqtgraph as pg
from PyQt5.QtCore import Qt

from .plot_moves import AxisMoves


class _View(pg.ViewBox):
    """What the mouse does over the plot, or over its axis, is for the plot to say. Over the
    axis of the values it scales these, if the plot lets it."""

    def _of_the_values(self, axis):
        return axis == 1 and self.state["mouseEnabled"][1]

    def wheelEvent(self, ev, axis=None):
        if self._of_the_values(axis):
            super().wheelEvent(ev, axis)
            return
        ev.accept()
        self.plot.turn_wheel(ev)

    def mouseDragEvent(self, ev, axis=None):
        if self._of_the_values(axis):
            super().mouseDragEvent(ev, axis)
            return
        ev.accept()
        self.plot.drag(ev)

    def mouseClickEvent(self, ev):
        ev.accept()
        self.plot.click(ev)


class MovedPlot(pg.PlotWidget):
    """``moves`` moves it. A subclass has ``whole`` and ``view``, and what else they ask of a
    plot; it calls ``moves.follow()`` when it shows something else, and in ``show_part`` it
    marks the part of the axis that a drag is taking."""

    def __init__(self, axes):
        # (their menus would take a tenth of the time a window opens in, and are not wanted)
        view = _View(enableMenu=False)
        view.plot = self
        super().__init__(viewBox=view, enableMenu=False, axisItems=axes)
        self.hideButtons()
        self.moves = AxisMoves(self, self)
        self.moves.listen(self.viewport(), self.ground, lambda x: self._at(self.mapToScene(int(x), 0)))

    def ground(self):
        """The rectangle the curves are on, in this widget's pixels."""
        box = self.getViewBox()
        return self.viewportTransform().mapRect(box.mapRectToScene(box.rect()))  # (its bounding one is a little larger)

    def _at(self, scene_position):
        """Where on the axis a place of the scene is."""
        return float(self.getViewBox().mapSceneToView(scene_position).x())

    def turn_wheel(self, ev):
        self.moves.turn(ev.delta() / 120, self._at(ev.scenePos()))

    def drag(self, ev):
        if ev.isStart():
            self.moves.take(ev.button(), self._at(ev.buttonDownScenePos()))
        self.moves.pull(self._at(ev.scenePos()))
        if ev.isFinish():
            self.moves.let_go()
        self.viewport().setCursor(self._cursor_at(ev.scenePos()))
        self.show_part(self.moves.part)

    def click(self, ev):
        if ev.button() == Qt.RightButton:
            self.moves.menuRequested.emit(self.mapFromScene(ev.scenePos()), self.viewport())
        elif ev.button() == Qt.LeftButton and ev.double():
            self.moves.double_click(self._at(ev.scenePos()), bool(ev.modifiers() & Qt.ShiftModifier))

    def _cursor_at(self, _scene_position):
        """The cursor over a place of the plot."""
        return Qt.ClosedHandCursor if self.moves.pulls else Qt.ArrowCursor

    def show_part(self, part):
        raise NotImplementedError
