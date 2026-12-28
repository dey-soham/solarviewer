"""
Save figure… of the dynamic spectrum viewer, of its comparison and of its profiles:
what the window of every figure (dialogs/figure_window.py) asks of them.
"""

from ..dialogs.figure_window import ON_SCREEN, Drawn
from .spectra_figures import draw_pair, draw_spectrum
from .spectra_profile import draw_profile

COLORBAR = ("colorbar", "Colorbar", "What the colours stand for")


class OfSpectrum(Drawn):
    """The spectrum in view, as spectra_figures.draw_spectrum has it; ``drift`` and
    ``tint`` only if they are to be seen in the viewer."""

    setting, called = "spectrum_export", "the spectrum"
    shows = (
        COLORBAR,
        ("drift", "Drift line", "The line that was measured with Drift"),
        ("tint", "Flagged as interference", "Tinted, as in the viewer"),
    )

    def __init__(self, plot, what, title, picture, parts, limits, name, drift=None, tint=()):
        super().__init__(plot, what, title)
        self._drawing, self._drift, self._tint = (picture, parts, limits, name), drift, tint

    def draw(self, figure, dark, colorbar, drift, tint):
        draw_spectrum(
            figure, *self._drawing, self._drift if drift else None, self._tint if tint else (), colorbar=colorbar, dark=dark
        )

    def there(self):
        return ["colorbar", *(["drift"] if self._drift else []), *(["tint"] if self._tint else [])]

    def picture(self):
        return self.called


class OfComparison(Drawn):
    """The two spectra of a comparison, as spectra_figures.draw_pair has them, with what
    is changed of them on the screen (plot_moves.PlotMoves.repeat_on). There is no room
    for both of them in one column of a paper."""

    setting, called = "spectrum_comparison_export", "the spectra"
    sizes, shape = ("page", "slide", ON_SCREEN), (12, 5)
    shows = (("titles", "Titles", "Which of them is which, over them"), COLORBAR)

    def __init__(self, plot, what, title, picture, pair, change):
        super().__init__(plot, what, title)
        self._drawing, self._change = (picture, pair), change

    def draw(self, figure, dark, **shown):
        draw_pair(figure, *self._drawing, dark=dark, change=self._change, **shown)

    def picture(self):
        return self.called


class OfProfile(Drawn):
    """A light curve or a spectrum, over the ``view`` of its axis (from, to)."""

    setting, called, shape = "spectrum_profile_export", "the curve", (8, 4.5)
    shows = (
        ("title", "Title", "Where in the spectrum it was taken, over the curve"),
        ("grid", "Grid", "The fine lines behind the curve"),
    )

    def __init__(self, plot, profile, view):
        super().__init__(plot, f"{profile.source} · {profile.title}", " · ".join(filter(None, (profile.title, profile.source))))
        self._drawing = profile, view

    def draw(self, figure, dark, **shown):
        draw_profile(figure, *self._drawing, dark=dark, **shown)
