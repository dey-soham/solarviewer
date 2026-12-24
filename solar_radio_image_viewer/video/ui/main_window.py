"""
Starting from the main window's image, view and display settings.
"""

import os

from PyQt5.QtWidgets import QMessageBox

from ...core.file_navigation import _own_pattern
from ...processing.image_data import default_rms_box
from ..creator import pixels_in_view
from .display_tab import PER_FRAME
from .helpers import is_image, stretch_name, viewer_image, viewer_tab

# The percentiles between which the main window's preset ranges lie
PERCENTILES = {"minmax": (0, 100), "p1_99": (1, 99), "p01_999": (0.1, 99.9)}


def default_output(folder):
    """The video's file until one is chosen: in the folder of the images, or
    the home folder where nothing can be written there."""
    if not os.access(folder, os.W_OK):
        folder = os.path.expanduser("~")
    return os.path.join(folder, "output_video.mp4")


class MainWindowMixin:
    """Starting from the main window's image, view and display settings. Mixed into VideoCreationDialog."""

    def _viewer_file(self):
        """The image open in the main window, if a video can be made of it,
        or None (a dynamic spectrum, an empty tab, no main window)."""
        tab = viewer_tab(self._main_window)
        if getattr(tab, "current_image_data", None) is None:
            return None
        path = viewer_image(self._main_window)[0]
        return path if path and is_image(path) else None

    def _start_with_view(self):
        """Begin with the image open in the main window, its folder and its
        look, or with the image the window was given; else with the images of
        the working folder."""
        main_window, path = self._main_window, self._viewer_file()
        if path is not None:
            tab = viewer_tab(main_window)
            source = self._take_main_window_source(tab, path)
            if source:  # a server's image
                self.output_file_edit.setText(default_output(os.path.expanduser("~")))
            elif source is None:
                self._take_files(path)
            if source is not False:  # (connecting to its server cancelled)
                self._copy_viewer_settings(main_window)
                self._copy_viewer_look(main_window)
                self.preview_input_files()
                return
        elif self.current_file:
            self._take_files(self.current_file)
            self.preview_input_files()
            return
        folder = self.get_smart_start_directory()  # (the working folder)
        self.output_file_edit.setText(default_output(folder))
        self.input_directory_edit.setText(folder)
        names = os.listdir(folder)
        for pattern in ("*.fits", "*.fts"):
            if any(name.endswith(pattern[1:]) for name in names):
                self.input_pattern_edit.setText(pattern)
                self.preview_input_files()
                break

    def _take_files(self, path):
        """The images named like ``path`` in its folder, it shown first."""
        path = os.path.abspath(path)
        self.reference_image = path
        folder = os.path.dirname(path)
        self.input_directory_edit.setText(folder)
        self.input_pattern_edit.setText(_own_pattern(path))
        if not self.output_file_edit.text():
            self.output_file_edit.setText(default_output(folder))

    def _use_current_view(self):
        """Take the files, the display settings, the range, the visible area,
        the overlays and the contours of the main window's current image."""
        main_window, path = self._main_window, self._viewer_file()
        if path is None:
            QMessageBox.information(
                self, "No image", "Open an image in the main window first."
            )
            return
        tab = viewer_tab(main_window)
        source = self._take_main_window_source(tab, path)
        if source is False:
            return  # cancelled
        if source is None:
            if self.remote is not None:
                self._use_server(None)  # the main window's image is on this computer
            self._take_files(path)
        self._copy_viewer_settings(main_window)
        self._set_fixed_range(self._viewer_range(tab))
        self._copy_viewer_look(main_window)
        self._copy_visible_area(tab)
        if tab.show_contours_checkbox.isChecked() and getattr(tab, "contour_layers", None):
            self._take_viewer_contours(tab)
        self.image_series_radio.setChecked(True)
        self.preview_input_files()

    @staticmethod
    def _viewer_range(tab):
        """(low, high) that ``tab`` is drawn with."""
        drawn = getattr(tab, "_last_norm_params", None)
        if drawn:
            return drawn[:2]
        return float(tab.vmin_entry.text()), float(tab.vmax_entry.text())

    def _copy_viewer_settings(self, main_window):
        """Show the images as the main window's current tab shows its image:
        the colormap, stretch, gamma and range (a preset's found again in each
        frame, as it is in each image opened there), the Stokes product, the
        filters, the coordinates and the unit."""
        from ...core.panels import RANGE_PRESETS

        tab = viewer_tab(main_window)
        colormap = tab.cmap_combo.currentText()
        if self.colormap_combo.findText(colormap) < 0:
            self.colormap_combo.addItem(colormap)
        self.colormap_combo.setCurrentText(colormap)
        self.stretch_combo.setCurrentText(stretch_name(tab.stretch_combo.currentText()))
        try:
            self.gamma_spinbox.setValue(float(tab.gamma_entry.text()))
        except ValueError:
            pass  # (half typed)

        buttons = zip(RANGE_PRESETS, tab._preset_group.buttons())
        preset = next((mode for (_, mode, _), button in buttons if button.isChecked()), None)
        if preset and not tab.keep_range_switch.isChecked():
            low, high = PERCENTILES[preset]
            self.lower_percentile_spinbox.setValue(low)
            self.upper_percentile_spinbox.setValue(high)
            self.range_mode_combo.setCurrentIndex(PER_FRAME)
        else:
            self._set_fixed_range(self._viewer_range(tab))

        self._show_product(tab.stokes_combo.currentText())
        try:
            self.threshold_edit.setValue(float(tab.threshold_entry.text()))
        except ValueError:
            pass
        self.sun_radius_edit.setValue(tab.sun_limit())
        box, factor = tuple(tab.current_rms_box), getattr(tab, "_downsample", 1) or 1
        usual = box == tuple(default_rms_box(tab.current_image_data.shape))
        self._set_rms_box(None if usual else [v * factor for v in box])  # (in the file's pixels)

        self.radial_combo.setCurrentIndex(max(0, self.radial_combo.findData(tab.radial_filter)))
        self.background_check.setChecked(tab.background_subtracted and tab.has_background())

        _, coordinates, unit = viewer_image(main_window)
        self.coordinates_combo.setCurrentIndex(self.coordinates_combo.findData(coordinates))
        self.unit_combo.setCurrentIndex(self.unit_combo.findData(unit))
        self.wcs_coords_check.setChecked(tab.current_wcs is not None)

    def _copy_visible_area(self, tab):
        """The part of the image in view in ``tab`` as the region, in the
        pixels of the file (Fast load shows every n-th)."""
        if not tab.figure.axes:
            return
        ax, factor = tab.figure.axes[0], getattr(tab, "_downsample", 1) or 1
        bounds, zoomed = [], False
        for limits, size in zip((ax.get_xlim(), ax.get_ylim()), tab.current_image_data.shape):
            first, last = pixels_in_view(limits, size)
            zoomed = zoomed or first > 0 or last < size - 1
            bounds += [first * factor, last * factor + factor - 1]
        if zoomed:
            self._set_region(bounds)
        else:
            self.region_enabled.setChecked(False)
