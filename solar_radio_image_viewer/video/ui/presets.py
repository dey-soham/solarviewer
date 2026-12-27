"""
Saving and loading all settings: as a file (a preset for the window and the
command line), and from one opening of the window to the next.
"""

import json
import logging
import os

from PyQt5.QtCore import QSettings, Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QLineEdit,
    QMessageBox,
    QPushButton,
)

from ...processing.plot_style import (
    DEFAULT_BEAM_STYLE,
    DEFAULT_GRID_STYLE,
    DEFAULT_SCALE_BAR_STYLE,
    DEFAULT_SOLAR_DISK_STYLE,
    DEFAULT_SUN_GRID_STYLE,
)
from ...ui.background import Cancelled
from ...ui.saving import ask_save_path
from ...ui.widgets import NumberEdit
from ...utils.whole_files import whole_file
from ..lightcurve import default_line_plot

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


_REGION = "region_enabled", "x_min_spinbox", "x_max_spinbox", "y_min_spinbox", "y_max_spinbox"


def _plain(value):
    """What JSON has no word for: numpy's numbers, sets."""
    return value.item() if hasattr(value, "item") else list(value)


def _as_text(state):
    return json.dumps(state, sort_keys=True, default=_plain)


def _opened(state):
    """The ``state`` the window opened with as text, less what follows from the
    time that was on screen, the ranges, the files and the field of a composite,
    and from the plane of a cube."""
    state, taken = {**state, "plane": None, "region_image": "", "box_image": ""}, state.get("composite")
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

    def _settings_state(self):
        """All settings, as JSON-ready values."""
        widgets = {}
        for name in self._PRESET_WIDGETS:
            widget = getattr(self, name)
            if isinstance(widget, QLineEdit) and not isinstance(widget, NumberEdit):
                widgets[name] = widget.text()
            elif isinstance(widget, QComboBox):
                widgets[name] = widget.currentText()
            elif isinstance(widget, (QCheckBox, QPushButton)):
                widgets[name] = widget.isChecked()
            else:
                widgets[name] = widget.value()
        return {
            "widgets": widgets,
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
        earlier version does not say is as in a new window)."""
        server = state.get("images_on")
        if server and self._connected_to(server):
            self._use_server(self._main_connection(), folder="")
        elif server:
            self._use_server(None)
            QMessageBox.information(
                self,
                "Images on a server",
                f"These settings use images on {server.get('label', server.get('host'))}. "
                "Connect to it in the main window, then load them again.",
            )
        elif self.remote is not None:
            self._use_server(None)
        self._offer_composite(state.get("composite"))
        self._apply_widget_values({**self._defaults["widgets"], **state.get("widgets", {})})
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
        elif state.get("widgets", {}).get("minmax_timeline_check"):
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
        shown = self._defaults["widgets"] | state.get("widgets", {})
        self._set_annotations(state.get("annotations"))
        self.show_annotations_check.setChecked(
            self.annotations is not None and bool(shown["show_annotations_check"])
        )
        settings = state.get("plot_settings")
        self._set_plot_settings(
            settings,
            state.get("plot_settings_source", "customized")
            if settings
            else "video default",
        )
        self.schedule_preview()

    def _apply_widget_values(self, values):
        """Give the widgets of _PRESET_WIDGETS the ``values`` by their names."""
        for name in self._PRESET_WIDGETS:
            if name not in values:
                continue
            widget, value = getattr(self, name), values[name]
            if name == "stokes_combo":
                self._show_product(value)
            elif name == "stretch_combo":
                key = "histeq" if value.lower() == "histogram equalization" else value.lower()
                widget.setCurrentIndex(max(0, widget.findData(key)))  # (1.3 kept the names)
            elif name == "difference_combo":  # (1.3 had other words in brackets)
                widget.setCurrentIndex(max(0, widget.findText(value.partition(" ")[0], Qt.MatchStartsWith)))
            elif isinstance(widget, QLineEdit) and not isinstance(widget, NumberEdit):
                widget.setText(value)
            elif isinstance(widget, QComboBox):
                # (any case: older files say "Fixed Range")
                index = widget.findText(value, Qt.MatchFixedString)
                if index < 0:
                    widget.addItem(value)
                    index = widget.count() - 1
                widget.setCurrentIndex(index)
            elif isinstance(widget, (QCheckBox, QPushButton)):
                widget.setChecked(bool(value))
            else:
                widget.setValue(value)

    # ---------- From one opening to the next ----------

    def _keep_settings(self):
        """Keep the settings for the next opening of the window, unless they
        are as it opened: what is kept may be of another view."""
        try:
            settings = _as_text(self._settings_state())
            if settings == self._went_on_with:
                return
            text = f'{{"opened": {_as_text(self._opened_with)}, "settings": {settings}}}'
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
        self._went_on_with = _as_text(self._settings_state())

    def _take_kept_settings(self, opened, settings):
        server = settings["images_on"]
        if _opened(opened) != _opened(self._opened_with) or (server and not self._connected_to(server)):
            values = settings["widgets"]
            self._apply_widget_values({name: values[name] for name in _ANY_IMAGES if name in values})
        elif _as_text(settings) != _as_text(self._opened_with):
            self._apply_settings_state({**settings, "plane": self.viewer_plane})
            self.show_status_message("The settings are those this window last closed with (Reset starts anew)")

    def _reset_settings(self):
        """Start anew, as if the window opened for the first time."""
        source = (
            "what the main window shows" if self._viewer_file() else "those of a new window"
        )
        if not self._confirmed(
            QMessageBox.question,
            "Reset all settings?",
            f"All settings go back to {source}, and the ones made here are lost "
            "(Save settings… keeps them in a file).\n\nReset them?",
        ):
            return
        self._apply_settings_state(self._defaults)
        self._start_with_view()
        self.show_status_message("Settings reset")

    # ---------- As a file ----------

    def save_settings(self):
        """Save all settings, and the frames they give, as a JSON preset:
        load it here again, or make the same video with
        python -m solar_radio_image_viewer.video.creator --preset FILE OUTPUT"""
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
            self.preview_panel.show_idle("Cancelled")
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
            QMessageBox.warning(self, "Could not save settings", str(e))
            return
        name = os.path.basename(path)
        self.show_status_message(
            f"Settings saved as {name}"
            + (f", without the frames ({problem[1].rstrip('.')}): the command line cannot use it" if problem else "")
        )

    def load_settings(self):
        """Show the settings of a file that save_settings wrote."""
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
            QMessageBox.warning(self, "Could not load settings", str(e))
            return
        if not isinstance(state, dict) or not isinstance(state.get("widgets"), dict):
            QMessageBox.warning(self, "Could not load settings", "This is not a file of video settings.")
            return
        before = self._settings_state()
        try:
            self._apply_settings_state(state)
        except Exception as e:  # (a value of another kind than its setting's)
            logger.warning(f"Settings of {path}: {type(e).__name__}: {e}")
            self._apply_settings_state(before)
            QMessageBox.warning(
                self,
                "Could not load settings",
                f"{os.path.basename(path)} is damaged: some of its values are not those of video "
                "settings. The settings are as they were.",
            )
            return
        self.show_status_message(f"Settings of {os.path.basename(path)}")
