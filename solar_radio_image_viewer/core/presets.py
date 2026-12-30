"""
Display presets: automatic display ranges and per-instrument presets.

Everything is driven by the tables below:

- ``AUTO_RANGES``: display-range modes that keep the current colormap/stretch.
- ``INSTRUMENTS``: colormap, stretch, gamma and range per instrument/variant.

An image that no preset is for opens with the look chosen in Preferences
(ui/looks.py).

To add an instrument, add an ``Instrument`` to ``INSTRUMENTS`` (it shows up
among the looks of instruments, in the list of colormaps and in the finder, by
itself) and, if it should be applied automatically on load, a rule in
``detect_instrument`` (processing/instruments.py).
"""

import logging
from dataclasses import dataclass, replace
from functools import partial
from typing import Dict, Optional, Tuple, Union

import matplotlib
import numpy as np

from ..dialogs.form import readable_number
from ..processing.colormaps import ensure_solar_colormaps
from ..processing.image_data import default_rms_box
from ..processing.instruments import WAVELENGTHS, colormap_of, detect_instrument
from ..processing.ranges import display_range, range_found
from ..processing.stokes import uses_rms
from ..ui.busy import busy
from ..ui.looks import as_shown, difference_look, usual_look
from ..ui.searchable_combobox import Look, colormap_name
from ..ui.stretch_combo import stretch_name

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Display ranges
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class AutoRange:
    name: str  # in the menu Image > Range, on its button and in the status line
    tip: str
    shortcut: Optional[str] = None


# Order here is the order in the menu Image > Range. The first three have a
# button on the page Display.
AUTO_RANGES = {
    "minmax": AutoRange("Full", "From the lowest value in the image to the highest", "F5"),
    "p1_99": AutoRange("1–99%", "Without the faintest 1% and the brightest 1% of the pixels", "F6"),
    "p01_999": AutoRange("0.1–99.9%", "Without the faintest 0.1% and the brightest 0.1% of the pixels", "F7"),
    "p5_95": AutoRange("5–95%", "Without the faintest 5% and the brightest 5% of the pixels"),
    # What pictures in the EUV open in, and a composite draws them in
    "above_0": AutoRange(
        "1–99.7% above 0", "Of the pixels above 0, without the faintest 1% and the brightest 0.3%: for pictures of the Sun's disk"
    ),
    "median_rms": AutoRange(
        "Median ± 3 × noise", "From three times the noise below the median to three times above it. The noise is that in the noise box"
    ),
}

# --------------------------------------------------------------------------
# Instrument presets
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Preset:
    label: str
    # compute_range mode or fixed range; None: the usual one of what its filters leave
    range: Union[str, Tuple[float, float], None]
    stretch: str
    cmap: str  # preferred colormap
    fallback_cmap: Optional[str]  # used if cmap is missing; None keeps current
    gamma: Optional[float] = 1.0  # None keeps the current gamma
    # Display choices a preset makes; the coronagraph presets leave both
    # off (the user turns them on, in the menu Image)
    radial: str = "off"  # radial filter for display (core/radial_filter.py)
    background: bool = False  # draw the image less the background plane it carries, if any


@dataclass(frozen=True)
class Instrument:
    presets: Dict[Union[int, str], Preset]
    default_variant: Optional[Union[int, str]] = None
    # Used for variants not in ``presets`` (otherwise ``default_variant``)
    unknown_variant: Optional[Preset] = None
    offered: bool = True  # among the looks of instruments


def _aia(wavelength, stretch="sqrt", gamma=None):
    return Preset(
        f"AIA {wavelength} Å",
        "above_0",
        stretch,
        colormap_of("AIA", wavelength),
        None,
        gamma,
    )


# What a magnetograph's image shows (processing.image_meta.magnetograph_shows)
# and how it is drawn: the field in one range for all, the brightness of the
# disc and its velocity, which has the spacecraft's own in it, in the range
# they fill
_MAGNETOGRAPH = {
    "MAGNETOGRAM": ("magnetogram", (-1000, 1000), "gray"),
    "CONTINUUM": ("continuum", "p01_999", "gray"),
    "VELOCITY": ("Doppler velocity", "p1_99", "RdBu_r"),
}


def _magnetograph(name, **more):
    return Instrument(
        {
            shows: Preset(f"{name} {words}", limits, "linear", cmap, "gray")
            for shows, (words, limits, cmap) in _MAGNETOGRAPH.items()
        },
        default_variant="MAGNETOGRAM",
        **more,
    )


INSTRUMENTS = {
    "AIA": Instrument(
        {
            94: _aia(94, "arcsinh"),
            131: _aia(131),
            171: _aia(171),
            193: _aia(193),
            211: _aia(211),
            304: _aia(304, "arcsinh"),
            335: _aia(335, "power", 0.3),
            1600: _aia(1600, "power", 0.55),
            1700: _aia(1700, "power", 0.7),
            4500: _aia(4500, "linear"),
        },
        default_variant=171,
    ),
    "HMI": _magnetograph("HMI"),
    # (drawn as HMI's, whose looks are offered)
    "MDI": _magnetograph("MDI", offered=False),
    "EIT": Instrument(
        {
            w: Preset(f"SOHO EIT {w} Å", "above_0", "sqrt", colormap_of("EIT", w), "inferno")
            for w in WAVELENGTHS["EIT"]
        },
        default_variant=171,
    ),
    "LASCO": Instrument(
        {
            # The corona falls off 15-fold across the field: what its fall
            # hides is for the radial filter, which the user turns on
            d: Preset(f"SOHO LASCO {d}", "p1_99", "sqrt", colormap_of("LASCO", d), "afmhot")
            for d in ("C2", "C3")
        },
        default_variant="C2",
    ),
    "IRIS": Instrument(
        {
            w: Preset(f"IRIS SJI {w} Å", "above_0", "sqrt", colormap_of("IRIS", w), "viridis")
            for w in WAVELENGTHS["IRIS"]
        },
        default_variant=1330,
    ),
    "SUVI": Instrument(
        {
            w: Preset(
                f"GOES SUVI {w} Å", "above_0", "sqrt", colormap_of("SUVI", w), "inferno"
            )
            for w in WAVELENGTHS["SUVI"]
        },
        unknown_variant=Preset("GOES SUVI", "above_0", "sqrt", "inferno", "inferno"),
    ),
    "STEREO": Instrument(
        {
            "EUVI": Preset("STEREO EUVI", "above_0", "sqrt", colormap_of("STEREO", "EUVI"), "inferno"),
            "COR1": Preset("STEREO COR1", "p1_99", "sqrt", colormap_of("STEREO", "COR1"), "afmhot"),
            "COR2": Preset("STEREO COR2", "p1_99", "sqrt", colormap_of("STEREO", "COR2"), "afmhot"),
        },
        unknown_variant=Preset("STEREO", "minmax", "linear", "viridis", "viridis"),
    ),
    "GONG": _magnetograph("GONG", offered=False),
}


# What only the presets have is drawn as it is given, be it wider than the data
_AS_GIVEN = {preset.range for one in INSTRUMENTS.values() for preset in one.presets.values()} - set(AUTO_RANGES)


def _normalize_variant(variant):
    if isinstance(variant, str):
        return int(variant) if variant.isdigit() else variant.upper()
    return variant


def get_preset(instrument, variant=None):
    """Look up the ``Preset`` for an instrument and variant (wavelength/detector)."""
    inst = INSTRUMENTS[instrument]
    variant = _normalize_variant(variant)
    if variant in inst.presets:
        return inst.presets[variant]
    if inst.unknown_variant is not None:
        return inst.unknown_variant
    return inst.presets[inst.default_variant]


def resolve_cmap(preset, current_cmap):
    """Return the colormap to use: preferred, else fallback, else current."""
    if preset.cmap not in matplotlib.colormaps:  # (one of sunpy's, if anything)
        ensure_solar_colormaps()
    if preset.cmap in matplotlib.colormaps:
        return preset.cmap
    return preset.fallback_cmap or current_cmap


def format_gamma(gamma):
    """``gamma`` as its box shows it: "1.0", "0.55"."""
    return f"{gamma:.1f}" if round(gamma, 1) == gamma else f"{gamma:.2f}"


# --------------------------------------------------------------------------
# Qt glue
# --------------------------------------------------------------------------


class PresetsMixin:
    """Apply automatic display ranges and instrument presets to a tab.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``about_the_middle``, ``blank_product_note``, ``choose_range``, ``cmap_combo``,
    ``current_header``, ``current_image_data``, ``current_rms_box``, ``difference_of``, ``display_data``,
    ``display_unit``, ``_factor``, ``gamma_entry``, ``imagename``, ``is_ratio``, ``plot_image``, ``put_gamma``,
    ``read_as_it_is``, ``set_range``, ``show_range``, ``show_range_preset``,
    ``show_status_message``, ``source_header``, ``source_path``, ``stretch_combo``, ``update_gamma_slider_state``,
    ``usual_range``, ``vmax_entry``, ``vmin_entry``
    """

    def take_usual_look(self):
        """The controls as an image opens that no preset is for; nothing is
        drawn. Returns its (stretch, colormap, gamma)."""
        look = usual_look()
        self._set_look(*look)
        return look

    def _set_look(self, stretch, cmap, gamma):
        """Put a look on the controls, without signals: their handlers would
        each redraw the image, only for the caller to draw it again."""
        stretch, gamma = as_shown(stretch, gamma)
        for combo, choice in ((self.stretch_combo, stretch), (self.cmap_combo, cmap)):
            combo.blockSignals(True)
            combo.setCurrentText(choice)
            combo.blockSignals(False)
        self.put_gamma(gamma)
        self.update_gamma_slider_state()

    def _current_gamma(self):
        try:
            return float(self.gamma_entry.text())
        except (ValueError, AttributeError):
            return 1.0

    def range_by(self, mode):
        """(vmin, vmax) of what is drawn, by a compute_range mode, and what
        else is to be said of it: of this image, or of all where they are in
        one (image_range.py). That of a difference reaches as far to both
        sides of no change."""
        found = self.one_range.of_all(mode)
        if found is None and self.read_as_it_is is not None:
            return *self._range_of_file(mode), ""
        vmin, vmax, note = found or self._range_found(mode)
        return *self.about_the_middle(vmin, vmax), note

    def _range_of_file(self, mode):
        """The same for an image just converted: found in its file as it is, so that
        it is the same one in every view (an image turned to Solar XY has corners
        without a value), and multiplied as the values are."""
        own = self.read_as_it_is
        vmin, vmax, _found_by = range_found(own.pix, mode, default_rms_box(own.pix.shape))
        times = 1 if uses_rms(own.stokes) or self.is_ratio() else self._factor
        return tuple(end * times for end in display_range(*self.about_the_middle(vmin, vmax)))

    def _range_found(self, mode):
        """range_by's work, of the values as they are."""
        vmin, vmax, found_by = range_found(self.display_data(), mode, self.current_rms_box)
        note = ""
        if found_by == "box_rms":
            note = f"σ = {readable_number((vmax - vmin) / 6)} in the noise box"
        elif found_by == "median_rms":
            note = "σ of the whole image: the noise box has no noise in it"
        elif found_by != mode:
            note = "the whole range, as nearly every pixel has the same value"
        return vmin, vmax, note

    def take_range(self, mode):
        """Put the range by a compute_range mode into its boxes, and mark
        that. Returns (vmin, vmax) as it is to be drawn, and what else is to
        be said of it."""
        vmin, vmax, note = self.range_by(mode)
        in_data = self.set_range(vmin, vmax)
        if in_data and mode in _AS_GIVEN:
            self.show_range(vmin, vmax)
        else:
            # (the plot takes what the boxes show: the range clamped to the data)
            vmin, vmax = in_data or (vmin, vmax)
        self.show_range_preset(mode)
        return vmin, vmax, note

    def range_words(self, vmin, vmax):
        """A display range as the status bar says it."""
        unit = self.display_unit()
        return f"{readable_number(vmin)} to {readable_number(vmax)}{unit and ' ' + unit}"

    def apply_auto_range(self, mode):
        """Set the display range by a compute_range mode, keeping the current
        colormap, stretch and gamma."""
        if self.current_image_data is None:
            return
        self.range_chosen = None if mode == self.usual_range() else mode

        # (also part of a load, so nothing here may stop short of the plot)
        with busy("Setting the display range…", self):
            vmin, vmax, note = self.take_range(mode)
            self.plot_image(
                vmin, vmax, self.stretch_combo.currentText(), self.cmap_combo.currentText(), self._current_gamma()
            )
        if mode in AUTO_RANGES:
            said = f"Range {AUTO_RANGES[mode].name}: {self.range_words(vmin, vmax)}"
            if np.isnan(vmin):
                said, note = self.blank_product_note() or "No range to find: every pixel is blank", ""
            self.show_status_message(f"{said} ({note})" if note else said)

    def apply_instrument_preset(self, instrument, variant=None, vrange=None):
        """Apply an ``INSTRUMENTS`` preset (colormap, stretch, gamma, range);
        ``vrange`` (vmin, vmax) in place of the preset's range."""
        if self.current_image_data is None:
            return

        preset, self.range_chosen = get_preset(instrument, variant), None
        with busy(f"Applying the look of {preset.label}…", self):
            self._apply_preset(preset, vrange)

    def instrument_looks(self):
        """What the list of colormaps offers of the instruments: their colours
        with the stretch and the range. (A difference has a look of its own.)"""
        if self.difference_of() is not None:
            return []
        return [
            Look(preset.label, resolve_cmap(preset, "gray"), partial(self.apply_instrument_preset, name, variant))
            for name, instrument in INSTRUMENTS.items() if instrument.offered
            for variant, preset in instrument.presets.items()
        ]

    def _apply_preset(self, preset, vrange=None):
        self.set_background_subtraction(preset.background, redraw=False)
        self.set_radial_filter(preset.radial, redraw=False)
        rule = None
        if vrange is None:
            rule = preset.range or self.usual_range()
            vmin, vmax, _note = self.range_by(rule)
            in_data = self.set_range(vmin, vmax)
            if preset.range is None:  # (as every range that is found; one of a preset is drawn as it is given)
                vmin, vmax = in_data or (vmin, vmax)
        else:
            vmin, vmax = vrange
        self.show_range_preset(rule)

        gamma = self._current_gamma() if preset.gamma is None else preset.gamma
        cmap = resolve_cmap(preset, self.cmap_combo.currentText())
        if cmap != preset.cmap:
            logger.warning(f"{preset.cmap} colormap not available, using {cmap}")
            self.show_status_message(
                f"The colormap {preset.cmap} is not on this computer: {colormap_name(cmap)} is used"
            )

        self.show_range(vmin, vmax)
        self._set_look(preset.stretch, cmap, gamma)
        stretch, gamma = self.stretch_combo.currentText(), self._current_gamma()  # (Power with 1 is Linear)
        # A redraw still queued from an earlier widget change (schedule_plot)
        # would replace this one with the rounded values in the entry boxes
        if getattr(self, "_plot_timer", None) is not None:
            self._plot_timer.stop()
        self.plot_image(vmin, vmax, stretch, cmap, gamma, interpolation="nearest")
        self.show_status_message(
            f"Look of {preset.label}: {self.range_words(vmin, vmax)}, {colormap_name(cmap)}, {stretch_name(stretch)}"
        )

    def _auto_apply_instrument_preset(self, vrange=None):
        """Apply the preset matching the loaded image (in the range
        ``vrange`` if given, or by the rule the user chose). Returns True if
        one did."""
        match = self._instrument()
        if match is None:
            return False
        preset = get_preset(*match)
        with busy(f"Applying the look of {preset.label}…", self):
            self._apply_preset(replace(preset, range=self.range_chosen or preset.range), vrange)
        return True

    def _instrument(self):
        """What detect_instrument tells of the image. The header of its file says more
        of that than one of a converted copy does."""
        path, header = self.source_path(), getattr(self, "current_header", None)
        if path != self.imagename:
            header = self.source_header()[0] or header
        return detect_instrument(header or {}, path)

    # ------------------------------------------------------------- reset
    def _presets_automatic(self):
        window = self.window()
        return hasattr(window, "auto_preset_act") and window.auto_preset_act.isChecked()

    def own_preset(self):
        """The preset the image opens with, that of its instrument, or None:
        there is none, it is a difference, or presets are not applied on
        opening."""
        if self.difference_of() is not None or not self._presets_automatic():
            return None
        match = self._instrument()
        return None if match is None else get_preset(*match)

    def usual_display(self):
        """The Preset of the usual look of the kind of image that is shown: of
        its instrument, of a difference, or else that chosen in Preferences."""
        own = self.own_preset()
        if own is not None:
            return own
        difference = self.difference_of() is not None
        stretch, cmap, gamma = difference_look(self.is_ratio()) if difference else usual_look()
        return Preset("", None, stretch, cmap, None, gamma)

    def reset_display(self):
        """Back to the usual look of this kind of image, in the range found for
        what is shown now, whatever the images before it were shown in."""
        if self.current_image_data is None:
            return
        self.range_chosen = None
        with busy("Resetting the display…", self):
            self._apply_preset(self.usual_display())
        self.show_status_message("Back to the usual look of this kind of image")


class PresetMenuMixin:
    """What the main window's menus set of the display.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via
    ``self``.

    Host attributes/methods used:

    ``settle_player``, ``tab_widget``
    """

    def _apply_to_current_tab(self, method_name, *args):
        current_tab = self.tab_widget.currentWidget()
        if current_tab:
            self.settle_player(ends=False)
            getattr(current_tab, method_name)(*args)
