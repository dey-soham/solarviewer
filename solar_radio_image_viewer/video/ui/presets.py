"""
Saving and loading all settings: as a file (a preset for the window and the
command line), and from one opening of the window to the next.

Both have the values of the controls by the names that these had in 1.4, and what
the lists say in the words of 1.4 (helpers.KEPT_AS), so that either version reads
the settings of the other.
"""

import json
import logging
import os

from PyQt5.QtCore import QSettings
from PyQt5.QtWidgets import QComboBox, QFileDialog

from ...processing.plot_style import (
    DEFAULT_BEAM_STYLE,
    DEFAULT_GRID_STYLE,
    DEFAULT_SCALE_BAR_STYLE,
    DEFAULT_SOLAR_DISK_STYLE,
    DEFAULT_SUN_GRID_STYLE,
)
from ...ui.background import Cancelled
from ...ui.errors import ask
from ...ui.messages import not_saved, toast
from ...ui.saving import ask_save_path
from ...utils.reasons import why_failed
from ...utils.whole_files import whole_file
from ..lightcurve import default_line_plot
from .colours import FIXED, PER_FRAME, RANGE_MODES
from .file import NAME_OF_1_4
from .helpers import KEPT_AS, index_of_kept, kept_text
from .overlays import CHANGED, OWN_LOOK

logger = logging.getLogger(__name__)

# The settings the window closed with, and those it had opened with (what the
# main window showed)
KEPT_KEY = "video/settings"

# Those that hold for any images: kept also when the window opens on another view
_ANY_IMAGES = (
    "timestamp_check",
    "frame_number_check",
    "filename_check",
    "width_spinbox",
    "height_spinbox",
    "format_combo",
    "fps_spinbox",
    "quality_combo",
    "multiprocessing_check",
    "cores_spinbox",
)


_SIZE = "width_spinbox", "height_spinbox"
_SINCE_2_0 = "range_rule", "text_scale", "fitted", "named_by_hand", "edge_on_composites"  # what settings of 1.4 do not have
_CONTOURS = "contour_layers", "contour_options"
_REGION = "region_enabled", "x_min_spinbox", "x_max_spinbox", "y_min_spinbox", "y_max_spinbox"

# What a window of 1.4 began with where this one begins otherwise, and what older
# settings that do not say it are therefore meant with
_AS_IN_1_4 = {"sort_combo": "Filename", "range_mode_combo": RANGE_MODES[PER_FRAME], "width_spinbox": 0, "height_spinbox": 0}
# Of the settings that 1.4 opened with, those that do not say what its main window
# showed, or not as they do now
_NOT_THE_VIEW = (
    *_AS_IN_1_4, *_REGION, "vmin_spinbox", "vmax_spinbox", "lower_percentile_spinbox", "upper_percentile_spinbox",
    "frame_start_edit", "frame_end_edit", "output_file_edit", *_ANY_IMAGES,
)


def _words_of(combo, index):
    """What settings have for the item ``index`` of ``combo``."""
    return combo.itemData(index, KEPT_AS) or combo.itemText(index)


def _first_word(text):
    return text.partition(" ")[0].lower()


def _plain(value):
    """What JSON has no word for: numpy's numbers, sets."""
    return value.item() if hasattr(value, "item") else list(value)


def _as_text(state):
    return json.dumps(state, sort_keys=True, default=_plain)


def _as_chosen(state):
    """The ``state`` as text, less what the window fills in by itself: the range of the
    frame that is seen, the region while it is off, and the name proposed for the video."""
    widgets, follows = state["widgets"], []
    if widgets["range_mode_combo"] != RANGE_MODES[FIXED]:
        follows += ["vmin_spinbox", "vmax_spinbox"]
    if not widgets["region_enabled"]:
        follows += _REGION
    if not state["named_by_hand"]:
        follows += ["output_file_edit"]
    return _as_text({**state, "widgets": {name: value for name, value in widgets.items() if name not in follows}})


def _opened(state, of_1_4=False):
    """The ``state`` the window opened with as text, less what follows from the
    time that was on screen, the ranges, the files and the field of a composite,
    and from the plane of a cube; and, to compare it with one ``of_1_4``, less
    what that did not take from the main window."""
    state, taken = {**state, "plane": None, "region_image": "", "box_image": ""}, state.get("composite")
    if of_1_4:
        state = {name: value for name, value in state.items() if name not in (*_SINCE_2_0, *_CONTOURS)}
        widgets = {name: value for name, value in state["widgets"].items() if name not in _NOT_THE_VIEW}
        if widgets.get("stretch_combo") == "power" and widgets.get("gamma_spinbox") == 1:
            widgets["stretch_combo"] = "linear"  # (which 1.4 called so)
        state["widgets"] = widgets
    if state["annotations"]:
        state["annotations"] = {**state["annotations"], "image": ""}
    if taken:
        images = {
            name: [{**image, "path": ""} for image in taken["composite"][name]] for name in ("layers", "pictures")
        }
        widgets = {name: value for name, value in state["widgets"].items() if name not in _REGION}
        state = {
            **state, "widgets": widgets,
            "composite": {**taken, "composite": {**taken["composite"], "held": None, **images}},
        }
    return _as_text(state)


class PresetsMixin:
    """Saving and loading all settings: as a file, and from one opening of the window to the next. Mixed into VideoCreationDialog."""

    # (in this order: what a later one sets follows from those before it)
    _PRESET_WIDGETS = (
        "input_directory_edit",
        "input_pattern_edit",
        "sort_combo",
        "stokes_combo",
        "threshold_edit",
        "sun_radius_edit",
        "image_series_radio",
        "image_single_radio",
        "image_composite_radio",
        "single_image_edit",
        "frame_start_edit",
        "frame_end_edit",
        "frame_every_spinbox",
        "colormap_combo",
        "stretch_combo",
        "gamma_spinbox",
        "range_mode_combo",
        "vmin_spinbox",
        "vmax_spinbox",
        "lower_percentile_spinbox",
        "upper_percentile_spinbox",
        "colorbar_check",
        "width_spinbox",
        "height_spinbox",
        "coordinates_combo",
        "unit_combo",
        "wcs_coords_check",
        "difference_combo",
        "difference_over_combo",
        "difference_steps_spinbox",
        "difference_seconds_spinbox",
        "difference_base_edit",
        "radial_combo",
        "background_check",
        "track_rotation_check",
        "region_enabled",
        "x_min_spinbox",
        "x_max_spinbox",
        "y_min_spinbox",
        "y_max_spinbox",
        "timestamp_check",
        "frame_number_check",
        "filename_check",
        "line_plot_check",
        "line_plot_x_combo",
        "line_plot_y_combo",
        "line_plot_log_check",
        "show_curve_box_check",
        "line_plot_height_spin",
        "line_plot_csv_check",
        "contour_level_combo",
        "show_solar_disk_check",
        "show_beam_check",
        "show_grid_check",
        "show_sun_grid_check",
        "show_scale_bar_check",
        "show_annotations_check",
        "output_file_edit",
        "format_combo",
        "fps_spinbox",
        "quality_combo",
        "multiprocessing_check",
        "cores_spinbox",
    )

    def _value_of(self, name):
        """The value of a setting: of the control ``name`` or, of the range, of what
        this window has in the place of one of 1.4."""
        if name == "range_mode_combo":
            return RANGE_MODES[self.range_mode]
        if name == "range_rule":
            return self.range_rule
        if name == "show_solar_disk_check":
            return self.disk_is_drawn()
        widget = getattr(self, name)
        if isinstance(widget, QComboBox):
            return kept_text(widget)
        if name == "colormap_combo":
            return widget.currentText()
        if hasattr(widget, "isChecked"):
            return widget.isChecked()
        return widget.value() if hasattr(widget, "value") else widget.text()

    def _settings_state(self):
        """All settings, as JSON-ready values."""
        return {
            "widgets": {name: self._value_of(name) for name in self._PRESET_WIDGETS},
            "range_rule": self.range_rule,
            "text_scale": self._text_scale(),
            "fitted": self._fitted,
            "named_by_hand": not self._name_is_suggested(),
            "composite": self.viewer_composite,
            "plane": self.viewer_plane,
            "contour_layers": self.contour_layers,
            "contour_options": self.contour_options,
            "rms_box": self.rms_box,
            "line_plot_curves": self.line_plot_curves,
            "curve_box": self.curve_box,
            "region_image": self._region_image,
            "box_image": self._box_image,
            "excluded_frames": sorted(self._excluded_frames),
            "solar_disk_style": self.solar_disk_style,
            "edge_on_composites": self.edge_on_composites,
            "beam_style": self.beam_style,
            "grid_style": self.grid_style,
            "sun_grid_style": self.sun_grid_style,
            "scale_bar_style": self.scale_bar_style,
            "plot_settings": self.plot_settings,
            "plot_settings_source": self._plot_settings_source,
            "annotations": self.annotations,
            # Images on a server: its host (and user@host to show)
            "images_on": (
                {"host": self.remote.host, "label": self.remote.label} if self.remote else None
            ),
        }

    def _connected_to(self, server):
        """Whether the main window is connected to the ``server`` that some
        settings have their images on (their "images_on")."""
        from ...remote.file_cache import server_name

        connection = self._main_connection()
        # (before 1.4 "host" was the host alone, also for a port not 22)
        return connection is not None and server.get("host") in (server_name(connection), connection.host)

    def _apply_settings_state(self, state):
        """Show the settings ``state`` (see _settings_state; what one of an
        earlier version does not say is as that had it)."""
        server = state.get("images_on")
        if server and self._connected_to(server):
            self._use_server(self._main_connection(), folder="")
        elif server:
            self._use_server(None)
            self.banner.say(
                f"These settings are for images on {server.get('label', server.get('host'))}, which is not connected",
                "warning", ("Connect…", lambda: self._connect_for(state)),
            )
        elif self.remote is not None:
            self._use_server(None)
        self._offer_composite(state.get("composite"))
        self.set_edge_on_composites(bool(state.get("edge_on_composites", True)))
        shown = {**self._defaults["widgets"], **_AS_IN_1_4, **state.get("widgets", {})}
        self._apply_values({**shown, "range_rule": state.get("range_rule", "")})
        self._set_text_scale(state.get("text_scale", 1))
        self._fitted = bool(state.get("fitted"))
        name = os.path.splitext(shown["output_file_edit"])[0]
        self._suggested_output = name if self._was_suggested(state, name) else ""
        self._settle_look()
        self.viewer_plane = tuple(state.get("plane") or (0, None))
        self._excluded_frames = set(state.get("excluded_frames", []))
        self._set_rms_box(state.get("rms_box"))
        self._set_contour_layers(
            state.get("contour_layers", []), state.get("contour_options")
        )
        self._region_image = state.get("region_image") or ""
        if "line_plot_curves" in state:
            self.line_plot_curves = [dict(c) for c in state["line_plot_curves"]]
            # (the first 1.4 had one image for the region and the box)
            self._set_curve_box(state.get("curve_box"), of=state.get("box_image", self._region_image))
        elif shown.get("minmax_timeline_check"):
            # Settings saved with the min/max timeline: its peak and minimum
            self.line_plot_check.setChecked(True)
            self.line_plot_curves = [dict(c) for c in default_line_plot()["curves"]]
        self._show_curves()
        for name, defaults in (
            ("solar_disk_style", DEFAULT_SOLAR_DISK_STYLE),
            ("beam_style", DEFAULT_BEAM_STYLE),
            ("grid_style", DEFAULT_GRID_STYLE),
            ("sun_grid_style", DEFAULT_SUN_GRID_STYLE),
            ("scale_bar_style", DEFAULT_SCALE_BAR_STYLE),
        ):
            setattr(self, name, dict(defaults, **(state.get(name) or {})))
        self._set_annotations(state.get("annotations"))
        self.show_annotations_check.setChecked(
            self.annotations is not None and bool(shown["show_annotations_check"])
        )
        settings = state.get("plot_settings")
        self._set_plot_settings(
            settings,
            state.get("plot_settings_source", CHANGED) if settings else OWN_LOOK,
        )
        self._follow_region_choices()
        self.schedule_preview()

    @staticmethod
    def _was_suggested(state, name):
        """Whether the video of the settings ``state`` is called ``name`` as proposed,
        not as somebody typed it. (1.4 proposed one name for all, and did not say.)"""
        return not state.get("named_by_hand", os.path.basename(name) != NAME_OF_1_4)

    def _apply_values(self, values):
        """Give the controls of _PRESET_WIDGETS, and the range, the ``values`` by
        their names (see _value_of)."""
        for name in self._PRESET_WIDGETS:
            if name not in values:
                continue
            value = values[name]
            if name == "range_mode_combo":
                self._set_range_mode(next(
                    (mode for mode, words in enumerate(RANGE_MODES) if words.lower() == value.lower()), PER_FRAME
                ), values.get("range_rule", self.range_rule))
                continue
            if name == "show_solar_disk_check":
                self.set_disk(bool(value))
                continue
            widget = getattr(self, name)
            if name == "stokes_combo":
                self._show_product(value)
            elif name == "stretch_combo":
                key = "histeq" if value.lower() == "histogram equalization" else value.lower()
                widget.setCurrentIndex(max(0, widget.findData(key)))  # (1.3 kept the names)
            elif name == "difference_combo":  # (1.3 had other words in brackets)
                widget.setCurrentIndex(max(0, next(
                    (index for index in range(widget.count()) if _first_word(_words_of(widget, index)) == _first_word(value)), 0
                )))
            elif name == "colormap_combo":
                if not isinstance(value, str):
                    raise TypeError(f"{value} is no colormap")
                widget.setCurrentText(value)
            elif isinstance(widget, QComboBox):
                widget.setCurrentIndex(max(0, index_of_kept(widget, value)))
            elif hasattr(widget, "setChecked"):
                widget.setChecked(bool(value))
            elif hasattr(widget, "setValue"):
                widget.setValue(value)
            else:
                widget.setText(value)
        self._unit = self.unit_combo.currentData()

    # ---------- From one opening to the next ----------

    def _keep_settings(self):
        """Keep the settings for the next opening of the window, unless they
        are as it opened: what is kept may be of another view. The size is, if it is not
        the one that a new window has: 1.4, which has another, takes it for one that
        somebody chose."""
        self._take_typed()
        try:
            state = self._settings_state()
            if _as_chosen(state) == self._went_on_with:
                return
            at_first = self._defaults["widgets"]
            state["widgets"] = {
                name: value for name, value in state["widgets"].items() if name not in _SIZE or value != at_first[name]}
            text = f'{{"opened": {_as_text(self._opened_with)}, "settings": {_as_text(state)}}}'
        except (TypeError, ValueError) as e:
            logger.warning(f"The video settings are not kept: {e}")
            return
        QSettings("SolarViewer", "SolarViewer").setValue(KEPT_KEY, text)

    def _go_on(self):
        """Go on with the settings the window last closed with: with all of
        them if the main window shows what it showed then, else with those
        that are for any images."""
        self._opened_with = self._settings_state()
        try:
            kept = json.loads(QSettings("SolarViewer", "SolarViewer").value(KEPT_KEY, "") or "{}")
            if kept:
                self._take_kept_settings(kept["opened"], kept["settings"])
        except Exception as e:
            logger.warning(f"The video settings of last time could not all be used: {e}")
        self._went_on_with = _as_chosen(self._settings_state())

    def _connect_for(self, state):
        """Connect to the server that the images of the settings ``state`` are on,
        and show them with those. Returns whether that was done."""
        connected = self._connect_server()
        if connected:
            self._apply_settings_state(state)
        return connected

    def _take_kept_settings(self, opened, settings):
        of_1_4 = "range_rule" not in settings
        if not of_1_4:
            settings["widgets"] = {**self._defaults["widgets"], **settings["widgets"]}
        here, was, left = (one["widgets"] for one in (self._opened_with, opened, settings))
        if left.get("cores_spinbox") == was.get("cores_spinbox"):  # (as the preferences said then)
            left["cores_spinbox"] = here["cores_spinbox"]
        was["cores_spinbox"] = here["cores_spinbox"]
        server = settings["images_on"]
        same = _opened(opened, of_1_4) == _opened(self._opened_with, of_1_4)
        if not same or (server and not self._connected_to(server)):
            # (those that were left as they were are as this window has them)
            before, values = opened["widgets"], settings["widgets"]
            changed = {name for name in _ANY_IMAGES if name in values and values[name] != before.get(name)}
            if changed.intersection(_SIZE):  # (a width goes with the height it had, which may be the one that fits)
                changed.update(name for name in _SIZE if name in values)
            self._apply_values({name: values[name] for name in _ANY_IMAGES if name in changed})
            if settings.get("text_scale") != opened.get("text_scale"):
                self._set_text_scale(settings["text_scale"])
        elif _as_text(settings) != _as_text(self._opened_with):
            self._apply_settings_state({**settings, "plane": self.viewer_plane})
            toast(self, "As you left this window", tone="info", link=("Start anew", self._start_anew))

    def _start_anew(self):
        """As if the window opened for the first time."""
        self._apply_settings_state(self._defaults)
        self._start_with_view()

    def _reset_settings(self, *_):
        source = "what the main window shows" if self._viewer_file() else "those of a new window"
        if ask(
            self, "Reset all settings?",
            f"They go back to {source}. Those made here are lost, unless you save them first.",
            "Reset them", "Keep them",
        ):
            self._start_anew()

    # ---------- As a file ----------

    def save_settings(self, *_):
        """Save all settings, and the frames they give, as a JSON preset:
        load it here again, or make the same video with
        python -m solar_radio_image_viewer.video.creator --preset FILE OUTPUT
        Returns True once they are saved."""
        path, _ = ask_save_path(
            self,
            "Save video settings",
            self.get_smart_start_directory(),
            "Video settings (*.json)",
            ".json",
        )
        if not path:
            return
        state = self._settings_state()
        options = self._video_options()
        try:
            files, problem = self._video_files(options)
        except Cancelled:
            return
        if not problem:
            # The folder of converted images is this window's own, and the
            # times are read from the images again
            options = {k: v for k, v in options.items() if k not in ("coordinate_cache", "frame_times")}
            state["video"] = {"files": files, "options": options}
            if self.remote is not None:
                # Paths on that server, not here
                state["video"]["server"] = self.remote.label
        try:
            text = json.dumps(state, indent=1, default=_plain)
            with whole_file(path) as unfinished, open(unfinished, "w") as f:
                f.write(text)
        except (OSError, TypeError, ValueError) as e:
            not_saved(self, path, e, self.save_settings)
            return
        without = ()
        if problem:
            why = ". ".join(problem[1].splitlines()).rstrip(".")
            without = (f"Without the images, so not for the command line: {why}",)
        toast(self, "Settings saved", *without, path=path)
        return True

    def load_settings(self, *_):
        """Show the settings of a file that save_settings wrote. Returns True once they are."""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Load video settings",
            self.get_smart_start_directory(),
            "Video settings (*.json)",
        )
        if not path:
            return
        try:
            with open(path) as f:
                state = json.load(f)
        except (OSError, ValueError) as e:
            self._say_not_loaded(path, f"could not be read: {why_failed(e)}")
            return
        if not isinstance(state, dict) or not isinstance(state.get("widgets"), dict):
            self._say_not_loaded(path, "is not a file of video settings")
            return
        before = self._settings_state()
        try:
            self._apply_settings_state(state)
        except Exception as e:  # (a value of another kind than its setting's)
            logger.warning(f"Settings of {path}: {type(e).__name__}: {e}")
            self._apply_settings_state(before)
            self._say_not_loaded(path, "is damaged: some of its values are not those of video settings")
            return
        toast(self, "Settings loaded", path=path, puts_right=False)
        return True

    def _say_not_loaded(self, path, why):
        self.banner.say(
            f"{os.path.basename(path)} {why}. Nothing was changed.", "error", ("Choose another file…", self.load_settings)
        )
