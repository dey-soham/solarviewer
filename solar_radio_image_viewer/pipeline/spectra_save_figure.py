"""
Save figure… of the dynamic spectrum viewer, of its comparison and of its profiles:
what the window of every figure (dialogs/figure_window.py) asks of them.
"""

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from ..dialogs.figure_window import ON_SCREEN, TOO_SMALL, Choices, Subject, lay_out
from ..processing.figure_files import INCH, NoRoom, Page
from ..ui.styles import FONT_CAPTION
from .spectra_figures import TEXT, draw_pair, draw_spectrum
from .spectra_profile import draw_profile

COLORBAR = ("colorbar", "Colorbar", "What the colours stand for")


class _Drawn(Subject):
    """A drawing that the widget ``plot`` shows on the screen, which ``draw(figure,
    dark=..., **shown)`` puts on an empty figure. ``what`` names it in the window
    and ``title`` in the file. The first time it is on white and as wide as a page
    of a paper, with the ``shape`` (width, height) that all of them have had."""

    shape = 9, 5
    auto = "Auto: as wide as on the screen", "Auto: as on the screen, or on paper as tall as suits its width"

    def __init__(self, what, title, plot, draw):
        self._what, self._title, self._plot, self._draw = what, title, plot, draw
        shown = {key: True for key, _name, _tip in self.shows}
        self.choices = Choices.last(self.setting, size="page", dark=False, shown=shown)

    def text_on_screen(self):
        return FONT_CAPTION

    def subject(self):
        return self._what

    def page_in_steps(self):
        (width, height), dark, scale = self.sides(), self.choices.dark, self.text() / TEXT
        wide = width / INCH or self._plot.width() / self._plot.logicalDpiX()
        on_screen = self.choices.size == ON_SCREEN
        across, up = (self._plot.width(), self._plot.height()) if on_screen else self.shape
        figure = Figure((wide / scale, (height / INCH or wide * up / across) / scale), dpi=300, layout="constrained")
        FigureCanvasAgg(figure)
        self._draw(figure, dark=dark, **self.choices.shown)
        yield
        if min(lay_out(figure)) < TOO_SMALL:
            raise NoRoom
        figure.set_layout_engine("none")  # (it is laid out once, for all resolutions)
        return Page(figure, scale, dark, self._title)


class OfSpectrum(_Drawn):
    """The spectrum in view, as spectra_figures.draw_spectrum has it; ``drift`` and
    ``tint`` only if they are to be seen in the viewer."""

    setting = "spectrum_export"
    shows = (
        COLORBAR,
        ("drift", "Drift line", "The line that was measured with Drift"),
        ("tint", "Flagged as interference", "Tinted, as in the viewer"),
    )

    def __init__(self, what, title, plot, picture, parts, limits, name, drift=None, tint=()):
        def draw(figure, **shown):
            shown["drift"], shown["tint"] = drift if shown["drift"] else None, tint if shown["tint"] else ()
            draw_spectrum(figure, picture, parts, limits, name, **shown)

        super().__init__(what, title, plot, draw)
        self._there = ["colorbar", *(["drift"] if drift else []), *(["tint"] if tint else [])]

    def there(self):
        return self._there

    def picture(self):
        return "the spectrum"

    def no_room(self):
        return "the spectrum", super().no_room()[1]


class OfComparison(_Drawn):
    """The two spectra of a comparison, as spectra_figures.draw_pair has them; there
    is no room for both of them in one column of a paper."""

    setting, sizes, shape = "spectrum_comparison_export", ("page", "slide", ON_SCREEN), (12, 5)
    shows = (("titles", "Titles", "Which of them is which, over them"), COLORBAR)

    def __init__(self, what, title, plot, picture, pair):
        super().__init__(what, title, plot, lambda figure, **shown: draw_pair(figure, picture, pair, **shown))

    def picture(self):
        return "the spectra"

    def no_room(self):
        return "the spectra", super().no_room()[1]


class OfProfile(_Drawn):
    """A light curve or a spectrum, over the ``view`` of its axis (from, to)."""

    setting, shape = "spectrum_profile_export", (8, 4.5)
    shows = (
        ("title", "Title", "Where in the spectrum it was taken, over the curve"),
        ("grid", "Grid", "The fine lines behind the curve"),
    )

    def __init__(self, plot, profile, view):
        super().__init__(
            f"{profile.source} · {profile.title}", f"{profile.title} · {profile.source}" if profile.source else profile.title,
            plot, lambda figure, **shown: draw_profile(figure, profile, view, **shown),
        )

    def no_room(self):
        return "the curve", super().no_room()[1]
