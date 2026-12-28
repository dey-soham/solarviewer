"""
Save figure… of the profile of a cut and of the histogram of a region: what the window of
every figure (dialogs/figure_window.py) asks of them.
"""

from ..dialogs.figure_window import Drawn
from .profile_plot import draw_profile, limits


class _OnPicture(Drawn):
    """Something of an image, with a title that says of which, and where on it."""

    shape, drawn_text = (8, 5), 12
    shows = (
        ("title", "Title", "Of which image it is, and where on it, over the plot"),
        ("grid", "Grid", "The fine lines behind the plot"),
        ("legend", "Names of the lines", "And what they come to"),
    )
    lines = True  # whether there are some with names

    def there(self):
        return [key for key in super().there() if key != "legend" or self.lines]


class OfCut(_OnPicture):
    """The ``profile`` of a cut with what was ``found`` on it, over one that is ``kept`` (or
    None), for the part of the cut in ``view``."""

    setting, called = "profile_export", "the curve"

    def __init__(self, plot, what, profile, found, kept, view):
        super().__init__(plot, what, profile.title)
        self._drawing = profile, found, kept, view
        low, high = limits(profile, found, kept, view)
        self.lines = found.gaussian is not None or kept is not None or found.peak is not None and low < found.peak[0] < high

    def draw(self, figure, dark, **shown):
        draw_profile(figure, *self._drawing, dark=dark, **shown)


class OfHistogram(_OnPicture):
    """The ``bars`` of a ``histogram``, and in ``drawn`` how it is drawn: the rest of what
    Histogram.draw takes."""

    setting, called = "histogram_export", "the bars"

    def __init__(self, plot, what, histogram, bars, drawn):
        super().__init__(plot, what, histogram.title)
        self._histogram, self._bars, self._drawn = histogram, bars, drawn
        marks = histogram.marks_over(bars) if drawn.get("marked") else ()
        self.lines = bool(marks) or any(curve.x is not None for curve in drawn.get("curves", ()))

    def draw(self, figure, dark, **shown):
        self._histogram.draw(figure, self._bars, dark=dark, **self._drawn, **shown)
