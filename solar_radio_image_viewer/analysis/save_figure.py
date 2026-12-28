"""
Save figure… for a page of the window Light curves and spectra: what the window of
every figure (dialogs/figure_window.py) asks of its plot.
"""

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from ..dialogs.figure_window import ON_SCREEN, TOO_SMALL, Choices, Subject, lay_out
from ..pipeline.spectra_figures import TEXT
from ..processing.figure_files import INCH, NoRoom, Page
from ..ui.styles import FONT_CAPTION
from .output import SIZE, MapDrawing, draw_figure, named_in

GRID, NAMES = "grid", "names"


class OfPage(Subject):
    """The plot of ``page``, one of the pages. The first time it is as wide as
    a page of a paper, on white: as SolarViewer 1.4 has written every one."""

    setting = "curves_export"
    shows = (
        (GRID, "Grid", "The fine lines behind the curves"),
        (NAMES, "Names of the curves", "Over the plot, or at its right where they are many"),
    )
    auto = "Auto: as wide as on the screen", "Auto: as tall as it is on the screen for its width, on paper three fifths of that"

    def __init__(self, page):
        self._page = page
        self.choices = Choices.last(self.setting, size="page", dark=False, shown={GRID: True, NAMES: True})

    def text_on_screen(self):
        return FONT_CAPTION

    def subject(self):
        return self._page.subject()

    def there(self):
        drawing = self._page.drawing()
        return [] if isinstance(drawing, MapDrawing) else [GRID, *([NAMES] if named_in(drawing) else [])]

    def picture(self):
        return "the map" if isinstance(self._page.drawing(), MapDrawing) else ""

    def no_room(self):
        return "the plot", "Choose a larger size, or smaller text."

    def _inches(self):
        """How large the figure is to be, and whether so tall as somebody chose."""
        (width, height), plot = self.sides(), self._page.plot
        wide = width / INCH or plot.width() / plot.logicalDpiX()
        seen = plot.height() / plot.width() if self.choices.size == ON_SCREEN else SIZE[1] / SIZE[0]
        return wide, height / INCH or wide * seen, bool(height)

    def page_in_steps(self):
        (wide, tall, chosen), dark, scale = self._inches(), self.choices.dark, self.text() / TEXT
        figure = Figure((wide / scale, tall / scale), dpi=300, layout="constrained")
        FigureCanvasAgg(figure)
        draw_figure(figure, self._page.drawing(dark), dark, **self.choices.shown)
        if chosen:  # (whatever it has to say)
            figure.set_figheight(tall / scale)
        yield
        if min(lay_out(figure)) < TOO_SMALL:
            raise NoRoom
        figure.set_layout_engine("none")  # (it is laid out once, for all resolutions)
        return Page(figure, scale, dark, f"{self._page.name}: {self._page.sentence()}")
