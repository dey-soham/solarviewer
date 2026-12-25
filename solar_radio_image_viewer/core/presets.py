"""
Display presets: automatic display ranges and per-instrument presets.

Everything is driven by the tables below:

- ``AUTO_RANGES``: display-range modes that keep the current colormap/stretch.
- ``INSTRUMENTS``: colormap, stretch, gamma and range per instrument/variant.

An image that no preset is for opens with the look chosen in Preferences
(ui/looks.py).

To add an instrument, add an ``Instrument`` to ``INSTRUMENTS`` (it shows up in
the Display presets menu automatically) and, if it should be applied automatically on
load, a rule in ``detect_instrument``.
"""

import logging
import os
from dataclasses import dataclass, field, replace
from typing import Dict, Optional, Tuple, Union

import matplotlib
import numpy as np

from ..dialogs.form import readable_number
from ..processing.colormaps import ensure_solar_colormaps
from ..processing.image_meta import magnetograph_shows
from ..processing.ranges import compute_range, display_range  # noqa: F401
from ..processing.regions import statistics
from ..processing.rms import noise_box
from ..ui.busy import busy
from ..ui.errors import IMAGE_NEEDED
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
    range: Union[str, Tuple[float, float]]  # compute_range mode or fixed range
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
        f"sdoaia{wavelength}",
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
            w: Preset(f"SOHO EIT {w}", "zero_max", "sqrt", f"sohoeit{w}", "inferno")
            for w in (171, 195, 284, 304)
        },
        default_variant=171,
    ),
    "LASCO": Instrument(
        "SOHO/LASCO",
        {
            # The corona falls off 15-fold across the field: what its fall
            # hides is for the radial filter, which the user turns on
            d: Preset(f"SOHO LASCO {d}", "p1_99", "sqrt", f"soholasco{d[1]}", "afmhot")
            for d in ("C2", "C3")
        },
        default_variant="C2",
        variant_label="{}",
    ),
    "IRIS": Instrument(
        "IRIS SJI",
        {
            w: Preset(f"IRIS SJI {w}", "zero_p99.5", "sqrt", f"irissji{w}", "viridis")
            for w in (1330, 1400, 2796, 2832)
        },
        default_variant=1330,
    ),
    "SUVI": Instrument(
        "GOES SUVI",
        {
            w: Preset(
                f"GOES SUVI {w}", "zero_p99.5", "sqrt", f"goes-rsuvi{w}", "inferno"
            )
            for w in (94, 131, 171, 195, 284, 304)
        },
        unknown_variant=Preset("GOES SUVI", "zero_p99.5", "sqrt", "inferno", "inferno"),
    ),
    "STEREO": Instrument(
        "STEREO",
        {
            "EUVI": Preset("STEREO EUVI", "minmax", "sqrt", "sdoaia171", "inferno"),
            "COR1": Preset("STEREO COR1", "p1_99", "sqrt", "soholasco2", "afmhot"),
            "COR2": Preset("STEREO COR2", "p1_99", "sqrt", "soholasco2", "afmhot"),
        },
        unknown_variant=Preset("STEREO", "minmax", "linear", "viridis", "viridis"),
        variant_label="{}",
    ),
    "GONG": _magnetograph("GONG", in_menu=False),
}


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


def _variant_from_filename(fname, candidates, default, patterns=("{}",)):
    for w in candidates:
        if any(p.format(w) in fname for p in patterns):
            return w
    return default


def is_coronagraph(header, filename):
    """Whether an image is a coronagraph's, the images the radial filter is
    made for."""
    return of_coronagraph(detect_instrument(header, filename))


def of_coronagraph(match):
    """Whether what ``detect_instrument`` found is a coronagraph (LASCO, COR)."""
    instrument, variant = match or ("", "")
    return instrument == "LASCO" or (
        instrument == "STEREO" and str(variant).upper().startswith("COR")
    )


def detect_instrument(header, filename):
    """Guess ``(instrument, variant)`` from a FITS header and file name.

    Returns ``None`` when no instrument preset applies.
    """
    fname = os.path.basename(filename).lower()
    telescop = str(header.get("TELESCOP", "")).upper().strip()
    instrume = str(header.get("INSTRUME", "")).upper().strip()
    detector = str(header.get("DETECTOR", "")).upper().strip()
    wavelnth = str(header.get("WAVELNTH", ""))
    if not wavelnth:
        wavelnth = str(header.get("TWAVE1", ""))  # IRIS fallback
    try:
        wavelnth_int = int(float(wavelnth)) if wavelnth else 0
    except Exception:
        wavelnth_int = 0

    if telescop == "SDO/HMI" or "HMI" in instrume or "hmi" in fname:
        return "HMI", magnetograph_shows(header, fname).upper()
    if telescop == "SDO/AIA" or "aia" in fname:
        wv = wavelnth_int
        if wv == 0 and "aia" in fname:
            wv = _variant_from_filename(fname, INSTRUMENTS["AIA"].presets, 171)
        return "AIA", wv
    if (telescop == "SOHO" and instrume == "EIT") or "eit" in fname or "efz" in fname:
        wv = wavelnth_int
        if wv == 0 and ("eit" in fname or "efz" in fname):
            wv = _variant_from_filename(fname, INSTRUMENTS["EIT"].presets, 171)
        return "EIT", wv
    if (telescop == "SOHO" and "LASCO" in instrume) or "lasco" in fname:
        det = detector
        if not det and "lasco" in fname:
            if "cal_2" in fname:
                det = "C2"
            elif "cal_3" in fname:
                det = "C3"
        return "LASCO", "C3" if "C3" in det else "C2"
    if (telescop == "SOHO" and "MDI" in instrume) or fname.startswith(("mdi", "fd_m_", "fd_ic_")):
        return "MDI", magnetograph_shows(header, fname).upper()
    if telescop == "IRIS" or "SJI" in instrume or "iris" in fname or "sji" in fname:
        wv = wavelnth_int
        if wv == 0 and ("iris" in fname or "sji" in fname):
            wv = _variant_from_filename(fname, INSTRUMENTS["IRIS"].presets, 1330)
        return "IRIS", wv
    if "SUVI" in instrume or "suvi" in fname:
        wv = wavelnth_int
        if wv == 0 and "suvi" in fname:
            wv = _variant_from_filename(
                fname, INSTRUMENTS["SUVI"].presets, 171, ("{}", "ci0{}")
            )
        return "SUVI", wv
    if "GONG" in telescop or "GONG" in instrume or "gong" in fname:
        return "GONG", magnetograph_shows(header, fname).upper()
    stereo_names = {
        "EUVI": ("euvi", "eua", "eub"),
        "COR1": ("cor1", "c1a", "c1b"),
        "COR2": ("cor2", "c2a", "c2b"),
    }
    if (telescop == "STEREO" and instrume == "SECCHI") or any(
        n in fname for names in stereo_names.values() for n in names
    ):
        for det, names in stereo_names.items():
            if detector == det or any(n in fname for n in names):
                return "STEREO", det
    return None


def _format_gamma(gamma):
    return f"{gamma:.1f}" if round(gamma, 1) == gamma else f"{gamma:.2f}"


# --------------------------------------------------------------------------
# Qt glue
# --------------------------------------------------------------------------


class PresetsMixin:
    """Apply automatic display ranges and instrument presets to a tab.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``blank_product_note``, ``cmap_combo``, ``current_header``,
    ``current_image_data``, ``current_rms_box``, ``display_data``, ``display_unit``, ``gamma_entry``,
    ``gamma_slider``, ``imagename``, ``plot_image``, ``set_range``, ``show_range_preset``,
    ``show_status_message``, ``stretch_combo``, ``update_gamma_slider_state``,
    ``vmax_entry``, ``vmin_entry``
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
        else is to be said of it. One in σ takes the noise in the RMS box,
        as all else in σ, or without any there the spread of the whole
        image; one with nothing between its ends is the whole range."""
        data = self.display_data()
        if mode == "median_rms":
            box = noise_box(data, self.current_rms_box)[0]
            noise = statistics(data[box[0] : box[1], box[2] : box[3]])[0]["RMS"] if box else 0
            if noise:
                median = float(np.nanmedian(data))
                return median - 3 * noise, median + 3 * noise, f"σ = {readable_number(noise)} in the RMS box"
        vmin, vmax = compute_range(data, mode)
        if vmax <= vmin and mode != "minmax":
            return *compute_range(data, "minmax"), "the whole range, as nearly every pixel has the same value"
        return vmin, vmax, "σ of the whole image: the RMS box has no noise in it" if mode == "median_rms" else ""

    def range_words(self, vmin, vmax):
        """A display range as the status bar says it."""
        unit = self.display_unit()
        return f"{readable_number(vmin)} to {readable_number(vmax)}{unit and ' ' + unit}"

    def apply_auto_range(self, mode):
        """Set the display range by a compute_range mode, keeping the current
        colormap, stretch and gamma."""
        if self.current_image_data is None:
            return

        # (also part of a load, so nothing here may stop short of the plot)
        with busy("Setting the display range…", self):
            vmin, vmax, note = self.range_by(mode)
            # (the plot takes what the boxes show: the range clamped to the data)
            vmin, vmax = self.set_range(vmin, vmax) or (vmin, vmax)
            self.show_range_preset(mode)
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

        preset = get_preset(instrument, variant)
        with busy(f"Applying the {preset.label} preset…", self):
            self._apply_preset(preset, vrange)

    def _apply_preset(self, preset, vrange=None):
        self.set_background_subtraction(preset.background, redraw=False)
        self.set_radial_filter(preset.radial, redraw=False)
        if vrange is None:
            vmin, vmax, _note = self.range_by(preset.range)
            self.set_range(vmin, vmax)
        else:
            vmin, vmax = vrange
        own = vrange is None and isinstance(preset.range, str)
        self.show_range_preset(preset.range if own else None)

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
        ``vrange`` if given). Returns True if one did."""
        match = detect_instrument(
            getattr(self, "current_header", {}) or {}, self.source_path()
        )
        if match is None:
            return False
        self.apply_instrument_preset(*match, vrange=vrange)
        return True

    # ------------------------------------------------------------- reset
    def _presets_automatic(self):
        window = self.window()
        return hasattr(window, "auto_preset_act") and window.auto_preset_act.isChecked()

    def note_opened_display(self, held=None):
        """Remember how the image just loaded was opened, for Reset: with
        its instrument's preset (when presets are applied on opening),
        else from its minimum to its maximum in the stretch and colormap
        in use; with the display kept for it (``held``, its vmin and
        vmax), as that."""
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
        match = None
        if self._presets_automatic():
            match = detect_instrument(getattr(self, "current_header", {}) or {}, self.source_path())
        if match is None:
            self._opened_display = Preset("", "minmax", stretch, cmap, None, self._current_gamma())
            return
        preset = get_preset(*match)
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
            opened = replace(opened, range="minmax")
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

    ``needs``, ``tab_widget``
    """

    def _apply_to_current_tab(self, method_name, *args):
        current_tab = self.tab_widget.currentWidget()
        if current_tab:
            self.settle_player(ends=False)
            getattr(current_tab, method_name)(*args)

    def _add_preset_actions(self, preset_menu):
        from PyQt5.QtWidgets import QAction, QMenu

        def add_action(menu, label, status_tip, shortcut, method_name, *args):
            action = QAction(label, self)
            if shortcut:
                action.setShortcut(shortcut)
            action.setStatusTip(status_tip)
            action.triggered.connect(
                lambda checked=False: self._apply_to_current_tab(method_name, *args)
            )
            menu.addAction(action)
            self.needs(action, IMAGE_NEEDED)

        for mode, auto in AUTO_RANGES.items():
            add_action(preset_menu, auto.name, auto.tip, auto.shortcut, "apply_auto_range", mode)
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
            "Draw a prepared LASCO image less the F corona and stray light stored with it, leaving the K corona"
        )
        self.background_action.triggered.connect(lambda checked=False: self._apply_to_current_tab("set_background_subtraction", checked))
        radial_menu.addAction(self.background_action)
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
        self.background_action.setEnabled(has)
        self.background_action.setChecked(has and tab.background_subtracted)
