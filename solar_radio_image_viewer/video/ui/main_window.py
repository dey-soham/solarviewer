"""
Starting from the main window's image, view and display settings.
"""

import glob
import os

from PyQt5.QtWidgets import QMessageBox

from ...core.file_navigation import _own_pattern, images_beside
from ...processing.image_data import default_rms_box
from ...processing.planes import plane_path
from ...ui.background import Cancelled, run_in_thread
from .display_tab import PER_FRAME
from .helpers import is_image, viewer_image, viewer_tab

# The percentiles between which a range lies that one of the main window's
# buttons has set
PERCENTILES = {
    "auto_minmax_button": (0, 100),
    "auto_percentile_button": (1, 99),
    "auto_wide_percentile_button": (0.1, 99.9),
}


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
            source = self._take_main_window_source(tab)
            if source is None:
                self._take_files(path)
            if source is not False:  # (connecting to its server cancelled)
                self._copy_viewer_settings(main_window)
                self._copy_viewer_look(main_window)
                self._take_viewer_composite(tab)
                self._begin_with_field(tab)
                self.preview_input_files()
                return
        elif self.current_file:
            self._take_files(self.current_file)
            self.preview_input_files()
            return
        folder = self.get_smart_start_directory()  # (the working folder)
        self._suggest_output(folder)
        self.input_directory_edit.setText(folder)
        self._suggest_pattern(folder)
        if self.input_pattern_edit.text():
            self.preview_input_files()

    def _take_files(self, path):
        """The images named like ``path`` in its folder, it shown first: the
        plane of a cube that the main window shows. (``path`` alone, if it goes
        through the planes of that.)"""
        path = os.path.abspath(path)
        tab, pattern = viewer_tab(self._main_window), _own_pattern(path)
        self.reference_image, self.viewer_plane = path, (0, None)
        if tab is not None and tab.plane_count > 1:
            self.reference_image = plane_path(path, tab.plane, tab.planes().kind)
            self.viewer_plane = tab.plane, tab.plane_count
            if tab.timeline.along_planes:
                pattern = glob.escape(os.path.basename(path))
        folder = os.path.dirname(path)
        self.input_directory_edit.setText(folder)
        self.input_pattern_edit.setText(pattern)
        self._suggest_output(folder)

    def take_only(self, paths, limits=None):
        """Make the video of the images ``paths``, all of one folder, in the
        order they were taken: the others there are unticked in the Frames
        tab, where they can be ticked again. ``limits``: the range they are all
        in in the main window, which is that of the frames then, too."""
        paths = {os.path.abspath(path) for path in paths}
        first, patterns = min(paths), {_own_pattern(path) for path in paths}
        pattern = patterns.pop() if len(patterns) == 1 else "*"
        try:
            beside = run_in_thread(self, "Listing the folder…", images_beside, first, pattern)
        except Cancelled:
            return
        if self.remote is not None:
            self._use_server(None)
        self._take_viewer_composite(viewer_tab(self._main_window), keep_range=True)
        self._take_files(first)
        self.input_pattern_edit.setText(pattern)
        self.sort_combo.setCurrentText("Date/Time")
        self.frame_start_edit.clear()
        self.frame_end_edit.clear()
        self.frame_every_spinbox.setValue(1)
        self._excluded_frames = set(beside) - paths
        if limits is not None and self._has_values_of(viewer_tab(self._main_window)):
            self._set_fixed_range(limits)
        self.preview_input_files()

    def _has_values_of(self, tab):
        """Whether the frames are of the values ``tab`` shows: this window may
        have been open, with settings of its own."""
        plain = tab.difference is None and self._difference() == "none" and not self._paints_composite()
        return plain and (
            self.stokes_combo.currentText(), self.unit_combo.currentData(),
            self.radial_combo.currentIndex(), self.background_check.isChecked(),
        ) == (
            tab.stokes_combo.currentText(), viewer_image(self._main_window)[2],
            max(0, self.radial_combo.findData(tab.radial_filter)), tab.background_subtracted and tab.has_background(),
        )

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
        source = self._take_main_window_source(tab)
        if source is False:
            return  # cancelled
        if source is None:
            if self.remote is not None:
                self._use_server(None)  # the main window's image is on this computer
            self._take_files(path)
        self._copy_viewer_settings(main_window)
        if tab.difference is None or tab.compared is not None:  # (else its range is of no difference)
            self._set_fixed_range(self._viewer_range(tab))
        self._copy_viewer_look(main_window)
        self._take_viewer_composite(tab)
        self._copy_visible_area(tab)
        if tab.show_contours_checkbox.isChecked() and getattr(tab, "contour_layers", None):
            self._take_viewer_contours(tab)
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
        the colormap, stretch, gamma and range (one a button set is found again
        in each frame, as it is in each image opened there), the Stokes product, the
        filters, the coordinates and the unit."""
        tab = viewer_tab(main_window)
        colormap = tab.cmap_combo.currentText()
        if self.colormap_combo.findText(colormap) < 0:
            self.colormap_combo.addItem(colormap)
        self.colormap_combo.setCurrentText(colormap)
        self.stretch_combo.setCurrentText(tab.stretch_combo.currentText())
        try:
            self.gamma_spinbox.setValue(float(tab.gamma_entry.text()))
        except ValueError:
            pass  # (half typed)

        span = next((ends for name, ends in PERCENTILES.items() if getattr(tab, name).isChecked()), None)
        if span and not tab.keep_range_switch.isChecked():
            low, high = span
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
        self._take_viewer_difference(tab)

        _, coordinates, unit = viewer_image(main_window)
        self.coordinates_combo.setCurrentIndex(self.coordinates_combo.findData(coordinates))
        self.unit_combo.setCurrentIndex(self.unit_combo.findData(unit))
        self.wcs_coords_check.setChecked(tab.current_wcs is not None)

    def _take_viewer_difference(self, tab):
        """The frames show what ``tab`` shows of its images: these themselves,
        or as a difference with the same other ones."""
        asked = tab.difference
        self.difference_combo.setCurrentIndex(self.difference_combo.findData(asked.kind if asked else "none"))
        self._settle_look()
        if asked is None:
            return
        if tab.compared is None:  # (what it shows is the base itself, say)
            self._show_look_of_change()
        elif itself := tab.controls_of_image():
            self._looks["image"] = self._look_with(*itself)
        if asked.kind == "running":
            self.difference_over_combo.setCurrentText("seconds" if asked.seconds else "images")
            self.difference_steps_spinbox.setValue(asked.steps)
            self.difference_seconds_spinbox.setValue(asked.seconds or self.difference_seconds_spinbox.value())
            return
        base, plane = tab.base_shown()
        if self.remote is not None:  # (there: that is of the copy here)
            base = tab._file_list[tab.base_place()] if tab.base_place() >= 0 else ""
        elif base and tab.plane_count > 1:
            base = plane_path(base, plane, tab.planes().kind)
        self.difference_base_edit.setText(base)

    def _begin_with_field(self, tab):
        """The view that a composite in ``tab`` begins with is the region at
        first: where its images show something."""
        field = tab.composite_field() if self._paints_composite() else None
        if field is not None:
            self._show_region_of(tab, field)

    def _copy_visible_area(self, tab):
        """The part of the image in view in ``tab`` as the region."""
        if tab.figure.axes:
            ax = tab.figure.axes[0]
            self._show_region_of(tab, (ax.get_xlim(), ax.get_ylim()))

    def _show_region_of(self, tab, view):
        """The region is ``view``, the ends of x and of y in the axes of ``tab``, in
        the pixels of the file (Fast load shows every n-th); none, if that is all
        there is to see."""
        factor, (columns, rows) = getattr(tab, "_downsample", 1) or 1, tab.current_image_data.shape
        edges = tab.whole_extent() if self._paints_composite() else (-0.5, columns - 0.5, -0.5, rows - 0.5)
        bounds, zoomed = [], False
        for ends, *whole in zip(view, edges[::2], edges[1::2]):
            (low, high), (first, last) = sorted(ends), (round(whole[0] + 0.5), round(whole[1] - 0.5))
            seen = max(first, round(low + 0.5)), min(last, round(high - 0.5))
            zoomed = zoomed or seen != (first, last)
            bounds += [seen[0] * factor, seen[1] * factor + factor - 1]
        if zoomed:
            self._set_region(bounds)
            at = tab.place_on_screen()
            self._region_image = tab._file_list[at] if at >= 0 else tab.source_path()
        else:
            self.region_enabled.setChecked(False)
