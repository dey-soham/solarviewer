"""
What the Time series window (``analysis/``) shows on the image of a pane.
"""

from .roi_stats import CanvasOverlay


class SeriesLayer(CanvasOverlay):
    """A layer over the image of ``pane``, till it is taken off. A figure of
    the pane has none over it: ``draw_in(drawing, ax)`` draws the same on the
    axes ``ax`` of one, where ``drawing`` stands in for the pane."""

    def __init__(self, pane):
        super().__init__(pane)
        self.pane = pane
        pane.series_layers = (*pane.series_layers, self)

    def take_off(self):
        self.pane.series_layers = tuple(layer for layer in self.pane.series_layers if layer is not self)
        self.hide()
        self.deleteLater()

    def is_figure(self, drawing):
        """Whether what is drawn is a figure, not the pane on screen."""
        return drawing.canvas is not self.pane.canvas

    def draw_in(self, drawing, ax):
        """Draw it on ``ax``, if ``is_figure(drawing)``."""
