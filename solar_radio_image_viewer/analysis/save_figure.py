"""
Save figure… for a page of the window Light curves and spectra: what the window of
every figure (dialogs/figure_window.py) asks of its plot.
"""

from ..dialogs.figure_window import Drawn
from .output import SIZE, MapDrawing, draw_figure, named_in

GRID, NAMES = "grid", "names"


class OfPage(Drawn):
    """The plot of ``page``, one of the pages, as it is at the time: images may still be
    measured while the window is open."""

    setting, shape = "curves_export", SIZE
    shows = (
        (GRID, "Grid", "The fine lines behind the curves"),
        (NAMES, "Names of the curves", "Over the plot, or at its right where they are many"),
    )

    def __init__(self, page):
        super().__init__(page.plot)
        self._page = page

    def draw(self, figure, dark, **shown):
        draw_figure(figure, self._page.drawing(dark), dark, grows=not self.sides()[1], **shown)

    def no_room(self):
        what, instead = super().no_room()
        names = NAMES in self.there() and self.choices.shown[NAMES]
        return what, "Choose a larger size, smaller text, or leave out the names of the curves." if names else instead

    def title(self):
        return f"{self._page.name}: {self._page.sentence()}"

    def subject(self):
        return self._page.subject()

    def there(self):
        drawing = self._page.drawing()
        return [] if isinstance(drawing, MapDrawing) else [GRID, *([NAMES] if named_in(drawing) else [])]

    def picture(self):
        return "the map" if isinstance(self._page.drawing(), MapDrawing) else ""
