"""
Save figure… of a burst as one station of e-CALLISTO saw it: what the window of every figure
(dialogs/figure_window.py) asks of it.
"""

from ..dialogs.figure_window import Drawn


class OfStation(Drawn):
    """The ``spectrum``, a callisto_view.StationPlot, that is in the ``view``."""

    setting, called = "station_export", "the spectrum"
    shape, drawn_text = (11, 5), 12
    shows = (("title", "Title", "The station, and what the colours stand for, over the plot"),)

    def __init__(self, view, what, spectrum):
        super().__init__(view, what, spectrum.title)
        self._spectrum = spectrum

    def draw(self, figure, dark, **shown):
        self._spectrum.draw(figure, **shown)

    def picture(self):
        return self.called
