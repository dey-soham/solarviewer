"""
Export figure… of the images selected in the overview: the same window
(dialogs/export_figure.py) for a page of up to 24 images that are open in no
pane, with the choices that only many images need.
"""

from PyQt5.QtWidgets import QCheckBox, QLabel, QSpinBox

from ..core.figure_page import INCH, Words, columns_for
from ..processing.figure_words import by_row_and_column, told_apart
from .export_figure import LONGEST, ON_SCREEN, SIZES, Choices, ExportFigureDialog
from .form import field_label, form_block

SETTING = "figure_export_selection"
FULL = 2 / 3  # images that fill so much of a table are laid out as one at first
NAMED = 12  # images left out, in the tip that says why


class ExportSelectionDialog(ExportFigureDialog):
    """Choose how the figure of ``images`` (each an unopened.Unopened) is to
    look. ``cells`` are their places (row, column) where the overview has them
    in a table of frequencies and times, and ``left_out`` those that cannot be
    shown (each an opened_image.Opened)."""

    setting = SETTING
    # (so many images are not on the screen in any size a page could have)
    sizes = {name: size for name, size in SIZES.items() if name != ON_SCREEN}

    def __init__(self, parent, images, cells, left_out, save):
        self.images, self.cells, self.left_out = images, cells, left_out
        self._facts = [image.facts() for image in images]
        rows, columns = (len({cell[at] for cell in cells}) for at in (0, 1))
        self._table = rows > 1 and columns > 1
        self.by_frequency = self._table and len(images) >= FULL * rows * columns
        super().__init__(parent, images[0], dict.fromkeys(images), save)

    def _last_choices(self):
        return Choices.last(self.setting, size="page", dark=False)

    # ------------------------------------------------------------ the choices
    def _add_what(self, layout):
        grid = form_block(layout, f"{len(self.images)} images", longest=LONGEST)
        row = 0
        if self._table:
            buttons, self.way_buttons = self._one_of(
                (
                    (False, "Times", "One after the other, in the order of the overview"),
                    (True, "Times and frequencies", "A row for each frequency, a column for each time, as in the overview"),
                ),
                self.by_frequency,
                self._choose_way,
            )
            grid.addLayout(buttons, 0, 0, 1, 2)
            row = 1
        self.columns_spin = ColumnsSpinBox(self._columns, len(self.images))
        self.columns_spin.valueChanged.connect(lambda _columns: self._draw_page_soon())
        grid.addWidget(field_label("Columns"), row, 0)
        grid.addWidget(self.columns_spin, row, 1)
        self.times_box, self.letters_box = QCheckBox("Times"), QCheckBox("Letters")
        for at, (box, name) in enumerate(((self.times_box, "times"), (self.letters_box, "letters"))):
            box.setChecked(getattr(self.choices, name))
            box.toggled.connect(lambda on, name=name: self._choose(name, on))
            grid.addWidget(box, row + 1, at)
        self.letters_box.setToolTip("(a), (b)… in the corner of each image")
        if self.left_out:
            count = len(self.left_out)
            note = QLabel(f"{count} more cannot be shown")
            note.setObjectName("Hint")
            reasons = [f"{one.path.rstrip('/').rsplit('/', 1)[-1]}: {one.left_out}" for one in self.left_out[:NAMED]]
            note.setToolTip("\n".join(reasons + (["…"] if count > NAMED else [])))
            grid.addWidget(note, row + 2, 0, 1, 2)
        self._offer_ways()

    def _choose_way(self, by_frequency):
        self.by_frequency = by_frequency
        self._offer_ways()
        self._draw_page_soon()

    def _offer_ways(self):
        self.columns_spin.setEnabled(not self.by_frequency)
        self.columns_spin.setToolTip(
            "There is one for each time" if self.by_frequency else "Auto: as many as suit the images and the size"
        )
        self.times_box.setToolTip(
            "The times over the columns, the frequencies beside the rows"
            if self.by_frequency
            else "What tells the images apart, in the corner of each: the time, and the frequency if there are several"
        )

    # ----------------------------------------------- what the choices come to
    def _columns(self):
        """How many columns the images are in, one after the other."""
        if self.columns_spin.value():
            return self.columns_spin.value()
        scale = self._text() / self.pane.plot_settings["axis_label_fontsize"]
        wide, tall = (side / INCH / scale for side in self._sides())
        own_colorbars = self.choices.shown["colorbar"] and len({image.scale() for image in self.images}) > 1
        return columns_for(len(self.images), self.images[0].shape(), wide, tall, scale, own_colorbars)

    def _more_room(self):
        return super()._more_room() if self.by_frequency else "Choose a larger size, smaller text or fewer columns."

    def panes(self):
        if self.by_frequency:
            return dict(zip(self.images, self.cells))
        columns = self._columns()
        return {image: divmod(number, columns) for number, image in enumerate(self.images)}

    def _words(self):
        said = by_row_and_column(self._facts, self.cells) if self.by_frequency else told_apart(self._facts)
        own = self.pane.plot_settings.get("title", "").strip()
        title = (own or said.title) if self.choices.shown["title"] else ""
        if not self.choices.times:
            return Words(title)
        return Words(title, dict(zip(self.images, said.corners)), said.heads, said.sides)

    def _offer_shown(self):
        super()._offer_shown()
        self.shown_boxes["title"].setToolTip("What the images have in common: the day, the frequency, what took them")


class ColumnsSpinBox(QSpinBox):
    """A number of columns; at 0 it is "Auto". A step from there starts at
    ``present()``, as many as there are then."""

    def __init__(self, present, most):
        super().__init__()
        self._present = present
        self.setRange(0, most)
        self.setSpecialValueText("Auto")

    def stepBy(self, steps):
        self.setValue(self._present() + steps if self.value() == 0 else self.value() + steps)
