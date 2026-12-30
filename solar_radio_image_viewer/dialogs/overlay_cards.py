"""
The settings of what lies on the picture: a card each for the beam, the solar
disk, its plasma levels, the solar grid, the coordinate grid, the scale bar and
the contours (contour_card.py), beside the row or the button that asked for it.
Each choice is drawn at once, Esc takes back what was changed since the card was
opened, and Reset goes back to how the thing looks at first.

They are of an image tab or of the window Save video: of what has the look
of a thing in ``{key}_style``, its switch in ``show_{key}_checkbox`` (or
``show_{key}_check``), and draws it with ``restyle_overlay(key)`` or
``schedule_plot()``.
"""

import copy
import math

from PyQt5 import sip
from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtWidgets import QButtonGroup, QCheckBox, QComboBox, QHBoxLayout, QPushButton, QWidget

from ..coordinates.sun_globe import SPACINGS
from ..processing.plasma import HARMONICS, MODELS, emission_height
from ..processing.plot_style import (
    DEFAULT_BEAM_STYLE,
    DEFAULT_GRID_STYLE,
    DEFAULT_SCALE_BAR_STYLE,
    DEFAULT_SOLAR_DISK_STYLE,
    DEFAULT_SUN_GRID_STYLE,
)
from ..processing.sun_artists import ARC, MEGAMETRES, RADII
from ..ui.card import Card
from ..ui.controls import Switch
from ..ui.icons import tile_icon
from ..ui.messages import toast
from ..ui.slider_field import SliderField
from ..ui.styles import CONTROL_HEIGHT, SPACE_S, SPACE_XL, theme_manager
from ..ui.widgets import DecimalSpinBox, chips, segmented
from .form import color_combo, line_style_combo, width_spin

WIDTH = 340  # (the Sun's place on the sky is one line)
COLORS = ("white", "black", "red", "green", "blue", "cyan", "magenta", "yellow", "gray")


class OverlayCard(Card):
    """The card of the thing ``key`` with the look ``defaults`` at first. A
    subclass makes its fields in ``add_fields``, fills them in ``fill`` and
    says in ``get_settings`` what they are set to."""

    takes_back = True
    key = title = ""
    defaults = {}
    names = 62  # pixels that the names of the rows have at least (the longest is "Longitude")

    def __init__(self, viewer):
        super().__init__(self.title, viewer, reset=self.reset, width=WIDTH)
        self.reset_button.setToolTip("Back to how it looks at first")
        self.viewer = viewer
        self._filling = False
        self._before = None
        self.add_fields()

    @property
    def style(self):
        return getattr(self.viewer, f"{self.key}_style")

    @property
    def switch(self):
        return getattr(self.viewer, f"show_{self.key}_checkbox", None) or getattr(self.viewer, f"show_{self.key}_check")

    def is_shown(self):
        return self.switch.isChecked()

    def show_it(self, on):
        self.switch.setChecked(on)

    # --- opening it, and taking back

    def open_beside(self, widget):
        """Open beside ``widget``, the row or the button that asked for it. What
        is about to be changed is wanted on the picture: it is switched on."""
        self._before = self._state()
        self.show_style()
        if self.switch.isEnabled():
            self.show_it(True)
        self.open_at(widget)

    def place_at(self, widget, side="left", apart=SPACE_XL):
        """Beside the whole row that ``widget``, its button, is in."""
        row = widget.parentWidget()
        super().place_at(row if getattr(row, "button", None) is widget else widget, side, apart)
        self.of = getattr(widget, "button", widget)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.take_back()
        super().keyPressEvent(event)  # (which puts it away)

    def _state(self):
        return copy.deepcopy(self.style), self.is_shown()

    def _restore(self, style, shown):
        self.style.clear()
        self.style.update(style)
        self.show_it(shown)

    def take_back(self):
        """What was changed since the card was opened is as before, which is said: a
        click beside the card, which puts it away as well, keeps the changes."""
        changed = self._state()
        if self._before is None or changed == self._before:
            return
        self._go_to(self._before)
        as_before = "are as they were" if self.title.endswith("s") else "is as it was"
        toast(self.viewer, f"{self.title} {as_before} before the card was opened",
              link=("Keep the changes", lambda: sip.isdeleted(self) or self._go_to(changed)), tone="info")

    def _go_to(self, state):
        self._restore(*state)
        self.draw()

    # --- the fields and the look

    def show_style(self):
        """The fields say what the look is."""
        self._filling = True
        try:
            self.fill({**self.defaults, **self.style})
        finally:
            self._filling = False

    def _chosen(self, *_):
        if not self._filling:
            self.style.update(self.get_settings())
            self.draw()

    def reset(self):
        self.style.update({name: copy.deepcopy(self.defaults[name]) for name in self.get_settings()})
        self.show_style()
        self.draw()

    def draw(self):
        restyle = getattr(self.viewer, "restyle_overlay", None)
        if restyle is not None:
            restyle(self.key)
        else:
            self.viewer.schedule_plot()

    # --- the fields that several have

    def add_row(self, name, field):
        """(The fields of all these cards begin at one line.)"""
        label = super().add_row(name, field)
        label.setMinimumWidth(self.names)
        if not isinstance(field, QWidget):  # (two in one row: the name is that of the first)
            label.setBuddy(field.itemAt(0).widget())
        return label

    def _colour(self, of, colours=COLORS):
        field = color_combo(colours, None, of)
        field.currentIndexChanged.connect(self._chosen)
        return field

    def _choice(self, options, tip):
        """One of ``options`` [(text, what it is, value), ...]."""
        field = QComboBox()
        field.setToolTip(tip)
        for text, what, value in options:
            field.addItem(text, value)
            field.setItemData(field.count() - 1, what, Qt.ToolTipRole)
        field.currentIndexChanged.connect(self._chosen)
        return field

    def _width(self, of):
        field = width_spin(1.0)
        field.setSuffix(" pt")
        field.setToolTip(of)
        field.valueChanged.connect(self._chosen)
        return field

    def _dashes(self, of):
        field = line_style_combo("-", of)
        field.currentIndexChanged.connect(self._chosen)
        return field

    def _opacity(self):
        self.alpha_slider = SliderField(10, 100, 5, "%", "Opacity", usual=round(100 * self.defaults["alpha"]))
        self.alpha_slider.setToolTip("How solid it is over the picture")
        self.alpha_slider.changed.connect(self._chosen)
        self.add_row("Opacity", self.alpha_slider)

    def _switch(self, text, tip):
        field = Switch(text)
        field.setToolTip(tip)
        field.setFixedHeight(CONTROL_HEIGHT)
        field.toggled.connect(self._chosen)
        self.add_wide(field)
        return field

    @staticmethod
    def _beside(*fields):
        """``fields`` in one row, the first as wide as there is room."""
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        for position, field in enumerate(fields):
            row.addWidget(field, 0 if position else 1)
        return row


def _set(combo, value):
    combo.setCurrentIndex(max(combo.findData(value), 0))


def _set_colour(combo, colour):
    """``combo`` at ``colour``; one of an older session that the list has not
    joins it."""
    if combo.findData(colour) < 0:
        combo.addItem(tile_icon(colour, theme_manager.palette["text_3"]), str(colour).capitalize(), colour)
    _set(combo, colour)


class BeamCard(OverlayCard):
    key, title, defaults = "beam", "Beam", DEFAULT_BEAM_STYLE

    def add_fields(self):
        self.edge_combo = self._colour("Of the line round the beam", ("black", "white", *COLORS[2:]))
        self.linewidth_spinbox = self._width("How wide the line round the beam is")
        self.face_combo = self._colour("Of the beam within that line", ("black", "white", *COLORS[2:]))
        self.add_row("Edge", self._beside(self.edge_combo, self.linewidth_spinbox))
        self.add_row("Fill", self.face_combo)
        self._opacity()

    def fill(self, style):
        _set_colour(self.edge_combo, style["edgecolor"])
        _set_colour(self.face_combo, style["facecolor"])
        self.linewidth_spinbox.setValue(style["linewidth"])
        self.alpha_slider.set_value(100 * style["alpha"])

    def get_settings(self):
        return {
            "edgecolor": self.edge_combo.currentData(),
            "facecolor": self.face_combo.currentData(),
            "linewidth": self.linewidth_spinbox.value(),
            "alpha": self.alpha_slider.value() / 100,
        }


class GridCard(OverlayCard):
    key, title, defaults = "grid", "Coordinate grid", DEFAULT_GRID_STYLE

    def add_fields(self):
        self.color_combo = self._colour("Of the lines, not of the numbers at the axes")
        self.linestyle_combo = self._dashes("Of the lines across the picture")
        self.add_row("Colour", self.color_combo)
        self.add_row("Line", self.linestyle_combo)
        self._opacity()

    def fill(self, style):
        _set_colour(self.color_combo, style["color"])
        _set(self.linestyle_combo, style["linestyle"])
        self.alpha_slider.set_value(100 * style["alpha"])

    def get_settings(self):
        return {
            "color": self.color_combo.currentData(),
            "linestyle": self.linestyle_combo.currentData(),
            "alpha": self.alpha_slider.value() / 100,
        }


class SunGridCard(OverlayCard):
    key, title, defaults = "sun_grid", "Solar grid", DEFAULT_SUN_GRID_STYLE

    def add_fields(self):
        self.frame_combo = self._choice(
            (
                ("Stonyhurst", "Longitudes from the meridian facing the Earth, west positive (W30)", "stonyhurst"),
                ("Carrington", "Longitudes that turn with the Sun: a region keeps its own", "carrington"),
            ),
            "What longitudes are counted from: the meridian facing the Earth (Stonyhurst),\n"
            "or one that turns with the Sun (Carrington)",
        )
        self.spacing_combo = self._choice(
            [("Automatic", "By how large the disk is on screen", "auto"), *((f"{n}°", "", n) for n in SPACINGS)],
            "Between one line and the next, in longitude and in latitude",
        )
        self.color_combo = self._colour("Of the lines and of the degrees on them")
        self.linewidth_spinbox = self._width("How wide the lines are")
        self.add_row("Longitude", self.frame_combo)
        self.add_row("Spacing", self.spacing_combo)
        self.add_row("Line", self._beside(self.color_combo, self.linewidth_spinbox))
        self._opacity()
        self.labels_checkbox = self._switch(
            "Degrees on the lines", "The longitudes and latitudes, as many as there is room for"
        )
        self.limb_checkbox = self._switch(
            "Edge of the disk", "The Sun's limb too; the solar disk, where it is shown, has it already"
        )

    def fill(self, style):
        _set(self.frame_combo, style["frame"])
        _set(self.spacing_combo, style["spacing"])
        _set_colour(self.color_combo, style["color"])
        self.linewidth_spinbox.setValue(style["linewidth"])
        self.alpha_slider.set_value(100 * style["alpha"])
        self.labels_checkbox.setChecked(style["labels"])
        self.limb_checkbox.setChecked(style["limb"])

    def get_settings(self):
        return {
            "frame": self.frame_combo.currentData(),
            "spacing": self.spacing_combo.currentData(),
            "color": self.color_combo.currentData(),
            "linewidth": self.linewidth_spinbox.value(),
            "alpha": self.alpha_slider.value() / 100,
            "labels": self.labels_checkbox.isChecked(),
            "limb": self.limb_checkbox.isChecked(),
        }


class ScaleBarCard(OverlayCard):
    key, title, defaults = "scale_bar", "Scale bar", DEFAULT_SCALE_BAR_STYLE

    def add_fields(self):
        self.unit_combo = self._choice(
            (
                ("Automatic", "Solar radii in a wide view, minutes and seconds of arc in a close one", "auto"),
                ("Minutes and seconds of arc", "", ARC),
                ("Solar radii", "", RADII),
                ("Megametres", "At the Sun's distance", MEGAMETRES),
            ),
            "What the bar's length is given in; it is always a round number of it",
        )
        self.corner_combo = self._choice(
            [(name, "", name.lower()) for name in ("Lower right", "Lower left", "Upper right", "Upper left")],
            "The corner it stands in, beside the beam or a legend that is there",
        )
        self.color_combo = self._colour("Of the bar, its length and the arrows", ("auto", *COLORS))
        self.color_combo.setItemText(0, "Automatic")
        self.color_combo.setItemData(0, "Black or white, whichever stands out where the bar is", Qt.ToolTipRole)
        self.add_row("Unit", self.unit_combo)
        self.add_row("Corner", self.corner_combo)
        self.add_row("Colour", self.color_combo)
        self.compass_checkbox = self._switch(
            "Arrows to north and east",
            "In RA/Dec those of the sky, and with them the Sun's north (☉); in Solar XY the Sun's",
        )

    def place_at(self, widget, side="left", apart=SPACE_XL):
        """(The lower right corner of the picture, where the bar is at first,
        lies beside the row: the card stands above it.)"""
        super().place_at(widget, side, apart)
        axes = getattr(self.viewer, "_nav_axes", lambda: None)()
        if axes is None:
            return
        canvas, box = self.viewer.canvas, axes.bbox
        height = canvas.mapToGlobal(QPoint(0, 0)).y() + canvas.height()
        corner = height - (box.y0 + 0.28 * box.height) / canvas.devicePixelRatioF()
        above = QPoint(self.x(), int(corner) - self.height() - SPACE_S)
        if above.y() < self.y() and above.y() >= self._room().top():
            self.move(above)

    def fill(self, style):
        _set(self.unit_combo, style["unit"])
        _set(self.corner_combo, style["corner"])
        _set_colour(self.color_combo, style["color"])
        self.compass_checkbox.setChecked(style["compass"])

    def get_settings(self):
        return {
            "unit": self.unit_combo.currentData(),
            "corner": self.corner_combo.currentData(),
            "color": self.color_combo.currentData(),
            "compass": self.compass_checkbox.isChecked(),
        }


class DiskCard(OverlayCard):
    """Of the solar disk, whose switch can be on for the edge that a composite
    has (tools/disk_switch.py): opened, the card has the disk instead of it."""

    key, defaults = "solar_disk", DEFAULT_SOLAR_DISK_STYLE

    def is_shown(self):
        return self.viewer.disk_is_drawn()

    def show_it(self, on):
        if on != self.is_shown():
            self.viewer.set_disk(on)
            self.viewer.draw_disk()


class SolarDiskCard(DiskCard):
    """With the place of the disk where the ``viewer`` shows one image; each
    frame of a video has it where the Sun is."""

    title = "Solar disk"

    def add_fields(self):
        self.color_combo = self._colour("Of the disk, its centre and the circles of the plasma levels")
        self.linestyle_combo = self._dashes("Of the disk (the circle of the harmonic is always dotted)")
        self.linewidth_spinbox = self._width("How wide the line is")
        self.add_row("Colour", self.color_combo)
        self.add_row("Line", self._beside(self.linestyle_combo, self.linewidth_spinbox))
        self._opacity()
        self.show_center_checkbox = self._switch("Cross at its centre", "Mark the Sun's centre with a small cross")
        self.has_place = hasattr(self.viewer, "sun_on_image")
        if self.has_place:
            self._add_place()
        self.levels_button = self.add_link(
            "Circles of the plasma levels", lambda: show_overlay_card(self.viewer, "plasma_levels", self._asked_at)
        )
        self.levels_button.setToolTip("Where the corona has the plasma frequency of the image, by a model of its density")

    def open_beside(self, widget):
        self._asked_at = widget
        if self.has_place:
            self.levels_button.setVisible(self.viewer.image_frequency() is not None)
        super().open_beside(widget)

    def fill(self, style):
        _set_colour(self.color_combo, style["color"])
        _set(self.linestyle_combo, style["linestyle"])
        self.linewidth_spinbox.setValue(style["linewidth"])
        self.alpha_slider.set_value(100 * style["alpha"])
        self.show_center_checkbox.setChecked(style["show_center"])
        if self.has_place:
            self.show_image()

    def get_settings(self):
        return {
            "color": self.color_combo.currentData(),
            "linestyle": self.linestyle_combo.currentData(),
            "linewidth": self.linewidth_spinbox.value(),
            "alpha": self.alpha_slider.value() / 100,
            "show_center": self.show_center_checkbox.isChecked(),
        }

    # --- where it is

    def _add_place(self):
        self.auto_button, self.by_hand_button = QPushButton("By the image"), QPushButton("By hand")
        self._places = QButtonGroup(self)
        for button, tip in (
            (self.auto_button, "Where the image's coordinates and its time of observation have the Sun"),
            (self.by_hand_button, "At a centre and of a size that you give"),
        ):
            button.setCheckable(True)
            button.setToolTip(tip)
            self._places.addButton(button)
        self.auto_button.setChecked(True)
        self.add_row("Place", segmented((self.auto_button, self.by_hand_button), stretch=True))
        self.fields = [
            self._number(-1e5, 1e5, 1.0, " px", "The Sun's centre in pixels of the image, from the left"),
            self._number(-1e5, 1e5, 1.0, " px", "The Sun's centre in pixels of the image, from below"),
            self._number(1.0, 1e3, 0.1, "′", "The disk's diameter on the sky; the Sun's is 31.5′ to 32.6′"),
        ]
        self.fields[0].setAccessibleName("Centre, across")
        self.fields[1].setAccessibleName("Centre, upwards")
        centre = QHBoxLayout()
        centre.setSpacing(SPACE_S)
        for field in self.fields[:2]:
            centre.addWidget(field, 1)
        self._centre_label = self.add_row("Centre", centre)
        self._diameter_label = self.add_row("Diameter", self.fields[2])
        self.found_label = self.add_note("")
        self._places.buttonToggled.connect(lambda _button, on: on and self._placed_by())

    def _number(self, low, high, step, unit, tip):
        field = DecimalSpinBox()
        field.setRange(low, high)
        field.setDecimals(2)
        field.setSingleStep(step)
        field.setSuffix(unit)
        field.setToolTip(tip)
        field.setKeyboardTracking(False)  # (the disk does not jump about while a number is typed)
        field.valueChanged.connect(self._place_typed)
        return field

    def _placed_by(self):
        if self._filling:
            return
        by_hand = self.by_hand_button.isChecked()
        self.viewer.solar_disk_auto_compute = not by_hand
        self.draw()  # (which finds the Sun again)
        self.show_style()

    def _place_typed(self, *_):
        if not self._filling:
            x, y, diameter = (field.value() for field in self.fields)
            self.viewer.solar_disk_center, self.viewer.solar_disk_diameter_arcmin = (x, y), diameter
            self.draw()

    def show_image(self):
        """Where the disk is on the image shown now."""
        filling, self._filling = self._filling, True
        viewer, auto = self.viewer, self.viewer.solar_disk_auto_compute
        (self.auto_button if auto else self.by_hand_button).setChecked(True)
        scaled = viewer.current_wcs is not None
        for part, seen in (
            *((part, not auto) for part in (self._centre_label, *self.fields[:2])),
            (self._diameter_label, not auto and scaled), (self.fields[2], not auto and scaled),
        ):
            part.setVisible(seen)
        centre, _diameter, words = viewer.sun_on_image()
        if not auto:
            for field, value in zip(self.fields, (*viewer.solar_disk_center, viewer.solar_disk_diameter_arcmin)):
                field.setValue(value if math.isfinite(value) else 0.0)
            words = "" if scaled else "This image has no scale on the sky: the disk is drawn a quarter of it wide."
        elif centre is None:
            words = f"Not known, as {words}. The disk is drawn at the image centre."
        elif not all(map(math.isfinite, centre)):
            words = "The Sun is not on this image's sky: no disk is drawn."
        self.found_label.setText(words)
        self.found_label.setVisible(bool(words))
        self._filling = filling

    def reset(self):
        if self.has_place:
            self.viewer.solar_disk_auto_compute = True
        super().reset()

    def _state(self):
        if not self.has_place:
            return super()._state()
        viewer = self.viewer
        placed = None if viewer.solar_disk_auto_compute else (viewer.solar_disk_center, viewer.solar_disk_diameter_arcmin)
        return (*super()._state(), placed)

    def _restore(self, style, shown, placed=None):
        super()._restore(style, shown)
        if self.has_place:
            self.viewer.solar_disk_auto_compute = placed is None
            if placed is not None:
                self.viewer.solar_disk_center, self.viewer.solar_disk_diameter_arcmin = placed


class PlasmaLevelsCard(DiskCard):
    """Which plasma levels are drawn round the solar disk, whose look has them,
    and by which model of the corona's density."""

    title = "Plasma levels"

    def add_fields(self):
        self.level_boxes = {}
        for number, letter, name in HARMONICS:
            box = self.level_boxes[number] = QCheckBox(name)
            box.setToolTip(
                f"A circle ({letter}) where the plasma frequency is "
                + ("the image's frequency" if number == 1 else "half the image's frequency")
            )
            box.toggled.connect(self._chosen)
        self.add_row("Circles", chips(self.level_boxes.values()))
        self.model_combo = density_model_combo("")
        self.model_combo.currentIndexChanged.connect(self._chosen)
        self.times_spin = density_times_spin(1.0)
        self.times_spin.valueChanged.connect(self._chosen)
        self.add_row("Model", self.model_combo)
        self.add_row("Density", self.times_spin)
        self.heights_label = self.add_note("")

    def fill(self, style):
        for number, box in self.level_boxes.items():
            box.setChecked(number in style["plasma_levels"])
        _set(self.model_combo, style["density_model"])
        self.times_spin.setValue(style["density_times"])
        self.show_image()

    def get_settings(self):
        return {
            "plasma_levels": [number for number, box in self.level_boxes.items() if box.isChecked()],
            "density_model": self.model_combo.currentData(),
            "density_times": self.times_spin.value(),
        }

    def _chosen(self, *_):
        super()._chosen()
        if not self._filling:
            self.show_image()

    def show_image(self):
        """Where the levels are at the frequency of the image shown."""
        if not hasattr(self.viewer, "image_frequency"):
            self.heights_label.setText("For each frame at its own frequency.")
            return
        frequency = self.viewer.image_frequency()
        if frequency is None:
            self.heights_label.setText("This image is not at a radio frequency: it has no plasma levels.")
            return
        chosen, words = self.get_settings(), []
        for number, _letter, name in HARMONICS:
            height = emission_height(frequency, number, chosen["density_model"], chosen["density_times"])
            words.append(f"{name.lower()} at {height:.2f}\u00a0R☉" if height else f"{name.lower()} not in this model")
        self.heights_label.setText(f"{frequency:.2f}\u00a0MHz: {', '.join(words)}, from the Sun's centre.")


def density_model_combo(current):
    """A choice of plasma.MODELS, each with its source."""
    combo = QComboBox()
    for name, model in MODELS.items():
        combo.addItem(name, name)
        combo.setItemData(combo.count() - 1, f"{model.source}\n{model.formula}", Qt.ToolTipRole)
    combo.setCurrentIndex(max(combo.findData(current), 0))
    combo.setToolTip(
        "The electron density of the corona against height, by which a frequency\n"
        "comes from a height; each model in the list says where it is from"
    )
    return combo


def density_times_spin(value):
    """A field for how many times as dense as its model the corona is."""
    spin = DecimalSpinBox()
    spin.setRange(0.1, 100.0)
    spin.setDecimals(1)
    spin.setPrefix("× ")
    spin.setValue(value)
    spin.setToolTip(
        "How many times as dense as the model the corona is taken to be:\n"
        "1 is the model itself, 2 to 4 are usual over active regions"
    )
    return spin


CARDS = {
    "beam": BeamCard,
    "solar_disk": SolarDiskCard,
    "plasma_levels": PlasmaLevelsCard,
    "sun_grid": SunGridCard,
    "grid": GridCard,
    "scale_bar": ScaleBarCard,
}


def show_overlay_card(viewer, key, beside):
    """Open the card of ``key`` for ``viewer``, beside the widget ``beside``;
    it is made when it is first asked for."""
    card = viewer.overlay_cards.get(key)
    if card is None:
        if key == "contours":  # (its words are in the module of their window, which the others need not wait for)
            from .contour_card import ContourCard as made
        else:
            made = CARDS[key]
        card = viewer.overlay_cards[key] = made(viewer)
    card.open_beside(beside)
    return card
