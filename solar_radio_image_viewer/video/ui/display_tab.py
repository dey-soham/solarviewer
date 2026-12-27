"""
Display tab: colours, range, stretch, size, coordinates and unit.
"""

import posixpath

from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QMessageBox,
    QPushButton,
    QSpinBox,
)
import matplotlib.pyplot as plt

from ...core.presets import get_preset, resolve_cmap
from ...processing.colormaps import ensure_solar_colormaps
from ...processing.instruments import of_coronagraph
from ...processing.planes import cube_of
from ...processing.radial_filter import MODES
from ...ui.background import Cancelled, run_in_background
from ...ui.looks import DIFFERENCE_COLORMAPS, RADIO_COLORMAPS, difference_look, usual_look
from ...ui.open_image import choose_image
from ...ui.stretch_combo import StretchCombo
from ...ui.widgets import DecimalSpinBox, NumberEdit, PathEdit, segmented
from ..coordinates import COORDINATE_NAMES, COORDINATES, ConversionError
from ..creator import reference_range
from ..frame_data import UNITS, why_no_unit
from ..remote_video import localize
from ..titles import file_name
from .composite_source import OWN_COLOURS, OWN_RANGES, RANGE_MODES
from .helpers import (
    SIZE_PRESETS,
    controls_row,
    enable_with_reason,
    form_group,
    hint,
    same_width,
    set_item_enabled,
    tab_page,
)

# The main window's names of the ranges it finds: (text, mode of
# processing.ranges.compute_range, what it spans)
RANGES = (
    ("Auto", "minmax", "its minimum to its maximum"),
    ("1–99%", "p1_99", "its 1st to its 99th percentile"),
    ("0.1–99.9%", "p01_999", "its 0.1 to its 99.9 percentile"),
)

FIXED, PER_FRAME, GLOBAL = range(3)  # range_mode_combo's items

# What a frame shows of its image: (text, options["difference"]). Saved
# settings have the texts, of which the first word counts
DIFFERENCES = (
    ("None", "none"),
    ("Running (each frame minus the one before)", "running"),
    ("Base (each frame minus the base)", "base"),
    ("Ratio (each frame divided by the base)", "ratio"),
)
# Whose colours and range that has, and the controls these are in
LOOKS = {"none": "image", "running": "difference", "base": "difference", "ratio": "ratio"}
LOOK_WIDGETS = (
    "colormap_combo", "stretch_combo", "gamma_spinbox", "range_mode_combo", "vmin_spinbox", "vmax_spinbox",
    "lower_percentile_spinbox", "upper_percentile_spinbox",
)
OF_CHANGE = 0.1, 99.9  # the percentiles of a difference (ui.looks.DIFFERENCE_RANGE)


class DisplayTabMixin:
    """Display tab: colours, range, stretch, size, coordinates and unit. Mixed into VideoCreationDialog."""

    def _create_display_tab(self):
        """Display tab: colormap, stretch, range, frame size, coordinates. Returns the tab's scroll area."""
        scroll, layout = tab_page()
        self._create_visualization_group(layout)
        self._create_range_group(layout)
        self._create_size_group(layout)
        self._create_coordinates_group(layout)
        layout.addStretch()
        self.stretch_combo.currentIndexChanged.connect(self._follow_display_choices)
        self.range_mode_combo.currentIndexChanged.connect(self._follow_display_choices)
        self._follow_display_choices()
        return scroll

    def _create_visualization_group(self, layout):
        _, form = form_group("Visualization", layout)

        self.colormap_combo = QComboBox()
        ensure_solar_colormaps()
        self._offer_colormaps(RADIO_COLORMAPS)
        self.colormap_combo.setMaxVisibleItems(18)
        self.colormap_combo.setToolTip(
            "Colours from the lowest value to the highest: the usual ones first,\n"
            "then all others by name (…_r runs the other way). Type a name to go to it."
        )
        form.addRow(hint("Colormap"), self.colormap_combo)

        self.stretch_combo = StretchCombo()
        form.addRow(hint("Stretch"), self.stretch_combo)

        self.gamma_spinbox = DecimalSpinBox()
        self.gamma_spinbox.setRange(0.1, 10.0)
        self.gamma_spinbox.setSingleStep(0.1)
        self.gamma_spinbox.setValue(1.0)
        form.addRow(hint("Gamma"), self.gamma_spinbox)

        self._instrument = None  # the images', as processing.instruments.detect_instrument tells it
        self.preset_button = QPushButton()
        self.preset_button.setToolTip(
            "The colormap, the stretch and the range the main window draws these images\n"
            "with: the range worked out for the frame shown, for all frames"
        )
        self.preset_button.clicked.connect(lambda: self.apply_instrument_preset(*self._instrument))
        self._preset_row = controls_row(self.preset_button, stretch=True)
        form.addRow(hint("Preset"), self._preset_row)

        self._create_difference_rows(form)

        # For coronagraph images, as in the main window
        self.radial_combo = QComboBox()
        for mode, (name, _unit) in MODES.items():
            self.radial_combo.addItem(name, mode)
        self.radial_combo.setToolTip(
            "Flatten the radial fall-off of a coronagraph image: divide by the median\n"
            "brightness at each distance from the Sun, or show the departure from it\n"
            "in standard deviations"
        )
        form.addRow(hint("Radial filter"), self.radial_combo)
        self.background_check = QCheckBox("Subtract the F corona and stray light")
        self.background_check.setToolTip(
            "Draw each image less the background stored with it, leaving the K corona"
        )
        form.addRow(hint("Background"), self.background_check)
        self._visualization_form = form
        self._offer_for_instrument()
        # (what a composite has no use for, and what is said of it otherwise)
        self._of_one_image = {
            widget: widget.toolTip()
            for widget in (
                self.colormap_combo, self.stretch_combo, self.preset_button, self.difference_combo,
                self.radial_combo, self.background_check,
            )
        }

        self._settle_look()

        self.colorbar_check = QCheckBox("Show colorbar")
        self.colorbar_check.setChecked(True)
        self.colorbar_check.setToolTip("The colours and the values they stand for, beside the image")
        form.addRow(hint(""), self.colorbar_check)

    def _create_difference_rows(self, form):
        self.difference_combo = QComboBox()
        for text, kind in DIFFERENCES:
            self.difference_combo.addItem(text, kind)
        self.difference_combo.setToolTip(
            "Show what changes, as Image > Difference does in the main window: each\n"
            "image less another of its frequency, laid on it by the Sun. Auto ranges\n"
            "reach as far to both sides of no change. The base is no frame, nor is an\n"
            "image with none before it. Contours and the line plot stay those of the\n"
            "images themselves."
        )
        self.difference_combo.currentIndexChanged.connect(self._follow_display_choices)
        self.difference_combo.activated.connect(self._change_look)
        form.addRow(hint("Difference"), self.difference_combo)

        self.difference_steps_spinbox, self.difference_seconds_spinbox = QSpinBox(), DecimalSpinBox()
        self.difference_steps_spinbox.setRange(1, 99999)
        self.difference_seconds_spinbox.setRange(0.1, 1e7)
        self.difference_seconds_spinbox.setDecimals(1)
        self.difference_seconds_spinbox.setValue(60)
        self.difference_over_combo = QComboBox()
        self.difference_over_combo.addItems(["images", "seconds"])
        self.difference_over_combo.currentIndexChanged.connect(self._follow_display_choices)
        for widget in (self.difference_steps_spinbox, self.difference_seconds_spinbox, self.difference_over_combo):
            widget.setToolTip(
                "How far before the image the one is that is subtracted: so many images,\n"
                "or the one nearest to so many seconds"
            )
        for box in (self.difference_steps_spinbox, self.difference_seconds_spinbox):
            box.setKeyboardTracking(False)
        self._over_row = controls_row(
            (self.difference_steps_spinbox, 1), (self.difference_seconds_spinbox, 1), self.difference_over_combo
        )
        form.addRow(hint("Over"), self._over_row)

        self.difference_base_edit = PathEdit()
        self.difference_base_edit.setPlaceholderText("The first image in time")
        self.difference_base_edit.setToolTip(
            "The image all others are compared with, of any folder: type, paste or\n"
            "choose it. Empty for the first in time, at each frequency."
        )
        browse = QPushButton("Browse…")
        browse.setToolTip("Choose the base")
        browse.clicked.connect(self._browse_base)
        self._base_row = controls_row((self.difference_base_edit, 1), browse)
        form.addRow(hint("Base"), self._base_row)

    def _offer_colormaps(self, first):
        """List all colormaps, those named ``first`` before the others."""
        combo = self.colormap_combo
        names = [combo.itemText(index) for index in range(combo.count())]
        if names[: len(first)] == list(first):
            return
        shown, was_blocked = combo.currentText(), combo.blockSignals(True)
        combo.clear()
        combo.addItems(first)
        combo.insertSeparator(combo.count())
        combo.addItems(sorted(({*plt.colormaps(), *names} - {*first, ""}), key=str.lower))
        if shown:
            combo.setCurrentText(shown)
        combo.blockSignals(was_blocked)

    def _create_range_group(self, layout):
        _, form = form_group("Range scaling", layout)

        self.range_mode_combo = QComboBox()
        self.range_mode_combo.addItems(["Fixed range", "Auto per frame", "Global auto"])
        self.range_mode_combo.setCurrentIndex(PER_FRAME)
        self._range_mode_tip = (
            "Fixed range: the values below, in every frame\n"
            "Auto per frame: each frame between percentiles of its own values, so\n"
            "faint frames show too, and the brightness is not comparable\n"
            "Global auto: one range for all frames, from their percentiles"
        )
        form.addRow(hint("Mode"), self.range_mode_combo)

        # (the words between the boxes of Values, Percentiles and Size take
        # one width, so the boxes line up from row to row)
        self._pair_words = [hint(text) for text in ("Min", "Low", "Width", "Max", "High", "Height")]
        same_width(*self._pair_words[:3])
        same_width(*self._pair_words[3:])

        self.vmin_spinbox, self.vmax_spinbox = NumberEdit(0), NumberEdit(3000)
        for edit in (self.vmin_spinbox, self.vmax_spinbox):
            edit.editingFinished.connect(self._order_range)
        form.addRow(
            hint("Values"),
            controls_row(self._pair_words[0], (self.vmin_spinbox, 1), self._pair_words[3], (self.vmax_spinbox, 1)),
        )

        self._range_buttons = []
        for text, mode, _ in RANGES:
            button = QPushButton(text)
            button.clicked.connect(lambda _=False, m=mode: self.fix_range(m))
            self._range_buttons.append(button)
        form.addRow(hint("Set from"), controls_row(segmented(self._range_buttons), "of the frame shown", stretch=True))

        def percentile(value):
            box = DecimalSpinBox()
            box.setRange(0, 100)
            box.setDecimals(1)
            box.setSingleStep(0.5)
            box.setSuffix("%")
            box.setValue(value)
            box.setKeyboardTracking(False)
            return box

        self.lower_percentile_spinbox, self.upper_percentile_spinbox = percentile(0), percentile(100)
        form.addRow(
            hint("Percentiles"),
            controls_row(
                self._pair_words[1], (self.lower_percentile_spinbox, 1),
                self._pair_words[4], (self.upper_percentile_spinbox, 1),
            ),
        )

    def _create_size_group(self, layout):
        _, form = form_group("Frame size", layout)

        self.size_preset_combo = QComboBox()
        for text, height in SIZE_PRESETS:
            self.size_preset_combo.addItem(text, height)
        self.size_preset_combo.addItem("Custom")
        self.size_preset_combo.setToolTip(
            "Frame height in pixels; the width follows the image's shape"
        )
        self.size_preset_combo.activated.connect(self._apply_size_preset)
        form.addRow(hint("Preset"), self.size_preset_combo)

        def length(largest):
            box = QSpinBox()
            box.setRange(0, largest)
            box.setSingleStep(10)
            box.setSpecialValueText("Auto")
            box.setSuffix(" px")
            box.setKeyboardTracking(False)
            box.setToolTip(
                "In pixels, made even. Auto follows the image's shape: with both on\n"
                "Auto the longer side is 1,000 px; set one and the other follows. (The\n"
                "key of a composite comes to that beside it.)"
            )
            box.valueChanged.connect(self._follow_size)
            return box

        self.width_spinbox, self.height_spinbox = length(7680), length(4320)
        form.addRow(
            hint("Size"),
            controls_row(
                self._pair_words[2], (self.width_spinbox, 1), self._pair_words[5], (self.height_spinbox, 1)
            ),
        )

    def _create_coordinates_group(self, layout):
        _, form = form_group("Coordinates and unit", layout)

        self.coordinates_combo = QComboBox()
        for key in COORDINATES:
            self.coordinates_combo.addItem(COORDINATE_NAMES[key], key)
        self.coordinates_combo.setToolTip(
            "Show every frame in these coordinates, converting images that are\n"
            "in the other system as the main window's RA/Dec | Solar XY control\n"
            "does (rotated to solar north for helioprojective). Converted images\n"
            "are kept while this window is open, so each is converted once."
        )
        form.addRow(hint("Coordinates"), self.coordinates_combo)

        self.unit_combo = QComboBox()
        for key, name in UNITS.items():
            self.unit_combo.addItem(name, key)
        self.unit_combo.setToolTip(
            "Show every frame in this unit, converting images in the other one as\n"
            "the main window's Jy/beam | K control does (needs their beam and frequency)"
        )
        form.addRow(hint("Unit"), self.unit_combo)

        self.wcs_coords_check = QCheckBox("Show coordinates on the axes")
        self.wcs_coords_check.setChecked(True)
        self.wcs_coords_check.setToolTip(
            "Right ascension and declination, or Solar X and Y: pixels where the\n"
            "images have no coordinates. Off: the image alone, larger."
        )
        form.addRow(hint(""), self.wcs_coords_check)

    # ---------- What means something, for the choices and the images ----------

    def _follow_display_choices(self, *_):
        """Enable what the stretch and the range mode use, and one image but not
        a composite, with tooltips that say why the rest is off."""
        kind = self._difference()
        self._visualization_form.show_row(self._over_row, kind == "running")
        self._visualization_form.show_row(self._base_row, kind in ("base", "ratio"))
        by_seconds = self.difference_over_combo.currentText() == "seconds"
        self.difference_steps_spinbox.setVisible(not by_seconds)
        self.difference_seconds_spinbox.setVisible(by_seconds)
        self._offer_colormaps(RADIO_COLORMAPS if kind == "none" else DIFFERENCE_COLORMAPS)
        painted, stretch = self._paints_composite(), self.stretch_combo.currentText()
        for widget, tip in self._of_one_image.items():
            enable_with_reason(widget, not painted, tip, OWN_COLOURS)
        if not painted:
            enable_with_reason(
                self.preset_button, kind == "none", self._of_one_image[self.preset_button],
                "For the images themselves: a difference has colours and a range of its own",
            )
        enable_with_reason(
            self.gamma_spinbox,
            stretch == "power" and not painted,
            "The power: below 1 brings out faint features, above 1 bright ones",
            OWN_COLOURS if painted else "Used by the Power stretch only",
        )
        over = self._shows_composite() and not painted
        self.colorbar_check.setText("Show key" if painted else "Show colorbar and key" if over else "Show colorbar")
        self.colorbar_check.setToolTip(
            "The colours of the images, how long after the frame's time each was\n"
            "observed and what its colour is full at, beside the picture"
            if painted
            else "The colours and the values they stand for, beside the image"
        )
        own = "ZScale finds its own range in each frame" if stretch == "zscale" else ""
        own = OWN_RANGES if painted else own
        mode = self.range_mode_combo.currentIndex()
        enable_with_reason(
            self.range_mode_combo, painted or not own, RANGE_MODES if painted else self._range_mode_tip, own
        )
        for edit, end in ((self.vmin_spinbox, "lowest"), (self.vmax_spinbox, "highest")):
            enable_with_reason(
                edit,
                mode == FIXED and not own,
                f"The value in the {end} colour, in the video's unit (1.5e-4 is understood)",
                own or "Those of the frame shown: choose Fixed range to set them",
            )
        for button, (_, _, span) in zip(self._range_buttons, RANGES):
            enable_with_reason(
                button, not own, f"Fixed range: the frame shown's, {span}, for all frames", own
            )
        for box, end in ((self.lower_percentile_spinbox, "below"), (self.upper_percentile_spinbox, "above")):
            enable_with_reason(
                box,
                mode != FIXED and not own,
                f"The share of the pixels {end} which values get the {'lowest' if end == 'below' else 'highest'}\n"
                "colour: 0–100% spans the minimum to the maximum",
                own or "Used by the Auto modes",
            )

    def _offer_for_instrument(self, instrument=None, background=False):
        """Show the preset of the images' ``instrument``, if there is one; the
        radial filter for a coronagraph's and the background for images that
        carry one, and each of these while it is on."""
        form = self._visualization_form
        self._instrument = instrument
        if instrument:
            self.preset_button.setText(get_preset(*instrument).label)
        form.show_row(self._preset_row, bool(instrument))
        form.show_row(self.radial_combo, of_coronagraph(instrument) or self.radial_combo.currentIndex() > 0)
        form.show_row(self.background_check, background or self.background_check.isChecked())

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

    # ---------- Differences ----------

    def _difference(self):
        """What the frames show of their images: "none" where a composite has
        their place."""
        return "none" if self._paints_composite() else self.difference_combo.currentData()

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
            path = choose_image(self, "Choose the base", self.get_smart_start_directory(typed))
        if path:
            self.difference_base_edit.setText(path)

    def _settle_look(self):
        """The colours and the range in the controls are those of what is chosen
        as Difference: so they are after settings were taken over."""
        self._look, self._looks = LOOKS[self.difference_combo.currentData()], {}

    def _change_look(self, *_):
        """The user went over to a difference, to a ratio or back: to the colours
        and the range that had here last, or has in the main window at first (a
        range of the images themselves has no change in it)."""
        before, self._look = self._look, LOOKS[self.difference_combo.currentData()]
        if self._look == before:
            return
        values = self._settings_state()["widgets"]
        self._looks[before] = {name: values[name] for name in LOOK_WIDGETS}
        if self._look in self._looks:
            self._apply_widget_values(self._looks[self._look])
        elif self._look == "image":
            self._apply_widget_values(self._look_with(*usual_look()))
        else:
            self._show_look_of_change()

    def _look_with(self, stretch, colormap, gamma):
        """The values of LOOK_WIDGETS of images in these colours, with the
        range a new window finds."""
        look = {name: self._defaults["widgets"][name] for name in LOOK_WIDGETS}
        return {**look, "stretch_combo": stretch, "colormap_combo": colormap, "gamma_spinbox": gamma}

    def _show_look_of_change(self):
        """The colours and the range that a difference opens with in the main
        window, found in each frame."""
        stretch, colormap, gamma = difference_look(self._look == "ratio")
        self.colormap_combo.setCurrentText(colormap)
        self.stretch_combo.setCurrentText(stretch)
        self.gamma_spinbox.setValue(gamma)
        for box, share in zip((self.lower_percentile_spinbox, self.upper_percentile_spinbox), OF_CHANGE):
            box.setValue(share)
        if self.range_mode_combo.currentIndex() == FIXED:
            self.range_mode_combo.setCurrentIndex(PER_FRAME)

    # ---------- Range ----------

    def _order_range(self):
        """The lower of the two values typed is the minimum."""
        low, high = self.vmin_spinbox.value(), self.vmax_spinbox.value()
        if low > high:
            self.vmin_spinbox.setValue(high)
            self.vmax_spinbox.setValue(low)

    def _set_fixed_range(self, limits):
        self.range_mode_combo.setCurrentIndex(FIXED)
        for edit, value in zip((self.vmin_spinbox, self.vmax_spinbox), limits):
            edit.setValue(value)
        self.schedule_preview()

    def _show_range_of_frame(self, limits):
        """In an Auto mode, Min and Max say what the frame shown spans (and a
        Fixed range chosen next starts from it)."""
        if limits is None or self.range_mode_combo.currentIndex() == FIXED:
            return
        for edit, value in zip((self.vmin_spinbox, self.vmax_spinbox), limits):
            edit.blockSignals(True)
            edit.setValue(value)
            edit.blockSignals(False)

    def fix_range(self, mode):
        """Fix the range of all frames at that of the frame shown, found as
        ``mode`` says (see RANGES)."""
        limits = self._shown_range(mode)
        if limits is not None:
            self._set_fixed_range(limits)

    def apply_instrument_preset(self, instrument, variant):
        """The main window's preset: colormap, stretch, gamma and range."""
        preset = get_preset(instrument, variant)
        limits = preset.range if isinstance(preset.range, tuple) else self._shown_range(preset.range)
        if limits is None:
            return
        self.colormap_combo.setCurrentText(resolve_cmap(preset, self.colormap_combo.currentText()))
        self.stretch_combo.setCurrentText(preset.stretch)
        if preset.gamma is not None:
            self.gamma_spinbox.setValue(preset.gamma)
        self._set_fixed_range(limits)

    def _shown_range(self, mode):
        """(vmin, vmax) of the frame shown, found as ``mode`` says; None (and
        a message) if there is none."""
        if not self._preview_files:
            self.show_status_message("There is no frame yet: choose the images on the Input tab")
            return None
        drawn = self._preview_geometry
        if drawn and (drawn["image"], drawn["asked"]) == (self.reference_image, self._region_asked()):
            return self._reference_job(reference_range, mode, 0, drawn["shown"])  # (exactly what is seen)
        return self._reference_job(reference_range, mode, frames=True)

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
                title = "Cannot convert" if isinstance(e, ConversionError) else "Could not read the image"
                QMessageBox.warning(self, title, str(e))
        except Cancelled:
            if quiet:
                raise
            self.preview_panel.show_idle("Cancelled")
        return None

    # ---------- Frame size ----------

    def _apply_size_preset(self, index):
        height = self.size_preset_combo.itemData(index)
        if height is not None:
            self.width_spinbox.setValue(0)
            self.height_spinbox.setValue(height)
        self._follow_size()

    def _follow_size(self, *_):
        """Name the preset that Width and Height are, or Custom."""
        custom = self.size_preset_combo.count() - 1
        index = -1
        if self.width_spinbox.value() == 0:
            index = self.size_preset_combo.findData(self.height_spinbox.value())
        self.size_preset_combo.setCurrentIndex(index if index >= 0 else custom)
