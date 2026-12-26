"""
What the Time series window (``analysis/``) shows on the image of a pane.
"""

from PyQt5.QtCore import QEvent, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen

from ..ui.styles import RADIUS, SPACE_S, theme_manager
from .roi_stats import CanvasOverlay, RegionMode

REGION_HINT = "Drag a box over the source, wide enough for all the places it goes to · Esc gives up"


class SeriesLayer(CanvasOverlay):
    """A layer over the image of ``pane``, till it is taken off. A figure of
    the pane has none over it: ``draw_in(drawing, ax)`` draws the same on the
    axes ``ax`` of one, where ``drawing`` stands in for the pane."""

    ended = pyqtSignal()  # what the user was to draw on the image is there, or given up

    def __init__(self, pane):
        super().__init__(pane)
        self.pane = pane
        pane.series_layers = (*pane.series_layers, self)

    def take_off(self):
        self.pane.series_layers = tuple(layer for layer in self.pane.series_layers if layer is not self)
        self.hide()
        self.deleteLater()

    def shows(self):
        """Whether it has something on the image."""
        return False

    def is_figure(self, drawing):
        """Whether what is drawn is a figure, not the pane on screen."""
        return drawing.canvas is not self.pane.canvas

    def draw_in(self, drawing, ax):
        """Draw it on ``ax``, if ``is_figure(drawing)`` and it ``shows()`` any."""

    def _paint_hint(self, painter, hint):
        """What the mouse and the keys do now, at the top of the image: parts
        with " · " between them."""
        metrics, palette, clip = painter.fontMetrics(), theme_manager.palette, self.axes_rect()
        parts, lines = hint.split(" · "), [hint]
        if metrics.horizontalAdvance(hint) + 4 * SPACE_S > clip.width():
            lines = [" · ".join(parts[: len(parts) // 2]), " · ".join(parts[len(parts) // 2 :])]
        width = min(max(map(metrics.horizontalAdvance, lines)) + 2 * SPACE_S, clip.width() - 2 * SPACE_S)
        box = QRectF(0, clip.top() + SPACE_S, width, metrics.height() * len(lines) + SPACE_S)
        box.moveLeft(clip.center().x() - width / 2)
        painter.setPen(QPen(QColor(palette["border_light"]), 1))
        painter.setBrush(QColor(palette["surface_elevated"]))
        painter.drawRoundedRect(box, RADIUS, RADIUS)
        painter.setPen(QColor(palette["text"]))
        painter.drawText(box, Qt.AlignCenter, "\n".join(lines))


class RegionWanted(SeriesLayer):
    """Asks for a region: the next drag on the image draws it, with the pane's
    own Rectangle tool; the one there was is back then. ``ended`` when it is
    there, or when the user takes another tool or presses Esc."""

    def __init__(self, pane):
        super().__init__(pane)
        self._before, self._tool = {region.key for region in pane.regions}, pane.region_mode
        pane.set_region_mode(RegionMode.RECTANGLE)
        pane.canvas.setFocus()
        self._signals = pane.content_changed, pane.rect_action.toggled
        for signal in self._signals:
            signal.connect(self._look, Qt.QueuedConnection)  # (once the pane is done with the mouse)
        self.refresh()

    @property
    def _drawn(self):
        """Whether there is another region than those before."""
        return any(region.key not in self._before for region in self.pane.regions)

    def _look(self, *_):
        if self._signals and (self._drawn or not self.pane.rect_action.isChecked()):
            self.ended.emit()
            self.take_off()

    def take_off(self):
        for signal in self._signals:
            signal.disconnect(self._look)
        self._signals, pane = (), self.pane
        super().take_off()
        if pane.rect_action.isChecked():
            # (the next drag draws no other. Last: it lets other events in, and those delete this one)
            pane.set_region_mode(self._tool)

    def eventFilter(self, watched, event):
        super().eventFilter(watched, event)
        if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape and not self.isHidden():
            self.ended.emit()
            self.take_off()
            return True
        return False

    def paintEvent(self, _event):
        if self.pane._nav_axes() is not None:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing)
            self._paint_hint(painter, REGION_HINT)
            painter.end()
