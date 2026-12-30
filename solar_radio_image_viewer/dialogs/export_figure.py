"""
Save figure… for images: how the figure of one, of all the images of a page, or of
those chosen among all is to look in a file. The window is that of any figure
(dialogs/figure_window.py); what only images have to be asked is here, and of images
that were chosen in dialogs/export_selection.py.
"""

from dataclasses import dataclass, field

from PyQt5.QtWidgets import QCheckBox

from ..core.exports import facts_of
from ..core.figure_page import page_in_steps
from ..core.pane_figure import Shown, there_is
from ..processing.figure_words import told_apart
from ..ui.saving import times_between
from ..ui.widgets import as_typed
from . import figure_window
from .figure_window import FigureWindow, Form, Subject, one_of

SETTING = "figure_export"

SHOWN = (
    ("title", "Title", "The time of the image, what took it and its frequency"),
    ("axes", "Axes", "The coordinates round the image: ticks, numbers and names"),
    ("colorbar", "Colorbar", "The colours' values, beside the image; of a composite its key"),
    ("beam", "Beam", "The beam in the corner of the image"),
    (
        "overlays",
        "Overlays",
        "All that is over the image on the screen: grids, the solar disk, contours, the scale bar,\n"
        "annotations and measured lines",
    ),
    ("regions", "Regions", "The regions drawn, with their names if they have them on the image"),
)

# How all the images of a page stand in the figure
AS_THERE, IN_A_ROW, IN_A_COLUMN = "page", "row", "column"
CHOSEN = "chosen"  # what it is of: the images chosen among all


@dataclass
class Choices(figure_window.Choices):
    """What was chosen in the window; kept for the next time."""

    alone: bool = False  # of a page with several images only that of the picture chosen
    panels: str = AS_THERE  # of a whole page
    letters: bool = True
    times: bool = True  # in the images of a selection
    shown: dict = field(default_factory=lambda: Shown()._asdict())


class OfImages(Subject):
    """Those that ``panes()`` gives. ``pane`` is the first whose image is in the
    figure, and ``form`` has the settings that only this has."""

    setting, shows = SETTING, SHOWN
    sharp = "text, lines and image"
    auto = "Automatic: the image is as large as on the screen", "Automatic: as tall as the image needs"
    pane = form = None

    def panes(self):
        """The panes to draw: pane -> (row, column)."""
        raise NotImplementedError

    def words(self):
        """The Words of the page, None where the panes have their titles."""
        return None

    def says(self):
        """What is set in ``form``, in a few words; None while there is nothing to set."""
        return None

    def text_on_screen(self):
        return self.pane.plot_settings["axis_label_fontsize"]

    def page_in_steps(self):
        shown, letters = Shown(**self.choices.shown), self.choices.letters
        return page_in_steps(self.panes(), self.text(), *self.sides(), self.choices.dark, shown, letters, words=self.words())

    def there(self):
        seen = [there_is(pane) for pane in self.panes()]
        return [key for key, _name, _tip in self.shows if any(getattr(one, key) for one in seen)]

    def picture(self):
        return "the composite's picture" if any(pane.painted_composite() is not None for pane in self.panes()) else ""

    def no_pixels(self, kind):
        return f"{super().no_pixels(kind)} but the image's own"


class OfPage(OfImages):
    """The image of ``pane``, or those of all the panes of its page: ``places``
    are those that have one, pane -> (row, column)."""

    def __init__(self, pane, places):
        self.pane, self.places = pane, places
        self.choices = Choices.last(self.setting)
        # (while one picture has the room of all, that is what one sees, and what is proposed)
        self._one_seen = pane.page.enlarged is not None
        self._alone = self._one_seen or self.choices.alone

    def several(self):
        return len(self.places) > 1 and not self._alone

    def take(self, alone):
        """It is of one picture, or of the whole page: kept for a page that is seen whole."""
        self._alone = alone
        if not self._one_seen:
            self.choices.alone = alone

    def panes(self):
        if not self.several():
            return {self.pane: (0, 0)}
        if self.choices.panels == AS_THERE:
            return self.places
        in_order = sorted(self.places, key=self.places.get)
        return {pane: (0, at) if self.choices.panels == IN_A_ROW else (at, 0) for at, pane in enumerate(in_order)}

    def subject(self):
        """What the window works on, in one line."""
        facts = [facts_of(pane) for pane in self.panes()]
        if len(facts) == 1:
            return " · ".join(facts[0])
        said, ends = told_apart(facts).title, times_between(facts)
        if ends:  # (the figure has them at its images)
            said = " · ".join(filter(None, [ends, *(fact for fact in said.split(" · ") if not fact.endswith(" UTC"))]))
        return " · ".join(filter(None, [f"{len(facts)} images", said]))

    def make_form(self, choose):
        """Its own settings; ``choose(name, value)`` takes one of the choices."""
        self.form = form = Form()
        row, self.panels_buttons = one_of(
            (
                (AS_THERE, "As they are", "The images as they stand on the page"),
                (IN_A_ROW, "Side by side", "One row"),
                (IN_A_COLUMN, "Stacked", "One below the other"),
            ),
            self.choices.panels,
            lambda panels: choose("panels", panels),
        )
        self.letters_box = QCheckBox("Letters (a), (b)…")
        self.letters_box.setToolTip("In the corner of each image, for the caption to name them by")
        self.letters_box.setChecked(self.choices.letters)
        self.letters_box.toggled.connect(lambda on: choose("letters", on))
        form.rows.add("Images", row, wide=True)
        form.rows.add("Corners", self.letters_box)
        return form

    def says(self):
        if not self.several():
            return None
        how = {IN_A_ROW: "side by side", IN_A_COLUMN: "stacked"}.get(self.choices.panels, "as they are")
        return how + (", letters" if self.choices.letters else "")

    def no_room(self):
        what, instead = super().no_room()
        if self.several() and self.choices.panels != AS_THERE:
            instead = "Choose a larger size, smaller text, or the images as they are."
        return what, instead


class ExportFigureDialog(FigureWindow):
    """Choose how the figure of ``pane`` is to look, and save or copy it.

    ``places`` are the panes of its page that have an image, as
    figure_page.draw_page takes them, and ``chosen`` the images chosen among all
    of the folder (an export_selection.OfChosen), if some are."""

    def __init__(self, parent, pane, places, save, chosen=None):
        # (before the window makes its settings: some are these images' own)
        self.of_page, self.of_chosen = OfPage(pane, places) if places else None, chosen
        super().__init__(parent, chosen or self.of_page, save)
        said, why = chosen.cannot_be_shown() if chosen is not None else ("", "")
        if said:
            self.banner.say(said)
            self.banner.text.setToolTip(as_typed(why))

    @property
    def pane(self):
        return self.of.pane

    def panes(self):
        """The panes to draw: pane -> (row, column)."""
        return self.of.panes()

    def _add_settings(self):
        self._add_what()
        super()._add_settings()
        self.panels = self.add_block("Panels", "panels")
        for of in filter(None, (self.of_page, self.of_chosen)):
            self.panels.body.addWidget(of.make_form(self._choose_of_panels))

    def _add_what(self):
        options = []
        if self.of_page is not None:
            options.append((False, "This image", "The image of the picture that is chosen"))
            count = len(self.of_page.places)
            if count > 1:
                every = "Both pictures" if count == 2 else f"All {count} pictures"
                options.append((True, every, "The images of the page as one figure"))
        if self.of_chosen is not None:
            count = len(self.of_chosen.images)
            options.append((CHOSEN, f"{count} chosen", f"The {count} images chosen among all images"))
        if len(options) > 1:
            row, self.what_buttons = one_of(options, self._what(), self._choose_what)
            self.add_row("What", row, wide=True)

    def _what(self):
        return CHOSEN if self.of is self.of_chosen else self.of.several()

    def _choose_what(self, what):
        self.of = self.of_chosen if what is CHOSEN else self.of_page
        if what is not CHOSEN:
            self.of_page.take(alone=not what)
        self._show_choices()
        self._draw_page_soon()

    def _choose_of_panels(self, name=None, value=None):
        """Another choice among those that the images themselves offer."""
        if name is not None:
            setattr(self.choices, name, value)
        self._follow_subject()
        self._draw_page_soon()

    def _follow_subject(self):
        """The block of the panels is of what the figure is of now."""
        super()._follow_subject()
        says = self.of.says()
        self.panels.setVisible(says is not None)
        self.panels.set_aside(says or "")
        for of in filter(None, (self.of_page, self.of_chosen)):
            of.form.setVisible(of is self.of)
