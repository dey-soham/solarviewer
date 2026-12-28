"""
Display presets: automatic display ranges and per-instrument presets.

Everything is driven by the tables below:

- ``AUTO_RANGES``: display-range modes that keep the current colormap/stretch.
- ``INSTRUMENTS``: colormap, stretch, gamma and range per instrument/variant.

An image that no preset is for opens with the look chosen in Preferences
(ui/looks.py).

To add an instrument, add an ``Instrument`` to ``INSTRUMENTS`` (it shows up in
the Display presets menu automatically) and, if it should be applied automatically on
load, a rule in ``detect_instrument`` (processing/instruments.py).
"""

import logging
from dataclasses import dataclass, field, replace
from typing import Dict, Optional, Tuple, Union

import matplotlib
import numpy as np

from ..dialogs.form import readable_number
from ..processing.colormaps import ensure_solar_colormaps
from ..processing.instruments import WAVELENGTHS, colormap_of, detect_instrument
from ..processing.ranges import display_range, range_found  # noqa: F401
from ..ui.busy import busy
from ..ui.errors import BACKGROUND_NEEDED, IMAGE_NEEDED, ITSELF_NEEDED, ONE_IMAGE_NEEDED
from ..ui.looks import GAMMA_MAX, GAMMA_MIN, usual_look
from ..ui.stretch_combo import stretch_name

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Display ranges
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class AutoRange:
    name: str  # in the Display presets menu, on the inspector's button and in the status bar
    tip: str
    shortcut: Optional[str] = None


# Order here is the order in the Display presets menu. The inspector has the
# first three.
AUTO_RANGES = {
    "minmax": AutoRange("Auto", "The image's minimum to its maximum", "F5"),
    "p1_99": AutoRange("1–99%", "The 1st to the 99th percentile", "F6"),
    "p01_999": AutoRange("0.1–99.9%", "The 0.1 to the 99.9 percentile", "F7"),
    "p5_95": AutoRange("5–95%", "The 5th to the 95th percentile"),
    "median_rms": AutoRange("Median ± 3σ", "The median, three times the noise in the RMS box either side"),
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
    # off (the user turns them on in the Display tab or the Image menu)
    radial: str = "off"  # radial filter for display (core/radial_filter.py)
    background: bool = False  # draw the image less the background plane it carries, if any


@dataclass(frozen=True)
class Instrument:
    menu_label: str  # in the Display presets menu
    presets: Dict[Union[int, str], Preset]
    default_variant: Optional[Union[int, str]] = None
    # Used for variants not in ``presets`` (otherwise ``default_variant``)
    unknown_variant: Optional[Preset] = None
    variant_label: str = "{} Å"  # menu label for each variant
    variant_names: Dict[Union[int, str], str] = field(default_factory=dict)  # else these
    shortcuts: Dict[Union[int, str], str] = field(default_factory=dict)
    in_menu: bool = True


def _aia(wavelength, stretch="sqrt", gamma=None):
    return Preset(
        f"AIA {wavelength} Å",
        "zero_max",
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
        name,
        {
            shows: Preset(f"{name} {words}", limits, "linear", cmap, "gray")
            for shows, (words, limits, cmap) in _MAGNETOGRAPH.items()
        },
        default_variant="MAGNETOGRAM",
        variant_names={shows: words[0].upper() + words[1:] for shows, (words, *_) in _MAGNETOGRAPH.items()},
        **more,
    )


INSTRUMENTS = {
    "AIA": Instrument(
        "AIA",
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
        shortcuts={171: "F8"},
    ),
    "HMI": _magnetograph("HMI", shortcuts={"MAGNETOGRAM": "F9"}),
    # (drawn as HMI's, whose presets the menu has)
    "MDI": _magnetograph("MDI", in_menu=False),
    "EIT": Instrument(
        "SOHO/EIT",
        {
            w: Preset(f"SOHO EIT {w}", "zero_max", "sqrt", colormap_of("EIT", w), "inferno")
            for w in WAVELENGTHS["EIT"]
        },
        default_variant=171,
    ),
    "LASCO": Instrument(
        "SOHO/LASCO",
        {
            # The corona falls off 15-fold across the field: what its fall
            # hides is for the radial filter, which the user turns on
            d: Preset(f"SOHO LASCO {d}", "p1_99", "sqrt", colormap_of("LASCO", d), "afmhot")
            for d in ("C2", "C3")
        },
        default_variant="C2",
        variant_label="{}",
    ),
    "IRIS": Instrument(
        "IRIS SJI",
        {
            w: Preset(f"IRIS SJI {w}", "zero_p99.5", "sqrt", colormap_of("IRIS", w), "viridis")
            for w in WAVELENGTHS["IRIS"]
        },
        default_variant=1330,
    ),
    "SUVI": Instrument(
        "GOES SUVI",
        {
            w: Preset(
                f"GOES SUVI {w}", "zero_p99.5", "sqrt", colormap_of("SUVI", w), "inferno"
            )
            for w in WAVELENGTHS["SUVI"]
        },
        unknown_variant=Preset("GOES SUVI", "zero_p99.5", "sqrt", "inferno", "inferno"),
    ),
    "STEREO": Instrument(
        "STEREO",
        {
            "EUVI": Preset("STEREO EUVI", "minmax", "sqrt", colormap_of("STEREO", "EUVI"), "inferno"),
            "COR1": Preset("STEREO COR1", "p1_99", "sqrt", colormap_of("STEREO", "COR1"), "afmhot"),
            "COR2": Preset("STEREO COR2", "p1_99", "sqrt", colormap_of("STEREO", "COR2"), "afmhot"),
        },
        unknown_variant=Preset("STEREO", "minmax", "linear", "viridis", "viridis"),
        variant_label="{}",
    ),
    "GONG": _magnetograph("GONG", in_menu=False),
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
    ensure_solar_colormaps()
    if preset.cmap in matplotlib.colormaps:
        return preset.cmap
    return preset.fallback_cmap or current_cmap


def _format_gamma(gamma):
    return f"{gamma:.1f}" if round(gamma, 1) == gamma else f"{gamma:.2f}"


# --------------------------------------------------------------------------
# Qt glue
# --------------------------------------------------------------------------


class PresetsMixin:
    """Apply automatic display ranges and instrument presets to a tab.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``about_the_middle``, ``blank_product_note``, ``cmap_combo``,
    ``current_header``, ``current_image_data``, ``current_rms_box``, ``difference_of``, ``display_data``,
    ``display_unit``, ``gamma_entry``,
    ``gamma_slider``, ``imagename``, ``plot_image``, ``set_range``, ``show_range``, ``show_range_preset``,
    ``show_status_message``, ``stretch_combo``, ``update_gamma_slider_state``,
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
        for combo, choice in ((self.stretch_combo, stretch), (self.cmap_combo, cmap)):
            combo.blockSignals(True)
            combo.setCurrentText(choice)
            combo.blockSignals(False)
        self.gamma_entry.setText(_format_gamma(gamma))
        self.gamma_slider.blockSignals(True)  # (the slider shows the gamma in the box)
        self.gamma_slider.setValue(round(min(max(gamma, GAMMA_MIN), GAMMA_MAX) * 20))
        self.gamma_slider.blockSignals(False)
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
        vmin, vmax, note = self.one_range.of_all(mode) or self._range_found(mode)
        return *self.about_the_middle(vmin, vmax), note

    def _range_found(self, mode):
        """range_by's work, of the values as they are."""
        vmin, vmax, found_by = range_found(self.display_data(), mode, self.current_rms_box)
        note = ""
        if found_by == "box_rms":
            note = f"σ = {readable_number((vmax - vmin) / 6)} in the RMS box"
        elif found_by == "median_rms":
            note = "σ of the whole image: the RMS box has no noise in it"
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
        with busy(f"Applying the {preset.label} preset…", self):
            self._apply_preset(preset, vrange)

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
                f"Warning: {preset.cmap} colormap not available, using {cmap}"
            )

        self.show_range(vmin, vmax)
        self._set_look(preset.stretch, cmap, gamma)
        # A redraw still queued from an earlier widget change (schedule_plot)
        # would replace this one with the rounded values in the entry boxes
        if getattr(self, "_plot_timer", None) is not None:
            self._plot_timer.stop()
        self.plot_image(
            vmin, vmax, preset.stretch, cmap, gamma, interpolation="nearest"
        )

        if self.window():
            self.show_status_message(
                f"{preset.label} preset: {self.range_words(vmin, vmax)}, {cmap}, {stretch_name(preset.stretch)}"
            )

    def _auto_apply_instrument_preset(self, vrange=None):
        """Apply the preset matching the loaded image (in the range
        ``vrange`` if given, or by the rule the user chose). Returns True if
        one did."""
        match = detect_instrument(
            getattr(self, "current_header", {}) or {}, self.source_path()
        )
        if match is None:
            return False
        preset = get_preset(*match)
        with busy(f"Applying the {preset.label} preset…", self):
            self._apply_preset(replace(preset, range=self.range_chosen or preset.range), vrange)
        return True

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
        match = detect_instrument(getattr(self, "current_header", {}) or {}, self.source_path())
        return None if match is None else get_preset(*match)

    def note_opened_display(self, held=None):
        """Remember how the image just loaded was opened, for Reset: with
        its instrument's preset (when presets are applied on opening),
        else in its usual_range, in the stretch and colormap in use; with
        the display kept for it (``held``, its vmin and vmax), as that."""
        self._opened_product = getattr(self, "_range_stokes", None)
        if self.current_image_data is None:
            self._opened_display = None
            return
        stretch, cmap = self.stretch_combo.currentText(), self.cmap_combo.currentText()
        if held is not None:
            self._opened_display = Preset(
                "", tuple(held), stretch, cmap, None, self._current_gamma(),
                self.radial_filter, self.background_subtracted,
            )
            return
        preset = self.own_preset()
        if preset is None:
            self._opened_display = Preset("", self.usual_range(), stretch, cmap, None, self._current_gamma())
            return
        gamma = self._current_gamma() if preset.gamma is None else preset.gamma
        self._opened_display = Preset(
            preset.label, preset.range, preset.stretch, resolve_cmap(preset, cmap), None, gamma,
            preset.radial, preset.background,
        )

    def reset_display(self):
        """Back to how the image opened: its range (worked out again for
        what is shown now, another Stokes product say), stretch, gamma and
        colormap, unfiltered unless its preset filters it."""
        opened = getattr(self, "_opened_display", None)
        if self.current_image_data is None or opened is None:
            return
        if not isinstance(opened.range, str) and getattr(self, "_range_stokes", None) != self._opened_product:
            # Numbers are of the Stokes product they were given for
            opened = replace(opened, range=None)
        self.range_chosen = None
        with busy("Resetting the display…", self):
            self._apply_preset(opened)
        if self.window():
            self.show_status_message("Display reset to how the image opened")


class PresetMenuMixin:
    """The main window's menus of display presets, built from their tables,
    and of the radial filter.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via
    ``self``.

    Host attributes/methods used:

    ``needs``, ``settle_player``, ``tab_widget``
    """

    def _apply_to_current_tab(self, method_name, *args):
        current_tab = self.tab_widget.currentWidget()
        if current_tab:
            self.settle_player(ends=False)
            getattr(current_tab, method_name)(*args)

    def _add_preset_actions(self, preset_menu):
        from PyQt5.QtWidgets import QAction, QMenu

        def add_action(menu, label, status_tip, shortcut, needs, method_name, *args):
            action = QAction(label, self)
            if shortcut:
                action.setShortcut(shortcut)
            action.setStatusTip(status_tip)
            action.triggered.connect(
                lambda checked=False: self._apply_to_current_tab(method_name, *args)
            )
            menu.addAction(action)
            self.needs(action, needs)

        for mode, auto in AUTO_RANGES.items():
            add_action(preset_menu, auto.name, auto.tip, auto.shortcut, ONE_IMAGE_NEEDED, "apply_auto_range", mode)
        preset_menu.addSeparator()

        for name, inst in INSTRUMENTS.items():
            if not inst.in_menu:
                continue
            submenu = QMenu(inst.menu_label, self)
            for variant, preset in inst.presets.items():
                add_action(
                    submenu,
                    inst.variant_names.get(variant) or inst.variant_label.format(variant),
                    f"Set display range and colormap for {preset.label}",
                    inst.shortcuts.get(variant),
                    (ITSELF_NEEDED, ONE_IMAGE_NEEDED),  # (a difference has a look of its own)
                    "apply_instrument_preset",
                    name,
                    variant,
                )
            preset_menu.addMenu(submenu)

    def _add_radial_filter_menu(self, menu):
        """The radial filter (core/radial_filter.py): made for coronagraph
        images, for which the Display tab has it too, offered here for any."""
        from PyQt5.QtWidgets import QAction, QActionGroup

        from .radial_filter import MODES

        radial_menu = menu.addMenu("Radial filter")
        self.needs(radial_menu.menuAction(), IMAGE_NEEDED)
        group = QActionGroup(self)
        group.setExclusive(True)
        self.radial_filter_actions = {}
        flatten = "Flatten the radial fall-off for display: "
        tips = {
            "off": "Draw the image as it is",
            "ratio": flatten + "divide by the median brightness at each distance from the Sun",
            "nrgf": flatten + "standard deviations from the median at each distance from the Sun",
            "fnrgf": flatten + "standard deviations from a background that varies round the Sun too",
        }
        for mode, (name, _) in MODES.items():
            action = QAction(name, self, checkable=True)
            action.setStatusTip(tips[mode])
            action.triggered.connect(lambda checked=False, m=mode: self._apply_to_current_tab("set_radial_filter", m))
            group.addAction(action)
            radial_menu.addAction(action)
            self.radial_filter_actions[mode] = action
        self.radial_filter_actions["off"].setChecked(True)
        radial_menu.addSeparator()
        self.background_action = QAction("Subtract background", self, checkable=True)
        self.background_action.setStatusTip(
            "Draw a prepared image of LASCO, COR1 or COR2 less the F corona and stray light stored with it, "
            "leaving the K corona"
        )
        self.background_action.triggered.connect(lambda checked=False: self._apply_to_current_tab("set_background_subtraction", checked))
        radial_menu.addAction(self.background_action)
        radial_menu.setToolTipsVisible(True)
        radial_menu.aboutToShow.connect(self._check_radial_filter_action)

    def _check_radial_filter_action(self):
        """The Radial filter submenu marks the current tab's choices; the
        background entry is offered only for a file that carries one."""
        tab = self.tab_widget.currentWidget()
        mode = getattr(tab, "radial_filter", "off") if tab else "off"
        action = self.radial_filter_actions.get(mode)
        if action is not None:
            action.setChecked(True)
        has = bool(tab is not None and hasattr(tab, "has_background") and tab.has_background())
        why = ITSELF_NEEDED if getattr(tab, "compared", None) is not None else tab.why_no_colours() if tab else ""
        for action in (*self.radial_filter_actions.values(), self.background_action):
            action.setEnabled(not why)
            action.setToolTip(why)
        if not why and not has:
            self.background_action.setEnabled(False)
            self.background_action.setToolTip(BACKGROUND_NEEDED)
        self.background_action.setChecked(has and tab.background_subtracted)
