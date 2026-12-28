"""
What Save figure… (dialogs/export_figure.py) asks of images that were chosen
among all of the folder: a page of up to 24 that are open in no pane, one after
the other or as a table of times and frequencies.
"""

from PyQt5.QtWidgets import QCheckBox, QHBoxLayout, QSpinBox

from ..core.figure_page import Words, columns_for
from ..processing.figure_files import INCH
from ..processing.figure_words import by_row_and_column, told_apart
from ..utils.words import counted
from .export_figure import Choices, OfImages
from .figure_window import CARDS, ON_SCREEN, Form, one_of

SETTING = "figure_export_selection"
FULL = 2 / 3  # images that fill so much of a table are laid out as one at first
NAMED = 12  # images left out, in the tip that says why


class OfChosen(OfImages):
    """``images`` (each an unopened.Unopened) chosen among all. ``cells`` are
    their places (row, column) where the overview has them in a table of
    frequencies and times, and ``left_out`` those that cannot be shown (each an
    opened_image.Opened)."""

    setting = SETTING
    # (so many images are not on the screen in any size a page could have)
    sizes = tuple(size for size in CARDS if size != ON_SCREEN)

    def __init__(self, images, cells, left_out):
        self.images, self.cells, self.left_out = images, cells, left_out
        self.pane = images[0]
        self.choices = Choices.last(self.setting, size="page", dark=False, kind="PDF")
        self._facts = [image.facts() for image in images]
        rows, columns = (len({cell[at] for cell in cells}) for at in (0, 1))
        self._table = rows > 1 and columns > 1
        self.by_frequency = self._table and len(images) >= FULL * rows * columns

    def subject(self):
        return " · ".join(filter(None, [f"{len(self.images)} images", told_apart(self._facts).title]))

    def cannot_be_shown(self):
        """What to say of those left out, "" if none are, and why each is."""
        if not self.left_out:
            return "", ""
        reasons = [f"{one.path.rstrip('/').rsplit('/', 1)[-1]}: {one.left_out}" for one in self.left_out[:NAMED]]
        count = len(self.left_out)
        said = f"{count} of the images chosen cannot be shown" if count > 1 else "One of the images chosen cannot be shown"
        return f"{said}. {reasons[0]}", "\n".join(reasons + (["…"] if count > NAMED else []))

    # ------------------------------------------------------------ the choices
    def make_form(self, choose):
        """Its own settings; ``choose(name, value)`` takes one of the choices."""
        self.form = form = Form()
        if self._table:

            def choose_way(by_frequency):
                self.by_frequency = by_frequency
                self._offer_ways()
                choose()

            row, self.way_buttons = one_of(
                (
                    (False, "One by one", "In the order they have in All images"),
                    (True, "By time and frequency", "A row for each frequency, a column for each time, as in All images"),
                ),
                self.by_frequency,
                choose_way,
            )
            form.rows.add("Images", row, wide=True)
        self.columns_spin = ColumnsSpinBox(self.columns, len(self.images))
        self.columns_spin.valueChanged.connect(lambda _columns: choose())
        form.rows.add("Columns", self.columns_spin)
        corners = QHBoxLayout()
        self.times_box, self.letters_box = QCheckBox("Times"), QCheckBox("(a), (b)…")
        for box, name in ((self.times_box, "times"), (self.letters_box, "letters")):
            box.setChecked(getattr(self.choices, name))
            box.toggled.connect(lambda on, name=name: choose(name, on))
            corners.addWidget(box)
        corners.addStretch()
        self.letters_box.setToolTip("A letter in the corner of each image, for the caption to name them by")
        form.rows.add("Corners", corners)
        self._offer_ways()
        return form

    def _offer_ways(self):
        self.columns_spin.setEnabled(not self.by_frequency)
        self.columns_spin.setToolTip(
            "There is one for each time" if self.by_frequency else "Automatic: as many as suit the images and the size"
        )
        self.times_box.setToolTip(
            "The times over the columns, the frequencies beside the rows"
            if self.by_frequency
            else "What tells the images apart, in the corner of each: the time, and the frequency if there are several"
        )

    def says(self):
        columns = self.columns()
        how = "times and frequencies" if self.by_frequency else counted(columns, "column")
        return ", ".join([how] + [name for name in ("times", "letters") if getattr(self.choices, name) and not self.by_frequency])

    # ----------------------------------------------- what the choices come to
    def columns(self):
        """How many columns the images are in, one after the other."""
        if self.columns_spin.value():
            return self.columns_spin.value()
        scale = self.text() / self.pane.plot_settings["axis_label_fontsize"]
        wide, tall = (side / INCH / scale for side in self.sides())
        own_colorbars = self.choices.shown["colorbar"] and len({image.scale() for image in self.images}) > 1
        return columns_for(len(self.images), self.images[0].shape(), wide, tall, scale, own_colorbars)

    def no_room(self):
        what, instead = super().no_room()
        return what, instead if self.by_frequency else "Choose a larger size, smaller text or fewer columns."

    def panes(self):
        if self.by_frequency:
            return dict(zip(self.images, self.cells))
        columns = self.columns()
        return {image: divmod(number, columns) for number, image in enumerate(self.images)}

    def words(self):
        said = by_row_and_column(self._facts, self.cells) if self.by_frequency else told_apart(self._facts)
        own = self.pane.plot_settings.get("title", "").strip()
        title = (own or said.title) if self.choices.shown["title"] else ""
        if not self.choices.times:
            return Words(title)
        return Words(title, dict(zip(self.images, said.corners)), said.heads, said.sides)

    def tip(self, shown):
        if shown == "title":
            return "What the images have in common: the day, the frequency, what took them"
        return super().tip(shown)


class ColumnsSpinBox(QSpinBox):
    """A number of columns; at 0 it is "Automatic". A step from there starts at
    ``present()``, as many as there are then."""

    def __init__(self, present, most):
        super().__init__()
        self._present = present
        self.setRange(0, most)
        self.setSpecialValueText("Automatic")

    def stepBy(self, steps):
        self.setValue(self._present() + steps if self.value() == 0 else self.value() + steps)
