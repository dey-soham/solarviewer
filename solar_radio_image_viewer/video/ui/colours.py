"""
How the images are drawn: their brightness and colours, what is seen of them (they
themselves or a difference), in which coordinates, and how large.
"""

import posixpath
from functools import partial

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QCheckBox, QComboBox, QLabel, QSpinBox, QVBoxLayout, QWidget

from ...core.presets import AUTO_RANGES, get_preset, resolve_cmap
from ...processing.instruments import of_coronagraph
from ...processing.maps import in_other_unit
from ...processing.planes import cube_of
from ...processing.radial_filter import MODES
from ...processing.stokes import uses_rms
from ...ui.background import Cancelled, run_in_background
from ...ui.looks import DIFFERENCE_COLORMAPS, DIFFERENCE_RANGE, RADIO_COLORMAPS, difference_look, usual_look
from ...ui.open_image import choose_image
from ...ui.searchable_combobox import ColormapSelector, colormap_name
from ...ui.stretch_combo import StretchCombo, stretch_name
from ...ui.styles import CONTROL_HEIGHT, SPACE_XS
from ...ui.widgets import DecimalSpinBox, NumberEdit, PathEdit, link_button, quiet_button, segmented
from ...utils.reasons import clause
from ...utils.words import counted
from ..frame_data import unit_apart, why_no_unit
from ..remote_video import localize
from ..titles import file_name
from .composite_source import OWN_COLOURS
from .helpers import SIZE_PRESETS, beside, enable_with_reason, may_be_narrow, offer, set_item_enabled

FIXED, PER_FRAME, GLOBAL = range(3)  # whose range a frame has: options["range_mode"]
RANGE_MODES = "Fixed range", "Auto per frame", "Global auto"  # what settings that are kept have for these

# How the fall-off is evened out, as settings that are kept have it (the names of 1.4)
RADIAL_KEPT_AS = {
    "off": "Off", "ratio": "Divide by radial median", "nrgf": "Sigma from radial median", "fnrgf": "Sigma from Fourier background (FNRGF)",
}

# What the range is found by, besides the rules of the main window
PERCENTILES, TYPED = "percentiles", "typed"
# ...and that of a composite
AS_IN_VIEWER, UP_TO_HIGHEST = "as in the viewer", "highest"

# What a frame shows of its image: (its words, options["difference"], the words
# of 1.4 for it)
DIFFERENCES = (
    ("The images themselves", "none", "None"),
    ("Minus the image before", "running", "Running (each frame minus the one before)"),
    ("Minus the first image", "base", "Base (each frame minus the base)"),
    ("Divided by the first image", "ratio", "Ratio (each frame divided by the base)"),
)
# Whose colours and range that has, and the settings these are
LOOKS = {"none": "image", "running": "difference", "base": "difference", "ratio": "ratio"}
LOOK_SETTINGS = (
    "colormap_combo", "stretch_combo", "gamma_spinbox", "range_mode_combo", "range_rule", "vmin_spinbox",
    "vmax_spinbox", "lower_percentile_spinbox", "upper_percentile_spinbox",
)
UNIT_TIP = (
    "Every frame in this unit: images in the other one are converted, as Jy/beam | K\n"
    "in the main window does (which needs their beam and frequency)"
)


class ColoursMixin:
    """Brightness, colours, differences, coordinates and size. Mixed into
    VideoCreationDialog.

    The range of a frame is that of all, or its own (``range_mode``): between
    percentiles, or by a rule of the main window (``range_rule``: "" for none), or
    one that was typed."""

    range_mode, range_rule = GLOBAL, "minmax"

    # ---------- Brightness ----------

    def _make_brightness_row(self):
        self.brightness = segmented(("One for all", "Each its own"), stretch=True)
        self.brightness.chosen.connect(self._choose_brightness)
        # What is worth knowing of the range of all
        self.quiet_label = QLabel("Quiet images vanish")
        self.quiet_label.setObjectName("Caption")
        self.quiet_label.setToolTip("The highest value of all is more than 50 times that of most images")
        self.log_link = link_button("Use the Log stretch", lambda: self.stretch_combo.setCurrentText("log"))
        self.log_link.setToolTip("The colours go in powers of ten: the quiet Sun and the burst both show")
        self.quiet_row = beside(self.quiet_label, self.log_link, stretch=True)
        self.left_out_label = QLabel()
        self.left_out_label.setObjectName("Caption")
        self.left_out_label.setToolTip(
            "Their highest value is more than ten times that of the images less than half a minute\n"
            "before and after: no burst comes and goes so fast. They are in the video, but set no range"
        )
        field = QWidget()
        column = QVBoxLayout(field)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(SPACE_XS)
        for widget in (self.brightness, self.quiet_row, self.left_out_label):
            column.addWidget(widget)
        self._top_label(self.add_row("Brightness", field))
        self._say_of_range(None)

    def _choose_brightness(self, which):
        """The user has one range for all images (0), or for each its own (1)."""
        if which == 1:
            if self.range_mode == FIXED and not self._paints_composite():
                self._held_range = self.vmin_spinbox.value(), self.vmax_spinbox.value()
            self._set_range_mode(PER_FRAME)
        elif self._paints_composite():
            self._set_range_mode(FIXED)
        elif self._held_range is not None:  # (as it was before, set by hand)
            self._set_fixed_range(self._held_range)
        else:
            self._set_range_mode(GLOBAL)

    _held_range = None  # that of all, set by hand, while each image has its own

    def _set_range_mode(self, mode, rule=None):
        """Frames have the range of ``mode`` from now on, found by ``rule`` if that
        is not None."""
        self.range_mode = mode
        if mode != PER_FRAME:
            self._held_range = None
        if rule is not None:
            self.range_rule = rule
        self._follow_colours()
        self.schedule_preview()

    def _say_of_range(self, of_all):
        """What is to be said of the range ``of_all`` frames (creator.RangeOfAll),
        None where each has its own."""
        self.quiet_row.setVisible(
            bool(of_all and of_all.vanish) and self.stretch_combo.currentText() in ("linear", "power", "sqrt")
        )
        left_out = of_all.left_out if of_all else 0
        self.left_out_label.setVisible(bool(left_out))
        self.left_out_label.setText(
            f"{counted(left_out, 'broken image')} {'does' if left_out == 1 else 'do'} not count"
        )

    # ---------- Size ----------

    # Whether a side that is not set is as long as the image needs with its axes and its colorbar.
    # (With settings of 1.4 it follows the shape of the image alone, as there, until a size is chosen.)
    _fitted = True

    def _make_size_row(self):
        self.size_preset_combo = QComboBox()
        offer(self.size_preset_combo, SIZE_PRESETS)
        self.size_preset_combo.addItem("Own size")
        self.size_preset_combo.setToolTip("How high the video is; its width follows the shape of what it shows")
        self.size_preset_combo.activated.connect(self._apply_size_preset)
        self.add_row("Size", self.size_preset_combo)

        def length(largest, name):
            box = QSpinBox()
            box.setRange(0, largest)
            box.setSingleStep(10)
            box.setSpecialValueText("Automatic")
            box.setSuffix(" px")
            box.setKeyboardTracking(False)
            box.setAccessibleName(name)
            box.setToolTip(
                f"The {name.lower()} in pixels, made even. Automatic: as long as the image needs with what\n"
                "is written round it; with both on Automatic the longer side has 1,000"
            )
            box.valueChanged.connect(self._follow_size)
            return box

        self.width_spinbox, self.height_spinbox = length(7680, "Width"), length(4320, "Height")

    def _apply_size_preset(self, index):
        height = self.size_preset_combo.itemData(index)
        if height is not None:
            self.width_spinbox.setValue(0)
            self.height_spinbox.setValue(height)
        else:
            self.blocks["file"].set_open(True, remember=False)  # (where it is typed)
            self.height_spinbox.setFocus()
        self._follow_size()
        self.schedule_preview()  # (the same height can be of another width: see _fitted)

    def _follow_size(self, *_):
        """A size was chosen, or typed as Width and Height: it is named in the list."""
        self._fitted = True
        index = -1
        if self.width_spinbox.value() == 0:
            index = self.size_preset_combo.findData(self.height_spinbox.value())
        self.size_preset_combo.setCurrentIndex(index if index >= 0 else self.size_preset_combo.count() - 1)

    # ---------- Colours ----------

    def _make_colours_block(self):
        block = self._colours_block = self.add_block("Colours", "colours")
        self.colormap_combo = ColormapSelector(preferred_items=RADIO_COLORMAPS)
        self.colormap_combo.colormapSeen.connect(lambda _name: (self._say_colours(), self.schedule_preview()))
        self._colormap_words = block.add_row("Colormap", self.colormap_combo)

        self.stretch_combo = StretchCombo()
        self._stretch_words = block.add_row("Stretch", self.stretch_combo)

        self.gamma_spinbox = DecimalSpinBox()
        self.gamma_spinbox.setRange(0.05, 10.0)
        self.gamma_spinbox.setSingleStep(0.1)
        self.gamma_spinbox.setValue(1.0)
        self.gamma_spinbox.setToolTip("The power: below 1 brings out faint features, above 1 bright ones")
        self.gamma_spinbox.valueChanged.connect(self._say_colours)
        self._gamma_words = block.add_row("Gamma", self.gamma_spinbox)

        self.rule_combo = QComboBox()
        self.rule_combo.setAccessibleName("Range")
        self.rule_combo.activated.connect(self._choose_rule)
        block.add_row("Range", self.rule_combo)

        def percentile(value, name):
            box = DecimalSpinBox()
            box.setRange(0, 100)
            box.setDecimals(1)
            box.setSingleStep(0.5)
            box.setSuffix("%")
            box.setValue(value)
            box.setKeyboardTracking(False)
            box.setAccessibleName(name)
            box.setToolTip("Percentiles of the part of the image that is shown: 0 to 100% are all its values")
            return box

        self.lower_percentile_spinbox = percentile(0, "Lower percentile")
        self.upper_percentile_spinbox = percentile(100, "Upper percentile")
        self._percentile_words = block.add_row(
            "", beside((self.lower_percentile_spinbox, 1), "to", (self.upper_percentile_spinbox, 1))
        )

        self.vmin_spinbox, self.vmax_spinbox = NumberEdit(0), NumberEdit(3000)
        for edit, name, end in ((self.vmin_spinbox, "Lowest value", "first"), (self.vmax_spinbox, "Highest value", "last")):
            edit.setAccessibleName(name)
            edit.setToolTip(
                f"The value of the {end} colour, in the unit of the video (1.5e-4 is understood).\n"
                "One that is typed is that of all images"
            )
            edit.textEdited.connect(self._range_typed)
            edit.editingFinished.connect(self._order_range)
        self._range_words = block.add_row("", beside((self.vmin_spinbox, 1), "to", (self.vmax_spinbox, 1)))
        self.keep_button = quiet_button("Keep these for all images", self.fix_range)
        self.keep_button.setToolTip("Every image in the range of the one that is seen now")
        block.body.addWidget(self.keep_button, 0, Qt.AlignLeft)

        self._instrument = None  # the images', as processing.instruments.detect_instrument tells it
        self.preset_button = quiet_button("", lambda: self.apply_instrument_preset(*self._instrument))
        self.preset_button.setToolTip("The colormap, the stretch and the range the main window opens these images with")
        block.body.addWidget(self.preset_button, 0, Qt.AlignLeft)
        self.stretch_combo.currentIndexChanged.connect(self._follow_colours)

    def _follow_colours(self, *_):
        """What is there of the brightness and the colours is what counts for the
        images, and for a composite, which has its own."""
        painted, stretch, kind = self._paints_composite(), self.stretch_combo.currentText(), self._difference()
        own = stretch == "zscale" and not painted  # (it finds a range in each)
        for words in (self._colormap_words, self._stretch_words):
            self.show_row(words, not painted)
        self.show_row(self._gamma_words, stretch == "power" and not painted)
        enable_with_reason(
            self.brightness, not own,
            "One for all: the images can be compared, a burst is brighter than the quiet Sun.\n"
            "Each its own: faint images show too, and brightness says nothing from one to the next.",
            "ZScale finds a range of its own in each image",
        )
        self.brightness.blockSignals(True)
        self.brightness.choose(int(self.range_mode == PER_FRAME or own))
        self.brightness.blockSignals(False)

        self._show_rule(painted)
        chosen = self.rule_combo.currentData()
        enable_with_reason(
            self.rule_combo, not own and not (painted and self.range_mode == PER_FRAME),
            OWN_COLOURS if painted else "What the range is found by, in each image",
            "Each image of the composite goes to its own peak in every frame" if painted
            else "ZScale finds a range of its own in each image",
        )
        self.show_row(self._percentile_words, not painted and not own and chosen == PERCENTILES)
        self.show_row(self._range_words, not painted and not own)
        self.keep_button.setVisible(not painted and not own and self.range_mode == PER_FRAME)
        self.preset_button.setVisible(bool(self._instrument) and not painted and kind == "none")
        if self.range_mode != GLOBAL or painted or own:
            self._say_of_range(None)
        self._say_colours()

    def _say_colours(self, *_):
        """The block says beside its title what is set in it."""
        if self._paints_composite():
            self._colours_block.set_aside("of the composite")
            return
        stretch = self.stretch_combo.currentText()
        said = [colormap_name(self.colormap_combo.currentText()), stretch_name(stretch)]
        if stretch == "power":
            said[-1] += f" {self.gamma_spinbox.value():g}"
        elif stretch != "zscale" and self.range_rule not in ("", "minmax") and self.range_mode != FIXED:
            said.append(AUTO_RANGES[self.range_rule].name)
        self._colours_block.set_aside(", ".join(said))

    def _show_rule(self, painted):
        """What the range is found by stands in its box, which has other choices
        for a composite."""
        combo = self.rule_combo
        if painted:
            items = [("As in the main window", AS_IN_VIEWER), ("Up to the highest of all", UP_TO_HIGHEST)]
            chosen = UP_TO_HIGHEST if self.range_mode == GLOBAL else AS_IN_VIEWER
        else:
            items = [(rule.name, key) for key, rule in AUTO_RANGES.items()]
            items += [("Own percentiles", PERCENTILES), ("By hand", TYPED)]
            chosen = TYPED if self.range_mode == FIXED else self.range_rule or PERCENTILES
        if [combo.itemData(index) for index in range(combo.count())] != [data for _words, data in items]:
            combo.clear()
            offer(combo, items)
        combo.setCurrentIndex(combo.findData(chosen))

    def _choose_rule(self, _index):
        chosen = self.rule_combo.currentData()
        if chosen in (AS_IN_VIEWER, UP_TO_HIGHEST):
            self._set_range_mode(FIXED if chosen == AS_IN_VIEWER else GLOBAL)
        elif chosen == TYPED:
            self.fix_range()
            self.vmin_spinbox.setFocus()
            self.vmin_spinbox.selectAll()
        else:
            mode = GLOBAL if self.range_mode == FIXED else self.range_mode
            self._set_range_mode(mode, "" if chosen == PERCENTILES else chosen)

    # ---------- The range in numbers ----------

    def _range_typed(self, _text):
        """The numbers that are typed are those of all images."""
        if self.range_mode != FIXED:
            self._set_range_mode(FIXED)

    def _order_range(self):
        """The lower of the two values typed is the first."""
        low, high = self.vmin_spinbox.value(), self.vmax_spinbox.value()
        if low > high:
            self.vmin_spinbox.setValue(high)
            self.vmax_spinbox.setValue(low)

    def _set_fixed_range(self, limits):
        for edit, value in zip((self.vmin_spinbox, self.vmax_spinbox), limits):
            edit.setValue(value)
        self._set_range_mode(FIXED)

    def _show_range_of_frame(self, limits):
        """Unless one was typed, the two fields say what the frame seen spans."""
        if limits is None or self.range_mode == FIXED:
            return
        for edit, value in zip((self.vmin_spinbox, self.vmax_spinbox), limits):
            edit.blockSignals(True)
            edit.setValue(value)
            edit.blockSignals(False)

    def fix_range(self):
        """All frames are in the range of the one that is seen."""
        self._set_fixed_range((self.vmin_spinbox.value(), self.vmax_spinbox.value()))

    def apply_instrument_preset(self, instrument, variant):
        """The main window's preset: colormap, stretch, gamma and range."""
        preset = get_preset(instrument, variant)
        self.colormap_combo.setCurrentText(resolve_cmap(preset, self.colormap_combo.currentText()))
        self.stretch_combo.setCurrentText(preset.stretch)
        if preset.gamma is not None:
            self.gamma_spinbox.setValue(preset.gamma)
        if isinstance(preset.range, tuple):
            self._set_fixed_range(preset.range)
        else:
            self._set_range_mode(GLOBAL if self.range_mode == FIXED else self.range_mode, preset.range or "minmax")

    # ---------- Differences, and what else is made of an image ----------

    def _make_difference_block(self):
        block = self._difference_block = self.add_block("Difference", "difference")
        self.difference_combo = QComboBox()
        offer(self.difference_combo, DIFFERENCES)
        self.difference_combo.setAccessibleName("Difference")
        self.difference_combo.setToolTip(
            "Show what changes, as under Combine in the main window: each image minus the one\n"
            "before it (a running difference), minus the first one or another that stays the same\n"
            "(a base difference), or divided by that; of its frequency, laid on it by the Sun.\n"
            "That one is no frame, nor is an image with none before it. Contours and the light\n"
            "curve stay those of the images."
        )
        self.difference_combo.currentIndexChanged.connect(self._follow_difference)
        self.difference_combo.activated.connect(self._change_look)
        block.add_row("Show", self.difference_combo)

        self.difference_steps_spinbox, self.difference_seconds_spinbox = QSpinBox(), DecimalSpinBox()
        self.difference_steps_spinbox.setRange(1, 99999)
        self.difference_seconds_spinbox.setRange(0.1, 1e7)
        self.difference_seconds_spinbox.setDecimals(1)
        self.difference_seconds_spinbox.setValue(60)
        self.difference_over_combo = QComboBox()
        self.difference_over_combo.addItems(["images", "seconds"])
        self.difference_over_combo.currentIndexChanged.connect(self._follow_difference)
        for widget, name in (
            (self.difference_steps_spinbox, "How many images before"),
            (self.difference_seconds_spinbox, "How many seconds before"),
            (self.difference_over_combo, "Images or seconds"),
        ):
            widget.setAccessibleName(name)
            widget.setToolTip(
                "How far before the image the one is that is subtracted: so many images,\n"
                "or the one nearest to so many seconds"
            )
        for box in (self.difference_steps_spinbox, self.difference_seconds_spinbox):
            box.setKeyboardTracking(False)
            may_be_narrow(box)
        self._over_words = block.add_row("How far back", beside(
            (self.difference_steps_spinbox, 1), (self.difference_seconds_spinbox, 1), self.difference_over_combo
        ))

        self.difference_base_edit = PathEdit()
        self.difference_base_edit.setAccessibleName("Another image than the first")
        self.difference_base_edit.setPlaceholderText("The first image")
        self.difference_base_edit.setToolTip(
            "The image all others are compared with, of any folder: type, paste or\n"
            "choose it. Empty for the first in time, at each frequency."
        )
        browse = link_button("Choose…", self._browse_base, flush=True)
        browse.setToolTip("Choose the image that the others are compared with")
        self.difference_base_edit.textChanged.connect(self._say_difference)
        self._base_words = block.add_row("Or another", beside((self.difference_base_edit, 1), browse))

        # For coronagraph images, as in the main window
        self.radial_combo = QComboBox()
        offer(self.radial_combo, [(name, mode, RADIAL_KEPT_AS[mode]) for mode, (name, _unit) in MODES.items()])
        self.radial_combo.setToolTip(
            "Even out the fall-off of a coronagraph image with distance: divided by the median\n"
            "brightness at each distance from the Sun, or in standard deviations (σ) from it"
        )
        self.radial_combo.currentIndexChanged.connect(self._follow_difference)
        self._radial_words = block.add_row("Fall-off", self.radial_combo)
        self.background_check = QCheckBox("Subtract background")
        self.background_check.setToolTip(
            "Draw each image less the background stored with it (the F corona, stray light),\n"
            "which leaves the K corona"
        )
        self.background_check.toggled.connect(self._follow_difference)
        block.body.addWidget(self.background_check)
        self._has_background = False
        self._settle_look()

    def _follow_difference(self, *_):
        kind, painted = self._difference(), self._paints_composite()
        self._difference_block.setVisible(not painted)
        by_seconds = self.difference_over_combo.currentText() == "seconds"
        self.show_row(self._over_words, kind == "running")
        self.difference_steps_spinbox.setVisible(not by_seconds)
        self.difference_seconds_spinbox.setVisible(by_seconds)
        self.show_row(self._base_words, kind in ("base", "ratio"))
        radial, background = self.radial_combo.currentIndex() > 0, self.background_check.isChecked()
        filters = of_coronagraph(self._instrument) or radial or background
        self.show_row(self._radial_words, of_coronagraph(self._instrument) or radial)
        self.background_check.setVisible(self._has_background or background)
        self._difference_block.set_title("Difference and filters" if filters else "Difference")
        self._say_difference()
        self.colormap_combo.offer(RADIO_COLORMAPS if kind == "none" else DIFFERENCE_COLORMAPS)
        self._follow_colours()

    def _offer_for_instrument(self, instrument=None, background=False):
        """Offer the preset of the images' ``instrument``, if there is one; the
        radial filter for a coronagraph's and the background for images that
        carry one, and each of these while it is on."""
        self._instrument, self._has_background = instrument, background
        if instrument:
            self.preset_button.setText(f"As the main window opens {get_preset(*instrument).label}")
        self._follow_difference()

    def _difference(self):
        """What the frames show of their images: "none" where a composite has
        their place."""
        return "none" if self._paints_composite() else self.difference_combo.currentData()

    def _difference_said(self):
        """What a frame shows of its image, "minus the image before"; "" for the image itself."""
        if self._difference() == "none":
            return ""
        said = self.difference_combo.currentText().lower()
        return said.replace("the first", "another") if self.difference_base_edit.text().strip() else said

    def _say_difference(self, *_):
        """What is set in the block, for beside its title while it is closed."""
        said = [
            self._difference_said(),
            clause(self.radial_combo.currentText()) if self.radial_combo.currentIndex() > 0 else "",
            "background subtracted" if self.background_check.isChecked() else "",
        ]
        self._difference_block.set_aside(", ".join(filter(None, said)) or "none")

    def _difference_options(self):
        """What the video's options say of it (see frame_difference.asked_of)."""
        kind = self._difference()
        if kind == "none":
            return {"difference": kind}
        if kind != "running":
            return {"difference": kind, "difference_base": self.difference_base_edit.text().strip()}
        if self.difference_over_combo.currentText() == "seconds":
            return {"difference": kind, "difference_seconds": self.difference_seconds_spinbox.value()}
        return {"difference": kind, "difference_steps": self.difference_steps_spinbox.value()}

    def _browse_base(self):
        typed = cube_of(self.difference_base_edit.text().strip())[0]
        if self.remote is not None:
            path = self._pick_remote("file", posixpath.dirname(typed) or self.input_directory_edit.text().strip())
        else:
            title = "Divided by which image?" if self._difference() == "ratio" else "Minus which image?"
            path = choose_image(self, title, self.get_smart_start_directory(typed))
        if path:
            self.difference_base_edit.setText(path)

    def _settle_look(self):
        """The colours and the range that are set are those of what is chosen as
        Difference: so they are after settings were taken over."""
        self._look, self._looks = LOOKS[self.difference_combo.currentData()], {}

    def _change_look(self, *_):
        """The user went over to a difference, to a ratio or back: to the colours
        and the range that had here last, or has in the main window at first (a
        range of the images themselves has no change in it)."""
        before, self._look = self._look, LOOKS[self.difference_combo.currentData()]
        if self._look == before:
            return
        self._looks[before] = {name: self._value_of(name) for name in LOOK_SETTINGS}
        if self._look in self._looks:
            self._apply_values(self._looks[self._look])
        elif self._look == "image":
            self._apply_values(self._look_with(*usual_look()))
        else:
            self._show_look_of_change()

    def _look_with(self, stretch, colormap, gamma):
        """The values of LOOK_SETTINGS of images in these colours, with the
        range a new window finds."""
        at_first = {**self._defaults["widgets"], "range_rule": self._defaults["range_rule"]}
        look = {name: at_first[name] for name in LOOK_SETTINGS}
        return {**look, "stretch_combo": stretch, "colormap_combo": colormap, "gamma_spinbox": gamma}

    def _show_look_of_change(self):
        """The colours and the range that a difference opens with in the main
        window, found in the frames."""
        stretch, colormap, gamma = difference_look(self._look == "ratio")
        self.colormap_combo.setCurrentText(colormap)
        self.stretch_combo.setCurrentText(stretch)
        self.gamma_spinbox.setValue(gamma)
        self._set_range_mode(GLOBAL if self.range_mode == FIXED else self.range_mode, DIFFERENCE_RANGE)

    # ---------- Unit and coordinates ----------

    def _make_coordinates_block(self):
        block = self._coordinates_block = self.add_block("Unit and coordinates", "coordinates")
        self.unit_combo = QComboBox()
        offer(self.unit_combo, (("As in the images", "native"), ("K", "k"), ("Jy/beam", "jy")))
        self.unit_combo.setToolTip(UNIT_TIP)
        self.unit_combo.activated.connect(self._change_unit)
        block.add_row("Unit", self.unit_combo)
        self.coordinates_combo = QComboBox()
        offer(self.coordinates_combo, (
            ("As in the images", "native"), ("Solar XY", "hpc", "Helioprojective (Solar XY)"), ("RA/Dec", "radec"),
        ))
        self.coordinates_combo.setToolTip(
            "Every frame in these coordinates: images in the others are converted, as\n"
            "RA/Dec | Solar XY in the main window does (solar north is up then), each\n"
            "once while this window is open"
        )
        block.add_row("Coordinates", self.coordinates_combo)
        self.wcs_coords_check = QCheckBox("Coordinates on the axes")
        self.wcs_coords_check.setChecked(True)
        self.wcs_coords_check.setToolTip(
            "Right ascension and declination, or Solar X and Y; pixels where the\n"
            "images have no coordinates. Off: the picture alone, larger."
        )
        block.body.addWidget(self.wcs_coords_check)
        for signal in (
            self.coordinates_combo.currentIndexChanged, self.unit_combo.currentIndexChanged, self.wcs_coords_check.toggled
        ):
            signal.connect(self._say_coordinates)
        self._say_coordinates()

    def _say_coordinates(self, *_):
        chosen = [combo for combo in (self.unit_combo, self.coordinates_combo) if combo.isEnabled() and combo.currentIndex()]
        said = [combo.currentText() for combo in chosen]
        said += [] if self.wcs_coords_check.isChecked() else ["no axes"]
        self._coordinates_block.set_aside(", ".join(said) or "as in the images")

    _unit = "native"  # what the numbers that were typed are in

    def _change_unit(self, *_):
        """The user has chosen another unit: the range and the levels of contours that
        were typed go with the values of the image that is seen, as in the main window."""
        before, self._unit = self._unit, self.unit_combo.currentData()
        typed = self._typed_in_unit()
        if before == self._unit or not typed:
            return
        self._preview_timer.stop()  # (not with the numbers of before)
        try:
            factor = self._reference_job(unit_apart, before, self._unit, quiet=True)
        except Cancelled:
            factor = None
        if factor is None:
            self.banner.say(
                "The range and the contour levels that were typed are the same numbers still: "
                f"{file_name(self.reference_image)} cannot be converted", "warning")
        else:
            for numbers, put in typed:
                put([in_other_unit(number, factor) for number in numbers])
        self.schedule_preview()

    def _typed_in_unit(self):
        """What was typed in the unit of the images: [(its numbers, what puts others in
        their place)]."""
        typed = []
        if not self._paints_composite() and not uses_rms(self.stokes_combo.currentText()):
            if self.range_mode == FIXED and self._look != "ratio":
                typed.append(((self.vmin_spinbox.value(), self.vmax_spinbox.value()), self._set_fixed_range))
            if self._held_range is not None and self._look != "ratio":
                typed.append((self._held_range, partial(setattr, self, "_held_range")))
            for look, had in self._looks.items():
                if look not in ("ratio", self._look) and had["range_mode_combo"] == RANGE_MODES[FIXED]:
                    names = "vmin_spinbox", "vmax_spinbox"
                    typed.append(([had[name] for name in names], lambda numbers, had=had: had.update(zip(names, numbers))))
        for layer in self.contour_layers:
            if layer["source"] == "same" and layer["level_type"] == "absolute" and not uses_rms(layer["stokes"]):
                typed += [(layer[levels], partial(layer.__setitem__, levels)) for levels in ("pos_levels", "neg_levels")]
        return typed

    def _offer_conversions(self, facts):
        """Grey the coordinates and units that none of the images can be
        converted to. ``facts``: a frame_data.ImageFacts for each kind of
        image there is (none: not known yet)."""
        on_sky = not facts or any(one.coordinates != "other" for one in facts)
        for index in range(1, self.coordinates_combo.count()):
            set_item_enabled(
                self.coordinates_combo,
                index,
                on_sky,
                "The images have no coordinates on the sky to convert",
            )
        for index in range(1, self.unit_combo.count()):
            reasons = [why_no_unit(self.unit_combo.itemData(index), one.unit) for one in facts]
            why = reasons[0] if reasons and all(reasons) else ""
            set_item_enabled(self.unit_combo, index, not why, f"The image {why}")
        has_unit = self._paints_composite() or not uses_rms(self.stokes_combo.currentText())
        enable_with_reason(self.unit_combo, has_unit, UNIT_TIP, "Ratios (L/I, V/I…) and the angle have no unit to choose")
        self._say_coordinates()

    # ---------- Reading an image, off this process ----------

    def _reference_job(self, job, *args, path=None, frames=False, quiet=False):
        """``job(path, options, *args)`` (a function of creator) on the image
        ``path``, else that of the frame shown, in the worker process, given the
        video's ``files``, too, with ``frames``; None if it can't be read (and a
        message) or was cancelled. With ``quiet`` there is no message, and
        Cancelled is raised: for one who goes on without what can't be read."""
        path, options = path or self.reference_image, self._video_options()
        try:
            # (with it, the image subtracted from it in a difference movie)
            files, _ = self._video_files(options)
            subtracted = options.pop("difference_files", None)
            if subtracted and path in files:
                options["difference_files"] = [subtracted[files.index(path)]]
            if self.remote is not None:
                # On the server: its local copy (fetched now if need be)
                def copy_of(image):
                    return self.remote.cached(image, ask=False) or image

                wanted = [path, *options.get("difference_files", ())]
                local = self._fetch_now(wanted, "the image", needed=not quiet)
                if local is None:
                    return None
                path, *subtracted = (local.get(p) or copy_of(p) for p in wanted)
                if subtracted:
                    options["difference_files"] = subtracted
                # (what the region was chosen on the preview has fetched, and the first frame)
                files, options = localize(files if frames else [], options, copy_of)
            more = {"files": files} if frames else {}
            return run_in_background(
                self, f"Reading {file_name(path)}…", job, path, options, *args, **more
            )
        except ValueError as e:
            if not quiet:
                self.banner.say(str(e))
        except Cancelled:
            if quiet:
                raise
        return None

    def _top_label(self, label):
        """The name of a row that can have several lines stands at its first."""
        label.setFixedHeight(CONTROL_HEIGHT)
        self._rows.setAlignment(label, Qt.AlignTop)
