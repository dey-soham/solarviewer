"""
What the window Light curves (``analysis/``) shows on the image of a pane.
"""

from PyQt5.QtCore import QEvent, QRect, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPen

from ..ui.styles import RADIUS_LG, SPACE_M, SPACE_S, theme_manager
from .roi_stats import CanvasOverlay, RegionMode

REGION_HINT = "Drag a box over the source, wide enough for all the places it goes to"


class SeriesLayer(CanvasOverlay):
    """A layer over the image of ``pane``, till it is taken off. A figure of
    the pane has none over it: ``draw_in(drawing, ax)`` draws the same on the
    axes ``ax`` of one, where ``drawing`` stands in for the pane."""

    ended = pyqtSignal()  # what the user was to draw on the image is there, or given up
    hint = ""  # what to do now, while it waits for something: the tool's line (core/tool_card.py)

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

    def says_the_hint(self):
        """Whether ``hint`` can be read over the picture."""
        return False

    def _hint_in_lines(self):
        """What the mouse and the keys do now, parts with " · " between them, in
        one line or two, with the size of the box round them. An image too small
        for them has none over it (None): the foot of the window says it."""
        metrics, clip, parts = self.fontMetrics(), self.axes_rect(), self.hint.split(" · ")
        half = (len(parts) + 1) // 2
        for words in (self.hint, " · ".join(parts[:half]) + "\n" + " · ".join(parts[half:]), "\n".join(parts[:half])):
            took = metrics.boundingRect(QRect(0, 0, 0, 0), Qt.AlignHCenter, words)
            width, height = took.width() + 2 * SPACE_M, took.height() + 2 * SPACE_S
            if width <= clip.width() - 2 * SPACE_S:
                return words, width, height
        return None

    def _paint_hint(self, painter):
        """At the top of the image, as the card of a tool (core/tool_card.py)."""
        laid_out = self._hint_in_lines()
        if laid_out is None:
            return
        words, width, height = laid_out
        palette, clip = theme_manager.palette, self.axes_rect()
        left, top = round(clip.center().x() - width / 2), round(clip.top()) + SPACE_M
        box = QRectF(left + 0.5, top + 0.5, width - 1, height - 1)
        painter.setPen(QPen(QColor(palette["line"]), 1))
        painter.setBrush(QColor(palette["overlay"]))
        painter.drawRoundedRect(box, RADIUS_LG, RADIUS_LG)
        painter.setPen(QColor(palette["text"]))
        inside = QRect(left + SPACE_M, top + SPACE_S, width - 2 * SPACE_M, height - 2 * SPACE_S)
        painter.drawText(inside, Qt.AlignHCenter, words)


class RegionWanted(SeriesLayer):
    """Asks for a region: the next drag on the image draws it, with the pane's
    own Rectangle tool; the one there was is back then. ``ended`` when it is
    there, or when the user takes another tool or presses Esc."""

    hint = REGION_HINT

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
